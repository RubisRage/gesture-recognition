library ieee;
  use ieee.std_logic_1164.all;
  use ieee.numeric_std.all;

entity tb_spi_master is
end entity tb_spi_master;
 
architecture sim of tb_spi_master is

  constant CLK_PERIOD : time := 10 ns;

  -- DUT signals
  signal clk        : std_logic := '0';
  signal rst        : std_logic := '1';
  signal en         : std_logic := '0';
  signal rw         : std_logic := '0';
  signal addr       : std_logic_vector(6 downto 0) := (others => '0');
  signal din        : std_logic_vector(7 downto 0) := (others => '0');
  signal read_count : std_logic_vector(6 downto 0) := (others => '0');
  signal dout       : std_logic_vector(7 downto 0);
  signal data_ready : std_logic;
  signal miso       : std_logic := '0';
  signal mosi       : std_logic;
  signal sclk       : std_logic;
  signal cs         : std_logic;

  -- Observability
  signal mosi_byte_cnt : integer := 0;
  signal dr_cnt        : integer := 0;

  function slv_to_string ( a: std_logic_vector) return string is
      variable b : string (a'length-1 downto 1) := (others => NUL);
  begin
          for i in a'length-1 downto 1 loop
          b(i) := std_logic'image(a((i-1)))(2);
          end loop;
      return b;
  end function;



begin

  --------------------------------------------------------------------------
  -- Clock
  --------------------------------------------------------------------------
  clk <= not clk after CLK_PERIOD / 2;

  --------------------------------------------------------------------------
  -- DUT
  --------------------------------------------------------------------------
  dut : entity work.spi_master
    port map (
      clk        => clk,
      rst        => rst,
      en         => en,
      rw         => rw,
      addr       => addr,
      din        => din,
      read_count => read_count,
      dout       => dout,
      data_ready => data_ready,
      miso       => miso,
      mosi       => mosi,
      sclk       => sclk,
      cs         => cs
    );

  --------------------------------------------------------------------------
  -- SPI slave model (mimics an IMU in mode 0)
  --
  -- On each rising SCLK edge:
  --   * shifts in MOSI
  --   * updates MISO so it is stable for the master's sample
  --     (master samples on the following falling SCLK edge)
  -- After the first byte, if its MSB was '1' (read), subsequent bytes
  -- are answered with an incrementing pattern 0x01, 0x02, 0x03, ...
  --------------------------------------------------------------------------
  slave : process (cs, sclk)
    variable bit_cnt   : integer := 0;
    variable byte_cnt  : integer := 0;
    variable shift_in  : std_logic_vector(7 downto 0) := (others => '0');
    variable shift_out : std_logic_vector(7 downto 0) := (others => '0');
    variable is_read   : std_logic := '0';
  begin
    if cs = '1' then
      bit_cnt   := 0;
      byte_cnt  := 0;
      shift_in  := (others => '0');
      shift_out := (others => '0');
      is_read   := '0';
      miso      <= '0';
    elsif rising_edge(sclk) then
      -- Sample MOSI
      shift_in := shift_in(6 downto 0) & mosi;
      bit_cnt  := bit_cnt + 1;

      -- Drive MISO for the master to sample at the upcoming falling edge
      if is_read = '1' and byte_cnt >= 1 then
        miso      <= shift_out(7);
        shift_out := shift_out(6 downto 0) & '0';
      else
        miso <= '0';
      end if;

      if bit_cnt = 8 then
        bit_cnt  := 0;
        byte_cnt := byte_cnt + 1;
        if byte_cnt = 1 then
          is_read := shift_in(7);                               -- MSB = rw
          shift_out := std_logic_vector(to_unsigned(1, 8));     -- first data byte
          report "SLAVE: address byte = " & slv_to_string(shift_in) &
                 "  (rw=" & std_logic'image(is_read) & ")";
        else
          if is_read = '1' then
            shift_out := std_logic_vector(to_unsigned(byte_cnt, 8));
          end if;
        end if;
        shift_in := (others => '0');
      end if;
    end if;
  end process;

  --------------------------------------------------------------------------
  -- MOSI monitor: reassembles shifted-out bytes
  --------------------------------------------------------------------------
  mosi_mon : process (cs, sclk)
    variable bit_cnt  : integer := 0;
    variable shift_in : std_logic_vector(7 downto 0) := (others => '0');
  begin
    if cs = '1' then
      bit_cnt := 0;
      shift_in := (others => '0');
    elsif rising_edge(sclk) then
      shift_in := shift_in(6 downto 0) & mosi;
      bit_cnt  := bit_cnt + 1;
      if bit_cnt = 8 then
        bit_cnt := 0;
        report "MOSI byte " & integer'image(mosi_byte_cnt) &
               ": 0x" & slv_to_string(shift_in);
        mosi_byte_cnt <= mosi_byte_cnt + 1;
      end if;
    end if;
  end process;

  --------------------------------------------------------------------------
  -- data_ready monitor
  --------------------------------------------------------------------------
  dr_mon : process (data_ready)
  begin
    if rising_edge(data_ready) then
      dr_cnt <= dr_cnt + 1;
      report "data_ready #" & integer'image(dr_cnt + 1) &
             "  dout = 0x" & slv_to_string(dout);
    end if;
  end process;

  --------------------------------------------------------------------------
  -- Stimulus
  --------------------------------------------------------------------------
  stim : process
  begin
    -- Reset
    rst <= '1';
    wait for 5 * CLK_PERIOD;
    wait until rising_edge(clk);
    rst <= '0';
    wait for 5 * CLK_PERIOD;

    ----------------------------------------------------------------
    -- Test 1: WRITE  addr = 0x10, din = 0xAB
    -- Expected MOSI: 0x10, 0xAB
    -- Expected data_ready pulses: 0
    ----------------------------------------------------------------
    report "======== Test 1: WRITE  addr=0x10 din=0xAB ========";
    rw         <= '0';
    addr       <= "0010000";            -- 0x10
    din        <= x"AB";
    read_count <= (others => '0');
    en         <= '1';
    wait until rising_edge(clk);
    en         <= '0';

    wait for 5 * CLK_PERIOD;
    assert cs = '0' report "CS did not assert for write" severity error;
    wait until cs = '1';
    wait for 5 * CLK_PERIOD;
    assert dr_cnt = 0
      report "Write should not pulse data_ready" severity error;
    assert mosi_byte_cnt = 2
      report "Write should shift exactly 2 bytes" severity error;

    ----------------------------------------------------------------
    -- Test 2: READ  addr = 0x20, read_count = 1
    -- Expected MOSI: 0xA0, 0x00
    -- Expected slave response: 0x01
    -- Expected data_ready pulses: 1
    ----------------------------------------------------------------
    report "======== Test 2: READ  addr=0x20 count=1 ========";
    rw         <= '1';
    addr       <= "0100000";            -- 0x20
    din        <= (others => '0');
    read_count <= std_logic_vector(to_unsigned(1, 7));
    en         <= '1';
    wait until rising_edge(clk);
    en         <= '0';

    wait for 5 * CLK_PERIOD;
    assert cs = '0' report "CS did not assert for read" severity error;
    wait until cs = '1';
    wait for 5 * CLK_PERIOD;
    assert dr_cnt = 1
      report "Single read should pulse data_ready once" severity error;

    ----------------------------------------------------------------
    -- Test 3: BURST READ  addr = 0x30, read_count = 3
    -- Expected MOSI: 0xB0, 0x00, 0x00, 0x00
    -- Expected slave responses: 0x01, 0x02, 0x03
    -- Expected data_ready pulses: 3 (total 4 by end of test)
    ----------------------------------------------------------------
    report "======== Test 3: BURST READ  addr=0x30 count=3 ========";
    rw         <= '1';
    addr       <= "0110000";            -- 0x30
    din        <= (others => '0');
    read_count <= std_logic_vector(to_unsigned(3, 7));
    en         <= '1';
    wait until rising_edge(clk);
    en         <= '0';

    wait for 5 * CLK_PERIOD;
    assert cs = '0' report "CS did not assert for burst read" severity error;
    wait until cs = '1';
    wait for 10 * CLK_PERIOD;
    assert dr_cnt = 4
      report "Burst read should add 3 more data_ready pulses" severity error;
    assert mosi_byte_cnt = 8
      report "Total bytes shifted: expected 2 + 2 + 4 = 8" severity error;

    report "======== Simulation complete ========";
    report "Total data_ready pulses: " & integer'image(dr_cnt);
    report "Total MOSI bytes shifted: " & integer'image(mosi_byte_cnt);

    wait;
  end process;

end architecture sim;
