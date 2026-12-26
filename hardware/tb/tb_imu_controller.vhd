library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

entity tb_imu_controller is
end entity tb_imu_controller;

architecture sim of tb_imu_controller is

  function slv_to_string ( a: std_logic_vector) return string is
      variable b : string (a'length-1 downto 1) := (others => NUL);
  begin
          for i in a'length-1 downto 1 loop
          b(i) := std_logic'image(a((i-1)))(2);
          end loop;
      return b;
  end function;

  constant CLK_PERIOD : time := 10 ns;

  ----------------------------------------------------------------
  -- Signals
  ----------------------------------------------------------------
  signal clk : std_logic := '0';
  signal rst : std_logic := '1';

  signal start_poll : std_logic := '0';
  signal poll_done  : std_logic;

  -- DUT <-> mock spi_master (user side)
  signal spi_en         : std_logic;
  signal spi_rw         : std_logic;
  signal spi_addr       : std_logic_vector(6 downto 0);
  signal spi_din        : std_logic_vector(7 downto 0);
  signal spi_read_count : std_logic_vector(6 downto 0);
  signal spi_dout       : std_logic_vector(7 downto 0);
  signal spi_data_ready : std_logic;
  signal spi_cs         : std_logic;

  -- DUT <-> data module stub
  signal dout          : std_logic_vector(7 downto 0);
  signal data_ready    : std_logic;
  signal capture_start : std_logic;
  signal capture_en    : std_logic;
  signal data_done     : std_logic;

  -- Debug
  signal cfg_done  : std_logic;
  signal busy      : std_logic;
  signal imu_error : std_logic;

  ----------------------------------------------------------------
  -- Register file (mock IMU)
  ----------------------------------------------------------------
  type regfile_t is array (0 to 127) of std_logic_vector(7 downto 0);

  signal regfile : regfile_t := (
    16#0F# => x"6C",   -- WHO_AM_I

    16#22# => x"DE",   -- gyro  X L
    16#23# => x"AD",   -- gyro  X H
    16#24# => x"BE",   -- gyro  Y L
    16#25# => x"EF",   -- gyro  Y H
    16#26# => x"DE",   -- gyro  Z L
    16#27# => x"AD",   -- gyro  Z H
    16#28# => x"BE",   -- accel X L
    16#29# => x"EF",   -- accel X H
    16#2A# => x"DE",   -- accel Y L
    16#2B# => x"AD",   -- accel Y H
    16#2C# => x"BE",   -- accel Z L
    16#2D# => x"EF",   -- accel Z H

    others => (others => '0')
  );
  ----------------------------------------------------------------
  -- Data capture buffer
  ----------------------------------------------------------------
  type cap_buf_t is array (0 to 11) of std_logic_vector(7 downto 0);
  signal cap_buf    : cap_buf_t := (others => (others => '0'));
  signal cap_idx    : unsigned(3 downto 0) := (others => '0');
  signal cap_active : std_logic := '0';
  signal cap_done   : std_logic := '0';

begin

  clk <= not clk after CLK_PERIOD/2;

  ----------------------------------------------------------------
  -- DUT
  ----------------------------------------------------------------
  dut : entity work.imu_controller
    port map (
      clk            => clk,
      rst            => rst,
      start_poll     => start_poll,
      poll_done      => poll_done,
      spi_en         => spi_en,
      spi_rw         => spi_rw,
      spi_addr       => spi_addr,
      spi_din        => spi_din,
      spi_read_count => spi_read_count,
      spi_dout       => spi_dout,
      spi_data_ready => spi_data_ready,
      spi_cs         => spi_cs,
      dout           => dout,
      data_ready     => data_ready,
      capture_start  => capture_start,
      capture_en     => capture_en,
      data_done      => data_done,
      cfg_done       => cfg_done,
      busy           => busy,
      timeout_error  => imu_error
    );

  ----------------------------------------------------------------
  -- Mock spi_master (user side only)
  --
  -- Protocol timing:
  --   DUT asserts spi_en for 1 clk, then moves to WAIT_LOW on
  --   the next clk. Because all DUT outputs are registered, the
  --   mock sees spi_en='1' one cycle after the DUT entered
  --   WAIT_LOW. The mock drops cs on that same cycle so the DUT
  --   sees cs='0' on the following cycle.
  --
  --   Write:  cs low for 5 cycles, then cs high. No data_ready.
  --   Read :  cs low. First data_ready pulse 2 cycles later,
  --           then one pulse every 3 cycles until all bytes done.
  --           cs high after last byte + a few idle cycles.
  ----------------------------------------------------------------
  mock_spi : process(clk)
    type mock_state_t is (IDLE, ACTIVE, DONE);
    variable mstate    : mock_state_t := IDLE;
    variable rw_lat    : std_logic := '0';
    variable addr_lat  : std_logic_vector(6 downto 0) := (others => '0');
    variable din_lat   : std_logic_vector(7 downto 0) := (others => '0');
    variable rc_lat    : integer := 0;
    variable cnt       : integer := 0;
    variable byte_i    : integer := 0;
  begin
    if rising_edge(clk) then
      if rst = '1' then
        mstate       := IDLE;
        spi_cs       <= '1';
        spi_data_ready <= '0';
        spi_dout     <= (others => '0');
        cnt          := 0;
        byte_i       := 0;
      else
        -- default
        spi_data_ready <= '0';

        case mstate is

          ------------------------------------------------------
          when IDLE =>
            spi_cs <= '1';
            cnt    := 0;
            byte_i := 0;

            if spi_en = '1' then
              rw_lat   := spi_rw;
              addr_lat := spi_addr;
              din_lat  := spi_din;
              rc_lat   := to_integer(unsigned(spi_read_count));

              spi_cs   <= '0';
              mstate   := ACTIVE;

              if spi_rw = '0' then
                -- write: store immediately
                regfile(to_integer(unsigned(spi_addr))) <= spi_din;
              end if;
            end if;

          ------------------------------------------------------
          when ACTIVE =>
            cnt := cnt + 1;

            if rw_lat = '1' then
              -- READ: pulse data_ready for each byte
              if (byte_i < rc_lat) and (cnt >= 3) and ((cnt - 3) mod 3 = 0) then
                spi_dout       <= regfile(to_integer(unsigned(addr_lat)) + byte_i);
                spi_data_ready <= '1';
                byte_i         := byte_i + 1;
              elsif (byte_i >= rc_lat) and (cnt > (3 + rc_lat * 3)) then
                spi_cs <= '1';
                cnt    := 0;
                mstate := DONE;
              end if;
            else
              -- WRITE: hold cs low a few cycles
              if cnt >= 5 then
                spi_cs <= '1';
                cnt    := 0;
                mstate := DONE;
              end if;
            end if;

          ------------------------------------------------------
          when DONE =>
            cnt := cnt + 1;
            if cnt >= 2 then
              mstate := IDLE;
            end if;

        end case;
      end if;
    end if;
  end process;

  ----------------------------------------------------------------
  -- Data module stub (BRAM writer)
  ----------------------------------------------------------------
  data_capture : process(clk)
  begin
    if rising_edge(clk) then
      if rst = '1' then
        cap_idx    <= (others => '0');
        cap_active <= '0';
        cap_done   <= '0';
      else
        if capture_start = '1' then
          cap_idx    <= (others => '0');
          cap_active <= '1';
          cap_done   <= '0';
        end if;

        if (capture_en = '1') and (data_ready = '1') and (cap_active = '1') then
          cap_buf(to_integer(cap_idx)) <= dout;

          if cap_idx = 11 then
            cap_done   <= '1';
            cap_active <= '0';
          else
            cap_idx <= cap_idx + 1;
          end if;
        end if;
      end if;
    end if;
  end process;

  data_done <= cap_done;

  ----------------------------------------------------------------
  -- Stimulus + scoreboard
  ----------------------------------------------------------------
  stim : process
    variable pass : boolean;
  begin
    rst <= '1';
    wait for CLK_PERIOD * 5;
    rst <= '0';

    report "=== Reset released ===";

    wait until cfg_done = '1';
    report "=== Configuration done at " & time'image(now) & " ===";
    wait for CLK_PERIOD * 5;

    ----------------------------------------------------------
    -- Verify config writes actually landed in the mock
    ----------------------------------------------------------
    assert regfile(16#10#) = x"40"
      report "CTRL1_XL not written correctly" severity error;
    assert regfile(16#11#) = x"40"
      report "CTRL2_G not written correctly" severity error;
    assert regfile(16#12#) = x"44"
      report "CTRL3_C not written correctly" severity error;
    report "=== Config writes verified ===";

    ----------------------------------------------------------
    -- Poll 1
    ----------------------------------------------------------
    report "=== Poll 1: asserting start_poll ===";
    start_poll <= '1';
    wait until poll_done = '1';
    report "=== Poll 1 done at " & time'image(now) & " ===";

    for i in 0 to 11 loop
      report "  cap_buf(" & integer'image(i) & ") = 0x" &
             slv_to_string(cap_buf(i));
    end loop;

    pass := true;
    if cap_buf(0)  /= x"EF" then pass := false; end if;
    if cap_buf(1)  /= x"BE" then pass := false; end if;
    if cap_buf(2)  /= x"AD" then pass := false; end if;
    if cap_buf(3)  /= x"DE" then pass := false; end if;
    if cap_buf(4)  /= x"EF" then pass := false; end if;
    if cap_buf(5)  /= x"BE" then pass := false; end if;
    if cap_buf(6)  /= x"AD" then pass := false; end if;
    if cap_buf(7)  /= x"DE" then pass := false; end if;
    if cap_buf(8)  /= x"EF" then pass := false; end if;
    if cap_buf(9)  /= x"BE" then pass := false; end if;
    if cap_buf(10) /= x"AD" then pass := false; end if;
    if cap_buf(11) /= x"DE" then pass := false; end if;

    if pass then
      report "=== Poll 1 DATA MATCH: 0xDEADBEEF x3 ===" severity note;
    else
      report "=== Poll 1 DATA MISMATCH ===" severity error;
    end if;

    start_poll <= '0';
    wait until poll_done = '0';
    wait for CLK_PERIOD * 5;

    ----------------------------------------------------------
    -- Poll 2 (repeatability)
    ----------------------------------------------------------
    report "=== Poll 2: asserting start_poll ===";
    start_poll <= '1';
    wait until poll_done = '1';
    report "=== Poll 2 done at " & time'image(now) & " ===";
    start_poll <= '0';
    wait until poll_done = '0';

    wait for CLK_PERIOD * 10;

    ----------------------------------------------------------
    -- Final check
    ----------------------------------------------------------
    if imu_error = '1' then
      report "=== FAIL: imu_error asserted ===" severity error;
    elsif pass then
      report "=== SIMULATION PASSED ===" severity note;
    else
      report "=== SIMULATION FAILED ===" severity error;
    end if;

    stop;
    wait;
  end process;

end architecture sim;
