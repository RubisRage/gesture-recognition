library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

library xpm;
use xpm.vcomponents.all;

-- Live IMU source: 5 MHz SPI acquisition domain + 64-deep async FIFO into
-- the 100 MHz fabric domain.  imu_controller is configured for +/-2 g
-- (CTRL1_XL=0x40) and +/-500 dps (CTRL2_G=0x44); polling is scheduled at
-- 104 Hz by a 5 MHz phase accumulator.  Sequence numbers increment once per
-- scheduled poll (including timed-out polls).
entity gesture_live_source is
  generic (
    -- Poll scheduler: one poll when acc + POLL_INC >= POLL_MOD (defaults:
    -- 5 MHz * 104 / 5,000,000 = 104 Hz).  Overridable for fast simulation.
    POLL_INC           : natural := 104;
    POLL_MOD           : natural := 5000000;
    IMU_TIMEOUT_CYCLES : natural := 100_000;
    FIFO_DEPTH         : natural := 64
  );
  port (
    clk100        : in  std_logic;
    rst_sys       : in  std_logic;                    -- active high, 100 MHz domain
    soft_reset    : in  std_logic;                    -- 100 MHz pulse (datapath reset)
    clk5          : in  std_logic;
    rst5_n        : in  std_logic;                    -- active low, 5 MHz domain
    src_en        : in  std_logic;

    out_valid     : out std_logic;
    out_ready     : in  std_logic;
    out_sample    : out sample_t;

    src_ready_status : out std_logic;
    fifo_empty    : out std_logic;
    drop_count    : out std_logic_vector(31 downto 0);
    overflow_evt  : out std_logic;                    -- 100 MHz pulse
    timeout_evt   : out std_logic;                    -- 100 MHz pulse
    cfg_done_100  : out std_logic;
    busy_100      : out std_logic;
    timeout_level : out std_logic;

    miso          : in  std_logic;
    mosi          : out std_logic;
    sclk          : out std_logic;
    cs            : out std_logic;

    cfg_done_led  : out std_logic;
    timeout_led   : out std_logic;
    busy_led      : out std_logic
  );
end entity;

architecture rtl of gesture_live_source is
  -- 5 MHz domain signals
  signal en5_ff1, en5_ff2 : std_logic := '0';
  signal en5 : std_logic;
  signal soft_tog100 : std_logic := '0';
  signal soft_sync1, soft_sync2, soft_prev : std_logic := '0';
  signal soft_hold5 : unsigned(4 downto 0) := (others => '0');
  signal reset_acq : std_logic;

  signal start_poll_r : std_logic := '0';
  signal poll_done_sig : std_logic;
  signal spi_en, spi_rw : std_logic;
  signal spi_addr : std_logic_vector(6 downto 0);
  signal spi_din : std_logic_vector(7 downto 0);
  signal spi_read_count : std_logic_vector(6 downto 0);
  signal spi_dout : std_logic_vector(7 downto 0);
  signal spi_data_ready : std_logic;
  signal spi_cs_int : std_logic;

  signal byte_dout : std_logic_vector(7 downto 0);
  signal byte_ready : std_logic;
  signal cap_start : std_logic;
  signal cap_en : std_logic;
  signal cap_data_done : std_logic;
  signal cfg_done5, imu_busy5, imu_timeout5 : std_logic;

  type poll_state_t is (P_IDLE, P_WAIT_DONE, P_WAIT_LOW);
  signal poll_state : poll_state_t := P_IDLE;
  signal acc5 : unsigned(31 downto 0) := (others => '0');
  signal seq_cnt5 : unsigned(31 downto 0) := (others => '0');
  signal seq_latched5 : unsigned(31 downto 0) := (others => '0');

  signal byte_cnt5 : integer range 0 to 12 := 0;
  signal byte_buf5 : std_logic_vector(95 downto 0) := (others => '0');
  signal captured5 : std_logic := '0';
  signal cap_data_done_r : std_logic := '0';
  signal wr_req5 : std_logic := '0';
  signal fifo_din5 : std_logic_vector(127 downto 0) := (others => '0');
  signal drop_bin5 : unsigned(31 downto 0) := (others => '0');
  signal drop_gray5 : std_logic_vector(31 downto 0) := (others => '0');
  signal overflow_tog5 : std_logic := '0';
  signal timeout_tog5 : std_logic := '0';

  -- async FIFO signals
  signal fifo_rst : std_logic;
  signal fifo_wr_en : std_logic;
  signal fifo_full, fifo_wr_rst_busy : std_logic;
  signal fifo_rd_en, fifo_empty_sig, fifo_rd_rst_busy : std_logic;
  signal fifo_dout : std_logic_vector(127 downto 0);

  -- 100 MHz domain synchronizers
  signal cfg_s1, cfg_s2 : std_logic := '0';
  signal busy_s1, busy_s2 : std_logic := '0';
  signal tout_s1, tout_s2 : std_logic := '0';
  signal ovf_s1, ovf_s2, ovf_prev : std_logic := '0';
  signal tmo_s1, tmo_s2, tmo_prev : std_logic := '0';
  signal dgray_s1, dgray_s2 : std_logic_vector(31 downto 0) := (others => '0');
  signal ovf_evt_r, tmo_evt_r : std_logic := '0';

