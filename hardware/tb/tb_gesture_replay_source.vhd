library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;
use work.gesture_pkg.all;

entity tb_gesture_replay_source is
end entity;

architecture sim of tb_gesture_replay_source is
  signal clk : std_logic := '0';
  signal rst : std_logic := '1';
  signal src_en : std_logic := '0';
  signal mbox_push : std_logic := '0';
  signal w0, w1, w2 : std_logic_vector(31 downto 0) := (others => '0');
  signal out_valid : std_logic;
  signal out_ready : std_logic := '0';
  signal out_sample : sample_t;
  signal mailbox_ready, push_reject : std_logic;
  signal seq_out : std_logic_vector(31 downto 0);
  signal done : boolean := false;
begin
  clk <= not clk after 5 ns when not done else '0';

  dut : entity work.gesture_replay_source
    port map (
      clk => clk, rst => rst, src_en => src_en,
      mbox_push => mbox_push, mbox_w0 => w0, mbox_w1 => w1, mbox_w2 => w2,
      out_valid => out_valid, out_ready => out_ready, out_sample => out_sample,
      mailbox_ready => mailbox_ready, push_reject => push_reject, seq_out => seq_out
    );

  stim : process
    variable errs : integer := 0;
    procedure check(cond : boolean; msg : string) is
    begin
      if not cond then
        report "FAIL: " & msg severity error;
        errs := errs + 1;
      end if;
    end procedure;

    procedure do_push(a0, a1, a2 : std_logic_vector(31 downto 0)) is
    begin
      w0 <= a0; w1 <= a1; w2 <= a2;
      mbox_push <= '1';
      wait until rising_edge(clk);
      mbox_push <= '0';
    end procedure;
  begin
    rst <= '1';
    wait for 25 ns;
    check(mailbox_ready = '0' and out_valid = '0', "reset outputs");
    rst <= '0';
    wait until rising_edge(clk);
    check(mailbox_ready = '0', "disabled mailbox not ready");

    -- push while disabled is rejected
    do_push(x"11111111", x"22222222", x"33333333");
    wait until rising_edge(clk);
    check(push_reject = '1', "reject while disabled");
    wait until rising_edge(clk);
    check(push_reject = '0' and out_valid = '0', "no pending while disabled");

    src_en <= '1';
    wait until rising_edge(clk);
    check(mailbox_ready = '1' and out_valid = '0' and seq_out = x"00000000", "enabled idle");
    do_push(x"AAAAAAAA", x"BBBBBBBB", x"CCCCCCCC");
    wait until rising_edge(clk);
    check(out_valid = '1', "out_valid after push");
    -- sample is 128 bits: seq(32) & w2 & w1 & w0 = 32+96=128
    check(out_sample(127 downto 96) = x"00000000" and
          out_sample(95 downto 64) = x"CCCCCCCC" and
          out_sample(63 downto 32) = x"BBBBBBBB" and
          out_sample(31 downto 0) = x"AAAAAAAA", "sample packing");
    check(mailbox_ready = '0', "mailbox busy while pending");

    -- push while pending rejected
    do_push(x"01010101", x"02020202", x"03030303");
    wait until rising_edge(clk);
    check(push_reject = '1', "reject while pending");
    check(out_valid = '1' and out_sample(31 downto 0) = x"AAAAAAAA", "pending held");
    wait until rising_edge(clk);
    check(push_reject = '0', "reject one-cycle pulse");

    -- accept downstream
    out_ready <= '1';
    wait until rising_edge(clk);  -- handshake at this edge
    out_ready <= '0';
    wait until rising_edge(clk);
    check(out_valid = '0' and mailbox_ready = '1', "consumed");
    check(seq_out = x"00000001", "seq incremented");

    -- next push gets seq 1
    do_push(x"00000001", x"00000002", x"00000003");
    wait until rising_edge(clk);
    check(out_valid = '1' and out_sample(127 downto 96) = x"00000001", "seq 1 assigned");
    out_ready <= '1';
    wait until rising_edge(clk);
    out_ready <= '0';
    wait until rising_edge(clk);
    check(seq_out = x"00000002", "seq 2");

    -- disable clears pending, no reject, seq preserved
    do_push(x"DEADBEEF", x"00000000", x"00000000");
    wait until rising_edge(clk);
    check(out_valid = '1', "pending before disable");
    src_en <= '0';
    wait until rising_edge(clk);
    check(out_valid = '0' and mailbox_ready = '0', "disabled clears pending");
    check(seq_out = x"00000002", "seq preserved on disable");
    src_en <= '1';
    wait until rising_edge(clk);
    check(mailbox_ready = '1', "re-enabled");
    do_push(x"000000AA", x"000000BB", x"000000CC");
    wait until rising_edge(clk);
    check(out_valid = '1' and out_sample(127 downto 96) = x"00000002", "seq continues");

    -- reset clears sequence and pending
    rst <= '1';
    wait until rising_edge(clk);
    rst <= '0';
    out_ready <= '1';
    wait until rising_edge(clk);
    out_ready <= '0';
    wait until rising_edge(clk);
    check(out_valid = '0' and seq_out = x"00000000", "reset clears");

    if errs = 0 then
      report "TB_GESTURE_REPLAY_SOURCE PASS" severity note;
    else
      report "TB_GESTURE_REPLAY_SOURCE FAIL errors=" & integer'image(errs) severity failure;
    end if;
    done <= true;
    std.env.stop;
    wait;
  end process;
end architecture;
