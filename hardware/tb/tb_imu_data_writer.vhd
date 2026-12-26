library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

entity tb_imu_data_writer is
end entity tb_imu_data_writer;

architecture sim of tb_imu_data_writer is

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
  signal clk           : std_logic := '0';
  signal rst           : std_logic := '1';

  signal din           : std_logic_vector(7 downto 0)  := (others => '0');
  signal data_ready    : std_logic := '0';
  signal capture_start : std_logic := '0';
  signal capture_en    : std_logic := '0';

  signal data_done     : std_logic;
  signal bram_en       : std_logic;
  signal bram_we       : std_logic_vector(3 downto 0);
  signal bram_addr     : std_logic_vector(31 downto 0);
  signal bram_din      : std_logic_vector(31 downto 0);

  ----------------------------------------------------------------
  -- Write capture
  ----------------------------------------------------------------
  type write_rec_t is record
    addr : std_logic_vector(31 downto 0);
    data : std_logic_vector(31 downto 0);
    we   : std_logic_vector(3 downto 0);
  end record;

  type write_arr_t is array (0 to 2) of write_rec_t;

  signal writes    : write_arr_t := (
    others => (addr => (others => '0'), data => (others => '0'), we => (others => '0'))
  );
  signal write_idx : integer := 0;

begin

  clk <= not clk after CLK_PERIOD / 2;

  ----------------------------------------------------------------
  -- DUT
  ----------------------------------------------------------------
  dut : entity work.imu_data_writer
    port map (
      clk           => clk,
      rst           => rst,
      din           => din,
      data_ready    => data_ready,
      capture_start => capture_start,
      capture_en    => capture_en,
      data_done     => data_done,
      bram_en       => bram_en,
      bram_we       => bram_we,
      bram_addr     => bram_addr,
      bram_din      => bram_din
    );

  ----------------------------------------------------------------
  -- Capture writes into a 3-entry array
  -- write_idx is reset by capture_start so the same array can be
  -- reused for each capture without a second driver on write_idx.
  ----------------------------------------------------------------
  capture_writes : process(clk)
  begin
    if rising_edge(clk) then
      if rst = '1' then
        write_idx <= 0;
      else
        if capture_start = '1' then
          write_idx <= 0;
        end if;

        if bram_en = '1' then
          if write_idx < 3 then
            writes(write_idx).addr <= bram_addr;
            writes(write_idx).data <= bram_din;
            writes(write_idx).we   <= bram_we;
            write_idx              <= write_idx + 1;
          end if;
        end if;
      end if;
    end if;
  end process;

  ----------------------------------------------------------------
  -- Stimulus
  ----------------------------------------------------------------
  stim : process
    variable expected_word : std_logic_vector(31 downto 0);
  begin
    ----------------------------------------------------------
    -- Reset
    ----------------------------------------------------------
    rst <= '1';
    wait for CLK_PERIOD * 5;
    rst <= '0';
    wait for CLK_PERIOD * 2;

    report "=== Test 1: first capture (DEADBEEF pattern) ===";

    ----------------------------------------------------------
    -- Start capture
    ----------------------------------------------------------
    capture_start <= '1';
    wait for CLK_PERIOD;
    capture_start <= '0';
    capture_en    <= '1';

    ----------------------------------------------------------
    -- Send 12 bytes: EF BE AD DE repeated 3x
    ----------------------------------------------------------
    for i in 0 to 11 loop
      case i mod 4 is
        when 0 => din <= x"EF";
        when 1 => din <= x"BE";
        when 2 => din <= x"AD";
        when 3 => din <= x"DE";
        when others => null;
      end case;

      data_ready <= '1';
      wait for CLK_PERIOD;
      data_ready <= '0';
      wait for CLK_PERIOD * 2;   -- gap between bytes
    end loop;

    ----------------------------------------------------------
    -- Wait for data_done
    ----------------------------------------------------------
    wait until data_done = '1';
    report "data_done asserted at " & time'image(now);

    wait for CLK_PERIOD * 2;

    ----------------------------------------------------------
    -- Print and check writes
    ----------------------------------------------------------
    for i in 0 to 2 loop
      report "  Write " & integer'image(i) &
             " addr=0x" & slv_to_string(writes(i).addr) &
             " data=0x" & slv_to_string(writes(i).data) &
             " we=" & slv_to_string(writes(i).we);
    end loop;

    expected_word := x"DEADBEEF";

    assert writes(0).addr = x"00000000" and
           writes(0).data = expected_word and
           writes(0).we   = "1111"
      report "Write 0 mismatch" severity error;

    assert writes(1).addr = x"00000004" and
           writes(1).data = expected_word and
           writes(1).we   = "1111"
      report "Write 1 mismatch" severity error;

    assert writes(2).addr = x"00000008" and
           writes(2).data = expected_word and
           writes(2).we   = "1111"
      report "Write 2 mismatch" severity error;

    report "=== Test 1 PASSED ===";

    capture_en <= '0';
    wait for CLK_PERIOD * 5;

    ----------------------------------------------------------
    -- Test 2: second capture with a different pattern
    ----------------------------------------------------------
    report "=== Test 2: second capture (44332211 pattern) ===";

    -- capture_start will reset write_idx inside capture_writes
    capture_start <= '1';
    wait for CLK_PERIOD;

    -- data_done must deassert on capture_start
    assert data_done = '0'
      report "data_done did not clear on capture_start" severity error;

    capture_start <= '0';
    capture_en    <= '1';

    for i in 0 to 11 loop
      case i mod 4 is
        when 0 => din <= x"11";
        when 1 => din <= x"22";
        when 2 => din <= x"33";
        when 3 => din <= x"44";
        when others => null;
      end case;

      data_ready <= '1';
      wait for CLK_PERIOD;
      data_ready <= '0';
      wait for CLK_PERIOD * 2;
    end loop;

    wait until data_done = '1';
    wait for CLK_PERIOD * 2;

    for i in 0 to 2 loop
      report "  Write " & integer'image(i) &
             " addr=0x" & slv_to_string(writes(i).addr) &
             " data=0x" & slv_to_string(writes(i).data) &
             " we=" & slv_to_string(writes(i).we);
    end loop;

    expected_word := x"44332211";

    assert writes(0).addr = x"00000000" and
           writes(0).data = expected_word and
           writes(0).we   = "1111"
      report "Second capture write 0 mismatch" severity error;

    assert writes(1).addr = x"00000004" and
           writes(1).data = expected_word and
           writes(1).we   = "1111"
      report "Second capture write 1 mismatch" severity error;

    assert writes(2).addr = x"00000008" and
           writes(2).data = expected_word and
           writes(2).we   = "1111"
      report "Second capture write 2 mismatch" severity error;

    report "=== Test 2 PASSED ===";

    capture_en <= '0';
    wait for CLK_PERIOD * 10;

    report "=== SIMULATION PASSED ===" severity note;
    stop;
    wait;
  end process;

end architecture sim;
