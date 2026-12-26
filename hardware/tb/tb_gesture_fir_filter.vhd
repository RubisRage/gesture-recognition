library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.std_logic_textio.all;
use std.textio.all;
use std.env.all;
use work.gesture_pkg.all;

entity tb_gesture_fir_filter is
end entity;

architecture sim of tb_gesture_fir_filter is
  constant CLK_HALF : time := 5 ns;
  signal clk : std_logic := '0';
  signal done : boolean := false;

  signal rst : std_logic := '1';
  signal enable : std_logic := '0';
  signal warm : std_logic := '0';

  signal in_valid : std_logic := '0';
  signal in_ready : std_logic;
  signal in_sample : sample_t := (others => '0');
  signal out_valid : std_logic;
  signal out_ready : std_logic := '0';
  signal out_sample : sample_t;

  signal fir_aresetn : std_logic;
  signal fir_s_tvalid, fir_s_tready : std_logic;
  signal fir_s_tdata : std_logic_vector(15 downto 0);
  signal fir_m_tvalid, fir_m_tready : std_logic;
  signal fir_m_tdata : std_logic_vector(23 downto 0);

  signal busy, warm_done, err_pulse : std_logic;
  signal busy_cycles, last_latency, out_count, err_count : std_logic_vector(31 downto 0);

  signal s_beats, m_beats : integer := 0;

  type vec_t is array (0 to 5) of integer;
  type stim_arr_t is array (0 to 24) of vec_t;
  type seq_arr_t is array (0 to 24) of integer;
  type exp_arr_t is array (0 to 9) of vec_t;
  type exp4_arr_t is array (0 to 3) of vec_t;

