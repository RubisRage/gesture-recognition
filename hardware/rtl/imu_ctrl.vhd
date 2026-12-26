library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity imu_controller is
  generic (
    -- Register addresses (7 bits, 0x00..0x7E)
    WHO_AM_I_ADDR : std_logic_vector(6 downto 0) := "0001111";  -- 0x0F
    CTRL1_XL_ADDR : std_logic_vector(6 downto 0) := "0010000";  -- 0x10
    CTRL2_G_ADDR  : std_logic_vector(6 downto 0) := "0010001";  -- 0x11
    CTRL3_C_ADDR  : std_logic_vector(6 downto 0) := "0010010";  -- 0x12
    OUT_ADDR      : std_logic_vector(6 downto 0) := "0100010";  -- 0x22

    -- Register values
    WHO_AM_I_VAL  : std_logic_vector(7 downto 0) := x"6C";
    CTRL1_XL_VAL  : std_logic_vector(7 downto 0) := x"40";
    CTRL2_G_VAL   : std_logic_vector(7 downto 0) := x"40";
    CTRL3_C_VAL   : std_logic_vector(7 downto 0) := x"44";     -- BDU | IF_INC

    -- Number of bytes in the operation block read (3 axes * 2 sensors * 2 bytes)
    OUT_COUNT     : std_logic_vector(6 downto 0) := "0001100";  -- 12

    -- Timeout for each SPI wait state (in clk cycles)
    TIMEOUT_CYCLES : natural := 100_000;

    -- WHO_AM_I retry limit before flagging error
    WHO_RETRY_MAX : natural := 10
  );
  port (
    ------------------------------------------------------------------
    -- System
    ------------------------------------------------------------------
    clk             : in  std_logic;
    rst             : in  std_logic;                       -- active-high

    ------------------------------------------------------------------
    -- PS handshake
    ------------------------------------------------------------------
    start_poll      : in  std_logic;                       -- level from PS
    poll_done       : out std_logic;                       -- level back to PS

    ------------------------------------------------------------------
    -- spi_master transaction description (user side)
    ------------------------------------------------------------------
    spi_en          : out std_logic;                       -- one-cycle pulse
    spi_rw          : out std_logic;                       -- '0'=write, '1'=read
    spi_addr        : out std_logic_vector(6 downto 0);
    spi_din         : out std_logic_vector(7 downto 0);
    spi_read_count  : out std_logic_vector(6 downto 0);

    ------------------------------------------------------------------
    -- spi_master results (user side)
    ------------------------------------------------------------------
    spi_dout        : in  std_logic_vector(7 downto 0);
    spi_data_ready  : in  std_logic;
    spi_cs          : in  std_logic;                       -- low during txn

    ------------------------------------------------------------------
    -- Data module interface (byte capture -> BRAM)
    ------------------------------------------------------------------
    dout            : out std_logic_vector(7 downto 0);
    data_ready      : out std_logic;
    capture_start   : out std_logic;                       -- one-cycle pulse
    capture_en      : out std_logic;                       -- level
    data_done       : in  std_logic;

    ------------------------------------------------------------------
    -- Status / debug
    ------------------------------------------------------------------
    cfg_done        : out std_logic;
    busy            : out std_logic;
    timeout_error       : out std_logic                        -- sticky
  );
end entity imu_controller;