begin
  ------------------------------------------------------------------
  -- Clock-domain crossing of enable and soft reset
  ------------------------------------------------------------------
  process(clk5, rst5_n)
  begin
    if rst5_n = '0' then
      en5_ff1 <= '0';
      en5_ff2 <= '0';
    elsif rising_edge(clk5) then
      en5_ff1 <= src_en;
      en5_ff2 <= en5_ff1;
    end if;
  end process;
  en5 <= en5_ff2;

  process(clk100)
  begin
    if rising_edge(clk100) then
      if rst_sys = '1' then
        soft_tog100 <= '0';
      elsif soft_reset = '1' then
        soft_tog100 <= not soft_tog100;
      end if;
    end if;
  end process;

  process(clk5, rst5_n)
  begin
    if rst5_n = '0' then
      soft_sync1 <= '0';
      soft_sync2 <= '0';
      soft_prev <= '0';
      soft_hold5 <= (others => '0');
    elsif rising_edge(clk5) then
      soft_sync1 <= soft_tog100;
      soft_sync2 <= soft_sync1;
      if soft_sync2 /= soft_prev then
        soft_prev <= soft_sync2;
        soft_hold5 <= to_unsigned(15, 5);
      elsif soft_hold5 /= 0 then
        soft_hold5 <= soft_hold5 - 1;
      end if;
    end if;
  end process;

  reset_acq <= '1' when (rst5_n = '0' or en5 = '0' or soft_hold5 /= 0) else '0';

  ------------------------------------------------------------------
  -- 5 MHz acquisition: IMU controller, SPI master, capture, poll FSM
  ------------------------------------------------------------------
  u_imu : entity work.imu_controller
    generic map (
      CTRL1_XL_VAL   => x"40",
      CTRL2_G_VAL    => x"44",
      CTRL3_C_VAL    => x"44",
      TIMEOUT_CYCLES => IMU_TIMEOUT_CYCLES
    )
    port map (
      clk => clk5,
      rst => reset_acq,
      start_poll => start_poll_r,
      poll_done => poll_done_sig,
      spi_en => spi_en,
      spi_rw => spi_rw,
      spi_addr => spi_addr,
      spi_din => spi_din,
      spi_read_count => spi_read_count,
      spi_dout => spi_dout,
      spi_data_ready => spi_data_ready,
      spi_cs => spi_cs_int,
      dout => byte_dout,
      data_ready => byte_ready,
      capture_start => cap_start,
      capture_en => cap_en,
      data_done => cap_data_done_r,
      cfg_done => cfg_done5,
      busy => imu_busy5,
      timeout_error => imu_timeout5
    );

  u_spi : entity work.spi_master
    port map (
      clk => clk5,
      rst => reset_acq,
      en => spi_en,
      rw => spi_rw,
      addr => spi_addr,
      din => spi_din,
      read_count => spi_read_count,
      dout => spi_dout,
      data_ready => spi_data_ready,
      miso => miso,
      mosi => mosi,
      sclk => sclk,
      cs => spi_cs_int
    );
  cs <= spi_cs_int;

  process(clk5, rst5_n)
    variable v_acc : unsigned(31 downto 0);
    variable v_drop : unsigned(31 downto 0);
    variable v_buf : std_logic_vector(95 downto 0);
  begin
    if rst5_n = '0' then
      start_poll_r <= '0';
      poll_state <= P_IDLE;
      acc5 <= (others => '0');
      seq_cnt5 <= (others => '0');
      seq_latched5 <= (others => '0');
      byte_cnt5 <= 0;
      byte_buf5 <= (others => '0');
      captured5 <= '0';
      cap_data_done_r <= '0';
      wr_req5 <= '0';
      fifo_din5 <= (others => '0');
      drop_bin5 <= (others => '0');
      drop_gray5 <= (others => '0');
      overflow_tog5 <= '0';
      timeout_tog5 <= '0';
    elsif rising_edge(clk5) then
      if reset_acq = '1' then
        start_poll_r <= '0';
        poll_state <= P_IDLE;
        acc5 <= (others => '0');
        seq_cnt5 <= (others => '0');
        seq_latched5 <= (others => '0');
        byte_cnt5 <= 0;
        byte_buf5 <= (others => '0');
        captured5 <= '0';
        cap_data_done_r <= '0';
        wr_req5 <= '0';
        fifo_din5 <= (others => '0');
        drop_bin5 <= (others => '0');
        drop_gray5 <= (others => '0');
        overflow_tog5 <= '0';
        timeout_tog5 <= '0';
      else
        v_drop := drop_bin5;

        -- Complete a pending FIFO write request (full/reset-busy drops it)
        if wr_req5 = '1' then
          if fifo_full = '1' or fifo_wr_rst_busy = '1' then
            v_drop := v_drop + 1;
            overflow_tog5 <= not overflow_tog5;
          end if;
          wr_req5 <= '0';
        end if;

        -- Byte capture
        if cap_start = '1' then
          byte_cnt5 <= 0;
          byte_buf5 <= (others => '0');
          captured5 <= '0';
          cap_data_done_r <= '0';
        end if;

        if cap_en = '1' and byte_ready = '1' and byte_cnt5 < 12 then
          v_buf := byte_buf5;
          v_buf(byte_cnt5*8 + 7 downto byte_cnt5*8) := byte_dout;
          byte_buf5 <= v_buf;
          if byte_cnt5 = 11 then
            byte_cnt5 <= 12;
            captured5 <= '1';
            cap_data_done_r <= '1';
            fifo_din5 <= std_logic_vector(seq_latched5) & v_buf;
            wr_req5 <= '1';
          else
            byte_cnt5 <= byte_cnt5 + 1;
          end if;
        end if;

        -- 104 Hz poll scheduler
        case poll_state is
          when P_IDLE =>
            if cfg_done5 = '1' then
              v_acc := acc5 + to_unsigned(POLL_INC, 32);
              if v_acc >= to_unsigned(POLL_MOD, 32) then
                v_acc := v_acc - to_unsigned(POLL_MOD, 32);
                acc5 <= v_acc;
                if poll_done_sig = '0' then
                  seq_latched5 <= seq_cnt5;
                  seq_cnt5 <= seq_cnt5 + 1;
                  start_poll_r <= '1';
                  captured5 <= '0';
                  poll_state <= P_WAIT_DONE;
                end if;
              else
                acc5 <= v_acc;
              end if;
            else
              acc5 <= (others => '0');
            end if;

          when P_WAIT_DONE =>
            if poll_done_sig = '1' then
              start_poll_r <= '0';
              poll_state <= P_WAIT_LOW;
              if captured5 = '0' then
                v_drop := v_drop + 1;
                timeout_tog5 <= not timeout_tog5;
              end if;
            end if;

          when P_WAIT_LOW =>
            if poll_done_sig = '0' then
              poll_state <= P_IDLE;
            end if;

          when others =>
            poll_state <= P_IDLE;
        end case;

        drop_bin5 <= v_drop;
        drop_gray5 <= bin2gray(std_logic_vector(v_drop));
      end if;
    end if;
  end process;

  ------------------------------------------------------------------
  -- Async FIFO, 5 MHz write / 100 MHz read, 64 x 128, FWFT
  ------------------------------------------------------------------
  fifo_rst <= '1' when (rst_sys = '1' or soft_reset = '1' or src_en = '0') else '0';
  fifo_wr_en <= wr_req5 and (not fifo_full) and (not fifo_wr_rst_busy);

  u_fifo : xpm_fifo_async
    generic map (
      FIFO_MEMORY_TYPE    => "block",
      ECC_MODE            => "no_ecc",
      RELATED_CLOCKS      => 0,
      SIM_ASSERT_CHK      => 0,
      EN_SIM_ASSERT_ERR   => "warning",
      CASCADE_HEIGHT      => 0,
      FIFO_WRITE_DEPTH    => FIFO_DEPTH,
      WRITE_DATA_WIDTH    => 128,
      WR_DATA_COUNT_WIDTH => 1,
      PROG_FULL_THRESH    => 4,
      FULL_RESET_VALUE    => 0,
      USE_ADV_FEATURES    => "0000",
      READ_MODE           => "fwft",
      FIFO_READ_LATENCY   => 0,
      READ_DATA_WIDTH     => 128,
      RD_DATA_COUNT_WIDTH => 1,
      PROG_EMPTY_THRESH   => 4,
      DOUT_RESET_VALUE    => "0",
      CDC_SYNC_STAGES     => 2,
      WAKEUP_TIME         => 0
    )
    port map (
      sleep => '0',
      rst => fifo_rst,
      wr_clk => clk5,
      wr_en => fifo_wr_en,
      din => fifo_din5,
      full => fifo_full,
      prog_full => open,
      wr_data_count => open,
      overflow => open,
      wr_rst_busy => fifo_wr_rst_busy,
      almost_full => open,
      wr_ack => open,
      rd_clk => clk100,
      rd_en => fifo_rd_en,
      dout => fifo_dout,
      empty => fifo_empty_sig,
      prog_empty => open,
      rd_data_count => open,
      underflow => open,
      rd_rst_busy => fifo_rd_rst_busy,
      almost_empty => open,
      data_valid => open,
      injectsbiterr => '0',
      injectdbiterr => '0',
      sbiterr => open,
      dbiterr => open
    );

  out_valid <= (not fifo_empty_sig) and (not fifo_rd_rst_busy) and
               src_en and (not rst_sys) and (not soft_reset);
  out_sample <= fifo_dout;
  fifo_rd_en <= out_valid and out_ready;
  fifo_empty <= fifo_empty_sig;
  src_ready_status <= src_en and (not rst_sys) and (not fifo_rd_rst_busy) and
                      (not soft_reset);

  ------------------------------------------------------------------
  -- 100 MHz synchronizers and event pulses
  ------------------------------------------------------------------
  process(clk100)
  begin
    if rising_edge(clk100) then
      if rst_sys = '1' then
        cfg_s1 <= '0'; cfg_s2 <= '0';
        busy_s1 <= '0'; busy_s2 <= '0';
        tout_s1 <= '0'; tout_s2 <= '0';
        ovf_s1 <= '0'; ovf_s2 <= '0'; ovf_prev <= '0';
        tmo_s1 <= '0'; tmo_s2 <= '0'; tmo_prev <= '0';
        dgray_s1 <= (others => '0'); dgray_s2 <= (others => '0');
        ovf_evt_r <= '0';
        tmo_evt_r <= '0';
      else
        cfg_s1 <= cfg_done5; cfg_s2 <= cfg_s1;
        busy_s1 <= imu_busy5; busy_s2 <= busy_s1;
        tout_s1 <= imu_timeout5; tout_s2 <= tout_s1;
        ovf_s1 <= overflow_tog5; ovf_s2 <= ovf_s1;
        tmo_s1 <= timeout_tog5; tmo_s2 <= tmo_s1;
        dgray_s1 <= drop_gray5; dgray_s2 <= dgray_s1;
        ovf_evt_r <= ovf_s2 xor ovf_prev;
        ovf_prev <= ovf_s2;
        -- timeout event from toggle or rising edge of timeout level
        tmo_evt_r <= (tmo_s2 xor tmo_prev) or (tout_s2 and (not tout_s1));
        tmo_prev <= tmo_s2;
      end if;
    end if;
  end process;

  cfg_done_100 <= cfg_s2;
  busy_100 <= busy_s2;
  timeout_level <= tout_s2;
  overflow_evt <= ovf_evt_r;
  timeout_evt <= tmo_evt_r;
  drop_count <= gray2bin(dgray_s2);

  cfg_done_led <= cfg_s2;
  timeout_led <= tout_s2;
  busy_led <= busy_s2;
end architecture;