begin
  clk <= not clk after CLK_HALF when not done else '0';

  dut : entity work.gesture_fir_filter
    port map (
      clk => clk, rst => rst, enable => enable, warm => warm,
      in_valid => in_valid, in_ready => in_ready, in_sample => in_sample,
      out_valid => out_valid, out_ready => out_ready, out_sample => out_sample,
      fir_aresetn => fir_aresetn,
      fir_s_tvalid => fir_s_tvalid, fir_s_tready => fir_s_tready, fir_s_tdata => fir_s_tdata,
      fir_m_tvalid => fir_m_tvalid, fir_m_tready => fir_m_tready, fir_m_tdata => fir_m_tdata,
      busy => busy, warm_done => warm_done, err_pulse => err_pulse,
      busy_cycles => busy_cycles, last_latency => last_latency,
      out_count => out_count, err_count => err_count
    );

  u_fir : entity work.d_fir_0_0
    port map (
      aresetn => fir_aresetn, aclk => clk,
      s_axis_data_tvalid => fir_s_tvalid, s_axis_data_tready => fir_s_tready,
      s_axis_data_tdata => fir_s_tdata,
      m_axis_data_tvalid => fir_m_tvalid, m_axis_data_tready => fir_m_tready,
      m_axis_data_tdata => fir_m_tdata
    );

  beat_mon : process(clk)
  begin
    if rising_edge(clk) then
      if rst = '1' then
        s_beats <= 0;
        m_beats <= 0;
      else
        if fir_s_tvalid = '1' and fir_s_tready = '1' then
          s_beats <= s_beats + 1;
        end if;
        if fir_m_tvalid = '1' and fir_m_tready = '1' then
          m_beats <= m_beats + 1;
        end if;
      end if;
    end if;
  end process;

  stim : process
    file f_stim : text open read_mode is "firvec/stim.txt";
    file f_warm : text open read_mode is "firvec/exp_warm.txt";
    file f_cold : text open read_mode is "firvec/exp_cold.txt";
    file f_rest : text open read_mode is "firvec/exp_restart.txt";
    file f_sing : text open read_mode is "firvec/exp_single.txt";
    variable l : line;
    variable stim : stim_arr_t;
    variable seqs : seq_arr_t;
    variable exp_warm : exp_arr_t;
    variable exp_cold : exp_arr_t;
    variable exp_rest : exp4_arr_t;
    variable exp_sing : vec_t;
    variable errs : integer := 0;
    variable ok : boolean;
    variable exp_s : integer := 0;
    variable exp_m : integer := 0;
    variable hold_sample : sample_t;
    variable hold_cnt : integer := 0;

    procedure check(cond : boolean; msg : string) is
    begin
      if not cond then
        report "FAIL: " & msg severity error;
        errs := errs + 1;
      end if;
    end procedure;

    procedure send(idx : integer) is
      variable s : sample_t;
    begin
      s := (others => '0');
      s(127 downto 96) := std_logic_vector(to_unsigned(seqs(idx), 32));
      for c in 0 to 5 loop
        s(c*16 + 15 downto c*16) := std_logic_vector(to_signed(stim(idx)(c), 16));
      end loop;
      in_sample <= s;
      in_valid <= '1';
      ok := false;
      for i in 1 to 2000 loop
        wait until rising_edge(clk);
        if in_ready = '1' then ok := true; exit; end if;
      end loop;
      check(ok, "in_ready for sample " & integer'image(seqs(idx)));
      check(busy = '0', "busy low before accept");
      in_valid <= '0';
    end procedure;

    procedure wait_out(exp : vec_t; seq_exp : integer; stall : integer; tag : string) is
      variable s : sample_t;
      variable seen : boolean := false;
    begin
      for i in 1 to 400000 loop
        wait until rising_edge(clk);
        if out_valid = '1' then seen := true; exit; end if;
      end loop;
      check(seen, tag & " out_valid timeout");
      if not seen then
        return;
      end if;
      s := out_sample;
      check(to_integer(unsigned(s(127 downto 96))) = seq_exp,
            tag & " out seq got " & integer'image(to_integer(unsigned(s(127 downto 96)))) &
            " exp " & integer'image(seq_exp));
      for c in 0 to 5 loop
        check(to_integer(signed(s(c*16 + 15 downto c*16))) = exp(c),
              tag & " ch" & integer'image(c) & " got " &
              integer'image(to_integer(signed(s(c*16 + 15 downto c*16)))) &
              " exp " & integer'image(exp(c)));
      end loop;
      check(in_ready = '0', tag & " in_ready low in S_OUT");
      check(busy = '1', tag & " busy high with out_valid");
      for i in 1 to stall loop
        wait until rising_edge(clk);
        check(out_valid = '1', tag & " out_valid held in stall");
        check(out_sample = s, tag & " out_sample held in stall");
      end loop;
      out_ready <= '1';
      wait until rising_edge(clk);
      check(out_valid = '1', tag & " out_valid at handshake");
      check(out_sample = s, tag & " out_sample at handshake");
      out_ready <= '0';
      wait for 1 ns;
      check(out_valid = '0', tag & " out_valid cleared after handshake");
      check(busy = '0', tag & " busy cleared after handshake");
    end procedure;

    procedure wait_ready is
    begin
      ok := false;
      for i in 1 to 200 loop
        wait until rising_edge(clk);
        if fir_aresetn = '1' and in_ready = '1' then ok := true; exit; end if;
      end loop;
      check(ok, "controller ready after enable/reset");
    end procedure;

    procedure check_beats(tag : string) is
    begin
      check(s_beats = exp_s, tag & " input beats got " & integer'image(s_beats) &
            " exp " & integer'image(exp_s));
      check(m_beats = exp_m, tag & " output beats got " & integer'image(m_beats) &
            " exp " & integer'image(exp_m));
    end procedure;
  begin
    -- load stimulus
    for i in 0 to 24 loop
      readline(f_stim, l);
      read(l, seqs(i));
      for c in 0 to 5 loop
        read(l, stim(i)(c));
      end loop;
    end loop;
    for i in 0 to 9 loop
      readline(f_warm, l);
      for c in 0 to 5 loop read(l, exp_warm(i)(c)); end loop;
      readline(f_cold, l);
      for c in 0 to 5 loop read(l, exp_cold(i)(c)); end loop;
    end loop;
    for i in 0 to 3 loop
      readline(f_rest, l);
      for c in 0 to 5 loop read(l, exp_rest(i)(c)); end loop;
    end loop;
    readline(f_sing, l);
    for c in 0 to 5 loop read(l, exp_sing(c)); end loop;

    rst <= '1'; enable <= '0'; warm <= '0';
    in_valid <= '0'; out_ready <= '0';
    wait for 100 ns;
    check(fir_aresetn = '0' and in_ready = '0', "reset outputs");
    check(out_count = x"00000000" and err_count = x"00000000", "reset counters");
    check(warm_done = '0' and busy = '0' and out_valid = '0', "reset status");

    -- 1. Warm first job: 54 preload copies + real (330 beats)
    rst <= '0';
    enable <= '1';
    warm <= '1';
    wait_ready;
    check(err_pulse = '0', "err_pulse idle");
    for idx in 0 to 9 loop
      send(idx);
      if idx = 0 then
        exp_s := 330; exp_m := 330;
        wait_out(exp_warm(0), seqs(0), 7, "warm0");
      else
        exp_s := exp_s + 6; exp_m := exp_m + 6;
        wait_out(exp_warm(idx), seqs(idx), 0, "warm" & integer'image(idx));
      end if;
      check(out_count = std_logic_vector(to_unsigned(idx + 1, 32)), "out_count warm");
      check(warm_done = '1', "warm_done after warm job");
      check(err_count = x"00000000", "err_count warm");
      check(err_pulse = '0', "err_pulse warm");
      check_beats("warm" & integer'image(idx));
    end loop;
    check(unsigned(busy_cycles) > 0, "busy_cycles counted");
    check(unsigned(last_latency) > 0, "last_latency counted");
    report "DBG warm done out_count=" & integer'image(to_integer(unsigned(out_count))) &
           " busy_cycles=" & integer'image(to_integer(unsigned(busy_cycles))) &
           " last_latency=" & integer'image(to_integer(unsigned(last_latency)));

    -- 2. Disable, then cold restart: zero preload (330 beats on first job)
    enable <= '0';
    for i in 1 to 5 loop wait until rising_edge(clk); end loop;
    check(warm_done = '0' and in_ready = '0' and fir_aresetn = '0' and out_valid = '0',
          "disabled state");
    check(out_count = std_logic_vector(to_unsigned(10, 32)), "counters kept on disable");
    enable <= '1';
    warm <= '0';
    wait_ready;
    for idx in 10 to 19 loop
      send(idx);
      if idx = 10 then
        exp_s := exp_s + 330; exp_m := exp_m + 330;
        wait_out(exp_cold(0), seqs(idx), 2, "cold0");
      else
        exp_s := exp_s + 6; exp_m := exp_m + 6;
        wait_out(exp_cold(idx - 10), seqs(idx), 0, "cold" & integer'image(idx - 10));
      end if;
      check(out_count = std_logic_vector(to_unsigned(idx + 1, 32)), "out_count cold");
      check(warm_done = '1', "warm_done cold");
      check(err_count = x"00000000", "err_count cold");
      check_beats("cold" & integer'image(idx - 10));
    end loop;

    -- 3. Disable, then warm restart: preload again (330 beats)
    enable <= '0';
    for i in 1 to 5 loop wait until rising_edge(clk); end loop;
    check(warm_done = '0', "warm_done cleared on disable");
    enable <= '1';
    warm <= '1';
    wait_ready;
    for idx in 20 to 23 loop
      send(idx);
      if idx = 20 then
        exp_s := exp_s + 330; exp_m := exp_m + 330;
        wait_out(exp_rest(0), seqs(20), 3, "restart0");
      else
        exp_s := exp_s + 6; exp_m := exp_m + 6;
        wait_out(exp_rest(idx - 20), seqs(idx), 0, "restart" & integer'image(idx - 20));
      end if;
      check(out_count = std_logic_vector(to_unsigned(idx + 1, 32)), "out_count restart");
      check(warm_done = '1', "warm_done restart");
      check_beats("restart" & integer'image(idx - 20));
    end loop;

    -- 4. Datapath reset clears counters and restarts warm sequence
    rst <= '1';
    for i in 1 to 4 loop wait until rising_edge(clk); end loop;
    check(out_count = x"00000000" and busy_cycles = x"00000000" and
          last_latency = x"00000000" and err_count = x"00000000", "rst clears counters");
    check(warm_done = '0' and busy = '0' and out_valid = '0' and fir_aresetn = '0',
          "rst clears status");
    rst <= '0';
    enable <= '1';
    warm <= '1';
    wait_ready;
    exp_s := 0; exp_m := 0;
    send(24);
    exp_s := 330; exp_m := 330;
    wait_out(exp_sing, seqs(24), 2, "single");
    check(out_count = x"00000001", "out_count after rst");
    check(warm_done = '1', "warm_done after rst");
    check(err_count = x"00000000", "err_count after rst");
    check_beats("single");

    if errs = 0 then
      report "TB_GESTURE_FIR_FILTER PASS" severity note;
    else
      report "TB_GESTURE_FIR_FILTER FAIL errors=" & integer'image(errs) severity failure;
    end if;
    done <= true;
    std.env.stop;
    wait;
  end process;
end architecture;