architecture rtl of imu_controller is

  type state_t is (
    S_RESET,
    S_ERROR,
    -- WHO_AM_I read
    S_WHO_ISSUE, S_WHO_WAIT_LOW, S_WHO_WAIT_DATA, S_WHO_WAIT_HIGH, S_WHO_CHECK,
    -- CTRL1_XL write
    S_CFG1_ISSUE, S_CFG1_WAIT_LOW, S_CFG1_WAIT_HIGH,
    -- CTRL2_G write
    S_CFG2_ISSUE, S_CFG2_WAIT_LOW, S_CFG2_WAIT_HIGH,
    -- CTRL3_C write
    S_CFG3_ISSUE, S_CFG3_WAIT_LOW, S_CFG3_WAIT_HIGH,
    -- Configuration done
    S_CFG_DONE,
    -- Operation
    S_OP_IDLE, S_OP_ISSUE, S_OP_WAIT_LOW, S_OP_WAIT_HIGH, S_OP_DONE
  );

  signal state       : state_t := S_RESET;

  signal timeout_cnt : unsigned(31 downto 0)          := (others => '0');
  signal who_retry   : unsigned(7 downto 0)           := (others => '0');
  signal who_byte    : std_logic_vector(7 downto 0)   := (others => '0');

  -- start_poll synchronizer + rising-edge detect
  signal sp_sync1    : std_logic := '0';
  signal sp_sync2    : std_logic := '0';
  signal sp_prev     : std_logic := '0';
  signal sp_rise     : std_logic;

  -- Registered outputs
  signal spi_en_r        : std_logic := '0';
  signal spi_rw_r        : std_logic := '0';
  signal spi_addr_r      : std_logic_vector(6 downto 0) := (others => '0');
  signal spi_din_r       : std_logic_vector(7 downto 0) := (others => '0');
  signal spi_read_cnt_r  : std_logic_vector(6 downto 0) := (others => '0');
  signal capture_start_r : std_logic := '0';
  signal capture_en_r    : std_logic := '0';
  signal poll_done_r     : std_logic := '0';
  signal cfg_done_r      : std_logic := '0';
  signal imu_error_r     : std_logic := '0';
  signal busy_r          : std_logic := '0';

