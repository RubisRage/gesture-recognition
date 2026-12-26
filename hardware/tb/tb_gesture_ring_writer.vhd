library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;
use work.gesture_pkg.all;

entity tb_gesture_ring_writer is
end entity;

architecture sim of tb_gesture_ring_writer is
  signal clk : std_logic := '0';
  signal rst : std_logic := '1';
  signal stall : std_logic := '0';
  signal in_valid : std_logic := '0';
  signal in_ready : std_logic;
  signal in_sample : sample_t := (others => '0');
  signal bram_en : std_logic;
  signal bram_we : std_logic_vector(3 downto 0);
  signal bram_addr : std_logic_vector(31 downto 0);
  signal bram_din : std_logic_vector(31 downto 0);
  signal write_count, wrap_count : std_logic_vector(31 downto 0);
  signal done : boolean := false;

  function mk_sample(seq : natural; base : integer) return sample_t is
    variable s : sample_t;
    variable v : signed(15 downto 0);
  begin
    s(127 downto 96) := std_logic_vector(to_unsigned(seq, 32));
    for c in 0 to 5 loop
      v := to_signed(base + c * 100, 16);
      s(c*16 + 15 downto c*16) := std_logic_vector(v);
    end loop;
    return s;
  end function;

begin
  clk <= not clk after 5 ns when not done else '0';

  dut : entity work.gesture_ring_writer
    port map (
      clk => clk, rst => rst, stall => stall,
      in_valid => in_valid, in_ready => in_ready, in_sample => in_sample,
      bram_en => bram_en, bram_we => bram_we, bram_addr => bram_addr,
      bram_din => bram_din, write_count => write_count, wrap_count => wrap_count
    );

  stim : process
    variable errs : integer := 0;
    variable s : sample_t;
    variable exp_addr : unsigned(31 downto 0);
    variable exp_din : std_logic_vector(31 downto 0);

    procedure check(cond : boolean; msg : string) is
    begin
      if not cond then
        report "FAIL: " & msg severity error;
        errs := errs + 1;
      end if;
    end procedure;

    procedure push(seq : natural; base : integer; stall_mid : boolean) is
    begin
      s := mk_sample(seq, base);
      in_sample <= s;
      in_valid <= '1';
      loop
        wait until rising_edge(clk);
        exit when in_ready = '1';
      end loop;
      in_valid <= '0';
      exp_addr := to_unsigned((seq mod 1024) * 16, 32);
      for w in 0 to 3 loop
        if stall_mid and w = 1 then
          stall <= '1';
        end if;
        wait until rising_edge(clk);
        check(bram_en = '1' and bram_we = "1111", "bram enable/we");
        check(unsigned(bram_addr) = exp_addr + to_unsigned(w * 4, 32),
              "bram address seq=" & integer'image(seq) & " word=" & integer'image(w) &
              " got=" & integer'image(to_integer(unsigned(bram_addr))) &
              " exp=" & integer'image(to_integer(exp_addr + to_unsigned(w * 4, 32))));
        case w is
          when 0 => exp_din := s(127 downto 96);
          when 1 => exp_din := s(31 downto 0);
          when 2 => exp_din := s(63 downto 32);
          when others => exp_din := s(95 downto 64);
        end case;
        check(bram_din = exp_din, "bram din word=" & integer'image(w));
      end loop;
      stall <= '0';
      -- writer returns to IDLE after the last word edge; one idle edge
      wait until rising_edge(clk);
      check(bram_en = '0' and bram_we = "0000", "bram idle");
    end procedure;
  begin
    rst <= '1';
    wait for 25 ns;
    check(in_ready = '0' and bram_en = '0', "reset outputs");
    rst <= '0';
    wait until rising_edge(clk);
    check(in_ready = '1', "ready after reset");

    stall <= '1';
    wait until rising_edge(clk);
    check(in_ready = '0', "stalled ready low");
    in_valid <= '1';
    for i in 1 to 5 loop
      wait until rising_edge(clk);
      check(bram_en = '0' and write_count = x"00000000", "no accept while stalled");
    end loop;
    in_valid <= '0';
    stall <= '0';
    wait until rising_edge(clk);
    check(in_ready = '1', "ready after stall release");

    push(0, 10, false);
    check(write_count = x"00000001" and wrap_count = x"00000000", "counts after seq 0");
    push(1, 20, true);
    check(write_count = x"00000002" and wrap_count = x"00000000", "counts after seq 1");
    push(1023, 30, false);
    check(write_count = x"00000003" and wrap_count = x"00000000", "counts after seq 1023");
    push(1024, 40, false);
    check(write_count = x"00000004" and wrap_count = x"00000001", "wrap at seq 1024");
    push(2048, 50, false);
    check(write_count = x"00000005" and wrap_count = x"00000002", "wrap at seq 2048");
    push(1025, 60, false);
    check(wrap_count = x"00000002", "no wrap off slot 0");

    -- reset clears counters
    rst <= '1';
    wait until rising_edge(clk);
    rst <= '0';
    wait until rising_edge(clk);
    check(write_count = x"00000000" and wrap_count = x"00000000", "reset clears counts");

    if errs = 0 then
      report "TB_GESTURE_RING_WRITER PASS" severity note;
    else
      report "TB_GESTURE_RING_WRITER FAIL errors=" & integer'image(errs) severity failure;
    end if;
    done <= true;
    std.env.stop;
    wait;
  end process;
end architecture;