begin

  ------------------------------------------------------------------
  -- Output port assignments
  ------------------------------------------------------------------
  spi_en         <= spi_en_r;
  spi_rw         <= spi_rw_r;
  spi_addr       <= spi_addr_r;
  spi_din        <= spi_din_r;
  spi_read_count <= spi_read_cnt_r;

  dout           <= spi_dout;
  data_ready     <= spi_data_ready;

  capture_start  <= capture_start_r;
  capture_en     <= capture_en_r;
  poll_done      <= poll_done_r;
  cfg_done       <= cfg_done_r;
  busy           <= busy_r;
  timeout_error      <= imu_error_r;

  ------------------------------------------------------------------
  -- start_poll synchronizer and rising edge detect
  ------------------------------------------------------------------
  process(clk) is
  begin
    if rising_edge(clk) then
      sp_sync1 <= start_poll;
      sp_sync2 <= sp_sync1;
      sp_prev  <= sp_sync2;
    end if;
  end process;

  sp_rise <= sp_sync2 and (not sp_prev);

  ------------------------------------------------------------------
  -- Main FSM
  ------------------------------------------------------------------
  process(clk) is
  begin
    if rising_edge(clk) then
      if rst = '1' then
        state           <= S_RESET;
        timeout_cnt     <= (others => '0');
        who_retry       <= (others => '0');
        who_byte        <= (others => '0');
        spi_en_r        <= '0';
        spi_rw_r        <= '0';
        spi_addr_r      <= (others => '0');
        spi_din_r       <= (others => '0');
        spi_read_cnt_r  <= (others => '0');
        capture_start_r <= '0';
        capture_en_r    <= '0';
        poll_done_r     <= '0';
        cfg_done_r      <= '0';
        imu_error_r     <= '0';
        busy_r          <= '0';
      else
        -- Defaults: one-cycle pulses
        spi_en_r        <= '0';
        capture_start_r <= '0';

        case state is

          ----------------------------------------------------------
          when S_RESET =>
            busy_r       <= '0';
            cfg_done_r   <= '0';
            imu_error_r  <= '0';
            who_retry    <= (others => '0');
            capture_en_r <= '0';
            poll_done_r  <= '0';
            state        <= S_WHO_ISSUE;

          ----------------------------------------------------------
          when S_ERROR =>
            busy_r       <= '0';
            capture_en_r <= '0';
            imu_error_r  <= '1';
            -- stay here until reset
            state        <= S_ERROR;

          ----------------------------------------------------------
          -- WHO_AM_I read
          ----------------------------------------------------------
          when S_WHO_ISSUE =>
            spi_rw_r        <= '1';
            spi_addr_r      <= WHO_AM_I_ADDR;
            spi_din_r       <= (others => '0');
            spi_read_cnt_r  <= "0000001";
            spi_en_r        <= '1';
            timeout_cnt     <= (others => '0');
            busy_r          <= '1';
            state           <= S_WHO_WAIT_LOW;

          when S_WHO_WAIT_LOW =>
            if spi_cs = '0' then
              timeout_cnt <= (others => '0');
              state       <= S_WHO_WAIT_DATA;
            elsif timeout_cnt = TIMEOUT_CYCLES then
              state       <= S_ERROR;
            else
              timeout_cnt <= timeout_cnt + 1;
            end if;

          when S_WHO_WAIT_DATA =>
            if spi_data_ready = '1' then
              who_byte    <= spi_dout;
              timeout_cnt <= (others => '0');
              state       <= S_WHO_WAIT_HIGH;
            elsif timeout_cnt = TIMEOUT_CYCLES then
              state       <= S_ERROR;
            else
              timeout_cnt <= timeout_cnt + 1;
            end if;

          when S_WHO_WAIT_HIGH =>
            if spi_cs = '1' then
              timeout_cnt <= (others => '0');
              state       <= S_WHO_CHECK;
            elsif timeout_cnt = TIMEOUT_CYCLES then
              state       <= S_ERROR;
            else
              timeout_cnt <= timeout_cnt + 1;
            end if;

          when S_WHO_CHECK =>
            if who_byte = WHO_AM_I_VAL then
              who_retry <= (others => '0');
              state     <= S_CFG1_ISSUE;
            elsif who_retry >= WHO_RETRY_MAX then
              state     <= S_ERROR;
            else
              who_retry <= who_retry + 1;
              state     <= S_WHO_ISSUE;
            end if;

          ----------------------------------------------------------
          -- CTRL1_XL write (0x10 = 0x40)
          ----------------------------------------------------------
          when S_CFG1_ISSUE =>
            spi_rw_r        <= '0';
            spi_addr_r      <= CTRL1_XL_ADDR;
            spi_din_r       <= CTRL1_XL_VAL;
            spi_read_cnt_r  <= (others => '0');
            spi_en_r        <= '1';
            timeout_cnt     <= (others => '0');
            state           <= S_CFG1_WAIT_LOW;

          when S_CFG1_WAIT_LOW =>
            if spi_cs = '0' then
              timeout_cnt <= (others => '0');
              state       <= S_CFG1_WAIT_HIGH;
            elsif timeout_cnt = TIMEOUT_CYCLES then
              state       <= S_ERROR;
            else
              timeout_cnt <= timeout_cnt + 1;
            end if;

          when S_CFG1_WAIT_HIGH =>
            if spi_cs = '1' then
              timeout_cnt <= (others => '0');
              state       <= S_CFG2_ISSUE;
            elsif timeout_cnt = TIMEOUT_CYCLES then
              state       <= S_ERROR;
            else
              timeout_cnt <= timeout_cnt + 1;
            end if;

          ----------------------------------------------------------
          -- CTRL2_G write (0x11 = 0x40)
          ----------------------------------------------------------
          when S_CFG2_ISSUE =>
            spi_rw_r        <= '0';
            spi_addr_r      <= CTRL2_G_ADDR;
            spi_din_r       <= CTRL2_G_VAL;
            spi_read_cnt_r  <= (others => '0');
            spi_en_r        <= '1';
            timeout_cnt     <= (others => '0');
            state           <= S_CFG2_WAIT_LOW;

          when S_CFG2_WAIT_LOW =>
            if spi_cs = '0' then
              timeout_cnt <= (others => '0');
              state       <= S_CFG2_WAIT_HIGH;
            elsif timeout_cnt = TIMEOUT_CYCLES then
              state       <= S_ERROR;
            else
              timeout_cnt <= timeout_cnt + 1;
            end if;

          when S_CFG2_WAIT_HIGH =>
            if spi_cs = '1' then
              timeout_cnt <= (others => '0');
              state       <= S_CFG3_ISSUE;
            elsif timeout_cnt = TIMEOUT_CYCLES then
              state       <= S_ERROR;
            else
              timeout_cnt <= timeout_cnt + 1;
            end if;

          ----------------------------------------------------------
          -- CTRL3_C write (0x12 = 0x44)
          ----------------------------------------------------------
          when S_CFG3_ISSUE =>
            spi_rw_r        <= '0';
            spi_addr_r      <= CTRL3_C_ADDR;
            spi_din_r       <= CTRL3_C_VAL;
            spi_read_cnt_r  <= (others => '0');
            spi_en_r        <= '1';
            timeout_cnt     <= (others => '0');
            state           <= S_CFG3_WAIT_LOW;

          when S_CFG3_WAIT_LOW =>
            if spi_cs = '0' then
              timeout_cnt <= (others => '0');
              state       <= S_CFG3_WAIT_HIGH;
            elsif timeout_cnt = TIMEOUT_CYCLES then
              state       <= S_ERROR;
            else
              timeout_cnt <= timeout_cnt + 1;
            end if;

          when S_CFG3_WAIT_HIGH =>
            if spi_cs = '1' then
              timeout_cnt <= (others => '0');
              state       <= S_CFG_DONE;
            elsif timeout_cnt = TIMEOUT_CYCLES then
              state       <= S_ERROR;
            else
              timeout_cnt <= timeout_cnt + 1;
            end if;

          ----------------------------------------------------------
          -- Configuration done
          ----------------------------------------------------------
          when S_CFG_DONE =>
            cfg_done_r <= '1';
            busy_r     <= '0';
            state      <= S_OP_IDLE;

          ----------------------------------------------------------
          -- Operation: wait for PS, then 12-byte block read
          ----------------------------------------------------------
          when S_OP_IDLE =>
            if sp_rise = '1' then
              state <= S_OP_ISSUE;
            end if;

          when S_OP_ISSUE =>
            spi_rw_r        <= '1';
            spi_addr_r      <= OUT_ADDR;
            spi_din_r       <= (others => '0');
            spi_read_cnt_r  <= OUT_COUNT;
            spi_en_r        <= '1';
            capture_start_r <= '1';
            capture_en_r    <= '1';
            timeout_cnt     <= (others => '0');
            busy_r          <= '1';
            state           <= S_OP_WAIT_LOW;

          when S_OP_WAIT_LOW =>
            if spi_cs = '0' then
              timeout_cnt <= (others => '0');
              state       <= S_OP_WAIT_HIGH;
            elsif timeout_cnt = TIMEOUT_CYCLES then
              capture_en_r <= '0';
              busy_r       <= '0';
              imu_error_r  <= '1';
              state        <= S_OP_DONE;
            else
              timeout_cnt <= timeout_cnt + 1;
            end if;

          when S_OP_WAIT_HIGH =>
            if (spi_cs = '1') and (data_done = '1') then
              timeout_cnt  <= (others => '0');
              capture_en_r <= '0';
              busy_r       <= '0';
              state        <= S_OP_DONE;
            elsif timeout_cnt = TIMEOUT_CYCLES then
              capture_en_r <= '0';
              busy_r       <= '0';
              imu_error_r  <= '1';
              state        <= S_OP_DONE;
            else
              timeout_cnt <= timeout_cnt + 1;
            end if;

          when S_OP_DONE =>
            poll_done_r <= '1';
            -- Wait for PS to drop start_poll (ack)
            if sp_sync2 = '0' then
              poll_done_r <= '0';
              state       <= S_OP_IDLE;
            end if;

          ----------------------------------------------------------
          when others =>
            state <= S_ERROR;

        end case;
      end if;
    end if;
  end process;

end architecture rtl;
