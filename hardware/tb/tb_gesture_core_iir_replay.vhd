library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.std_logic_textio.all;
use std.textio.all;
use std.env.all;
use work.gesture_pkg.all;

-- Integrated IIR replay path: AXI-Lite control -> replay mailbox -> IIR
-- boundary controller -> packaged HLS iir_filter core -> ring writer -> ring
-- BRAM write port.  Verifies iirvec bit-exact results, warm/cold/restart
-- arming, forced ring stalls, malformed short/long frames and recovery,
-- status/error flags, counters and datapath reset.
entity tb_gesture_core_iir_replay is
end entity;

architecture sim of tb_gesture_core_iir_replay is
  constant CLK_HALF : time := 5 ns;
  signal clk  : std_logic := '0';
  signal done : boolean := false;
  signal rst  : std_logic := '1';

  signal awaddr  : std_logic_vector(11 downto 0) := (others => '0');
  signal awprot  : std_logic_vector(2 downto 0) := "000";
  signal awvalid : std_logic := '0';
  signal awready : std_logic;
  signal wdata   : std_logic_vector(31 downto 0) := (others => '0');
  signal wstrb   : std_logic_vector(3 downto 0) := "1111";
  signal wvalid  : std_logic := '0';
  signal wready  : std_logic;
  signal bresp   : std_logic_vector(1 downto 0);
  signal bvalid  : std_logic;
  signal bready  : std_logic := '0';
  signal araddr  : std_logic_vector(11 downto 0) := (others => '0');
  signal arprot  : std_logic_vector(2 downto 0) := "000";
  signal arvalid : std_logic := '0';
  signal arready : std_logic;
  signal rdata   : std_logic_vector(31 downto 0);
  signal rresp   : std_logic_vector(1 downto 0);
  signal rvalid  : std_logic;
  signal rready  : std_logic := '0';

  signal ring0_en   : std_logic;
  signal ring0_we   : std_logic_vector(3 downto 0);
  signal ring0_addr : std_logic_vector(31 downto 0);
  signal ring0_din  : std_logic_vector(31 downto 0);
  signal ring1_en   : std_logic;
  signal ring1_we   : std_logic_vector(3 downto 0);
  signal ring1_addr : std_logic_vector(31 downto 0);
  signal ring1_din  : std_logic_vector(31 downto 0);

  signal iir_ap_rst_n, iir_ap_start, iir_ap_done, iir_ap_idle, iir_ap_ready : std_logic;
  signal iir_in_tdata : std_logic_vector(15 downto 0);
  signal iir_in_tvalid, iir_in_tready : std_logic;
  signal iir_in_tkeep, iir_in_tstrb : std_logic_vector(1 downto 0);
  signal iir_in_tlast : std_logic_vector(0 downto 0);
  signal iir_out_tdata : std_logic_vector(15 downto 0);
  signal iir_out_tvalid, iir_out_tready : std_logic;
  signal iir_out_tkeep, iir_out_tstrb : std_logic_vector(1 downto 0);
  signal iir_out_tlast : std_logic_vector(0 downto 0);
  signal iir_reset_arm, iir_warm_start, iir_framing_error : std_logic_vector(0 downto 0);

  signal s_beats, m_beats, start_count : integer := 0;
  signal last_start_reset, last_start_warm : std_logic := '0';

  type mem_t is array (0 to 4095) of std_logic_vector(31 downto 0);
  signal ring_mem : mem_t := (others => (others => '0'));
  signal bram_write_cycles : integer := 0;
  signal bram_protocol_err : integer := 0;

  type vec_t is array (0 to 5) of integer;
  type arr20_t is array (0 to 19) of vec_t;
  type arr4_t is array (0 to 3) of vec_t;
  type arr3_t is array (0 to 2) of vec_t;
  type arr50_t is array (0 to 49) of vec_t;
  type seq_arr_t is array (0 to 49) of integer;
  type push_t is record
    w0, w1, w2 : std_logic_vector(31 downto 0);
  end record;
  constant ZERO_VEC : vec_t := (others => 0);

  function pack(v : vec_t) return push_t is
    variable p : push_t;
    variable s : std_logic_vector(95 downto 0);
  begin
    for c in 0 to 5 loop
      s(c*16 + 15 downto c*16) := std_logic_vector(to_signed(v(c), 16));
    end loop;
    p.w0 := s(31 downto 0);
    p.w1 := s(63 downto 32);
    p.w2 := s(95 downto 64);
    return p;
  end function;
begin
  clk <= not clk after CLK_HALF when not done else '0';

  dut : entity work.gesture_pl_core
    generic map (
      VARIANT_ID  => x"47530018",
      FILTER_MODE => 2,
      SOURCE_MODE => 1
    )
    port map (
      clk => clk, rst => rst,
      s_axi_awaddr => awaddr, s_axi_awprot => awprot, s_axi_awvalid => awvalid,
      s_axi_awready => awready, s_axi_wdata => wdata, s_axi_wstrb => wstrb,
      s_axi_wvalid => wvalid, s_axi_wready => wready, s_axi_bresp => bresp,
      s_axi_bvalid => bvalid, s_axi_bready => bready,
      s_axi_araddr => araddr, s_axi_arprot => arprot, s_axi_arvalid => arvalid,
      s_axi_arready => arready, s_axi_rdata => rdata, s_axi_rresp => rresp,
      s_axi_rvalid => rvalid, s_axi_rready => rready,
      ring0_bram_en => ring0_en, ring0_bram_we => ring0_we,
      ring0_bram_addr => ring0_addr, ring0_bram_din => ring0_din,
      ring1_bram_en => ring1_en, ring1_bram_we => ring1_we,
      ring1_bram_addr => ring1_addr, ring1_bram_din => ring1_din,
      clk5 => '0', rst5_n => '0', miso => '0',
      mosi => open, sclk => open, cs => open,
      cfg_done_led => open, timeout_led => open, busy_led => open,
      fir_aresetn => open, fir_s_tvalid => open, fir_s_tready => '0',
      fir_s_tdata => open, fir_m_tvalid => '0', fir_m_tready => open,
      fir_m_tdata => (others => '0'),
      iir_ap_rst_n => iir_ap_rst_n, iir_ap_start => iir_ap_start,
      iir_ap_done => iir_ap_done, iir_ap_idle => iir_ap_idle,
      iir_ap_ready => iir_ap_ready,
      iir_in_tdata => iir_in_tdata, iir_in_tvalid => iir_in_tvalid,
      iir_in_tready => iir_in_tready, iir_in_tkeep => iir_in_tkeep,
      iir_in_tstrb => iir_in_tstrb, iir_in_tlast => iir_in_tlast,
      iir_out_tdata => iir_out_tdata, iir_out_tvalid => iir_out_tvalid,
      iir_out_tready => iir_out_tready, iir_out_tkeep => iir_out_tkeep,
      iir_out_tstrb => iir_out_tstrb, iir_out_tlast => iir_out_tlast,
      iir_reset_arm => iir_reset_arm, iir_warm_start => iir_warm_start,
      iir_framing_error => iir_framing_error
    );

  u_iir : entity work.iir_filter
    port map (
      ap_clk => clk, ap_rst_n => iir_ap_rst_n, ap_start => iir_ap_start,
      ap_done => iir_ap_done, ap_idle => iir_ap_idle, ap_ready => iir_ap_ready,
      in_stream_TDATA => iir_in_tdata, in_stream_TVALID => iir_in_tvalid,
      in_stream_TREADY => iir_in_tready, in_stream_TKEEP => iir_in_tkeep,
      in_stream_TSTRB => iir_in_tstrb, in_stream_TLAST => iir_in_tlast,
      out_stream_TDATA => iir_out_tdata, out_stream_TVALID => iir_out_tvalid,
      out_stream_TREADY => iir_out_tready, out_stream_TKEEP => iir_out_tkeep,
      out_stream_TSTRB => iir_out_tstrb, out_stream_TLAST => iir_out_tlast,
      reset_arm => iir_reset_arm, warm_start => iir_warm_start,
      framing_error => iir_framing_error
    );

  beat_mon : process(clk)
  begin
    if rising_edge(clk) then
      if rst = '1' then
        s_beats <= 0;
        m_beats <= 0;
        start_count <= 0;
        last_start_reset <= '0';
        last_start_warm <= '0';
      else
        if iir_ap_start = '1' then
          last_start_reset <= iir_reset_arm(0);
          last_start_warm <= iir_warm_start(0);
          start_count <= start_count + 1;
        end if;
        if iir_in_tvalid = '1' and iir_in_tready = '1' then
          s_beats <= s_beats + 1;
        end if;
        if iir_out_tvalid = '1' and iir_out_tready = '1' then
          m_beats <= m_beats + 1;
        end if;
      end if;
    end if;
  end process;

  bram : process(clk)
  begin
    if rising_edge(clk) then
      if ring0_en = '1' then
        bram_write_cycles <= bram_write_cycles + 1;
        if ring0_we /= "1111" or ring0_addr(1 downto 0) /= "00" or
           unsigned(ring0_addr) > to_unsigned(16#3FF0#, 32) then
          bram_protocol_err <= bram_protocol_err + 1;
        end if;
        ring_mem(to_integer(unsigned(ring0_addr(13 downto 2)))) <= ring0_din;
      end if;
    end if;
  end process;

  stim : process
    file f_stim : text open read_mode is "iirvec/stim.txt";
    file f_warm : text open read_mode is "iirvec/exp_warm.txt";
    file f_cold : text open read_mode is "iirvec/exp_cold.txt";
    file f_rest : text open read_mode is "iirvec/exp_rest.txt";
    file f_mid  : text open read_mode is "iirvec/exp_mid.txt";
    file f_sing : text open read_mode is "iirvec/exp_single.txt";
    variable l : line;
    variable stim : arr50_t;
    variable seqs : seq_arr_t;
    variable exp_warm, exp_cold : arr20_t;
    variable exp_rest : arr4_t;
    variable exp_mid : arr3_t;
    variable exp_sing : vec_t;
    variable errs : integer := 0;
    variable ok : boolean;
    variable rv : std_logic_vector(31 downto 0);
    variable exp_writes : integer := 0;
    variable bram_snapshot : integer;
    variable exp_s, exp_m : integer := 0;

    procedure check(cond : boolean; msg : string) is
    begin
      if not cond then
        report "FAIL: " & msg severity error;
        errs := errs + 1;
      end if;
    end procedure;

    procedure axi_write(addr : std_logic_vector(11 downto 0);
                        data : std_logic_vector(31 downto 0)) is
      variable aw_d, w_d : boolean := false;
    begin
      awaddr <= addr; awvalid <= '1'; wdata <= data; wstrb <= "1111";
      wvalid <= '1'; bready <= '1';
      while not (aw_d and w_d) loop
        wait until rising_edge(clk);
        if awvalid = '1' and awready = '1' then aw_d := true; awvalid <= '0'; end if;
        if wvalid = '1' and wready = '1' then w_d := true; wvalid <= '0'; end if;
      end loop;
      ok := false;
      for i in 1 to 20 loop
        wait until rising_edge(clk);
        if bvalid = '1' then ok := true; exit; end if;
      end loop;
      check(ok, "bvalid timeout");
      bready <= '0';
      wait until rising_edge(clk);
    end procedure;

    procedure axi_read(addr : std_logic_vector(11 downto 0);
                       variable data : out std_logic_vector(31 downto 0)) is
    begin
      araddr <= addr; arvalid <= '1'; rready <= '1';
      ok := false;
      for i in 1 to 20 loop
        wait until rising_edge(clk);
        if arready = '1' then ok := true; exit; end if;
      end loop;
      check(ok, "arready timeout");
      arvalid <= '0';
      ok := false;
      for i in 1 to 20 loop
        wait until rising_edge(clk);
        if rvalid = '1' then ok := true; exit; end if;
      end loop;
      check(ok, "rvalid timeout");
      data := rdata;
      rready <= '0';
      wait until rising_edge(clk);
    end procedure;

    procedure write_reg(off : integer; data : std_logic_vector(31 downto 0)) is
    begin
      axi_write(std_logic_vector(to_unsigned(off, 12)), data);
    end procedure;

    procedure read_reg(off : integer; variable data : out std_logic_vector(31 downto 0)) is
    begin
      axi_read(std_logic_vector(to_unsigned(off, 12)), data);
    end procedure;

    procedure mailbox_push(v : vec_t) is
      variable p : push_t;
    begin
      p := pack(v);
      write_reg(16#010#, p.w0);
      write_reg(16#014#, p.w1);
      write_reg(16#018#, p.w2);
      write_reg(16#01C#, x"00000001");
    end procedure;

    procedure check_slot(seq_exp : integer; v : vec_t; tag : string) is
      variable base : integer;
      variable w : std_logic_vector(31 downto 0);
    begin
      base := (seq_exp mod 1024) * 4;
      w := ring_mem(base);
      check(w = std_logic_vector(to_unsigned(seq_exp, 32)),
            tag & " slot seq got " & integer'image(to_integer(unsigned(w))) &
            " exp " & integer'image(seq_exp));
      w := ring_mem(base + 1);
      check(to_integer(signed(w(15 downto 0))) = v(0) and
            to_integer(signed(w(31 downto 16))) = v(1),
            tag & " slot ch0/ch1");
      w := ring_mem(base + 2);
      check(to_integer(signed(w(15 downto 0))) = v(2) and
            to_integer(signed(w(31 downto 16))) = v(3),
            tag & " slot ch2/ch3");
      w := ring_mem(base + 3);
      check(to_integer(signed(w(15 downto 0))) = v(4) and
            to_integer(signed(w(31 downto 16))) = v(5),
            tag & " slot ch4/ch5");
    end procedure;

    procedure wait_bram(expected : integer; tag : string) is
    begin
      ok := false;
      for i in 1 to 10000 loop
        wait until rising_edge(clk);
        if bram_write_cycles >= expected then ok := true; exit; end if;
      end loop;
      check(ok, tag & " bram writes timeout got " & integer'image(bram_write_cycles) &
            " exp " & integer'image(expected));
      wait until rising_edge(clk);
    end procedure;

    procedure push_and_wait(v : vec_t; seq_exp : integer; exp : vec_t; tag : string) is
    begin
      mailbox_push(v);
      wait_bram(exp_writes + 4, tag);
      exp_writes := exp_writes + 4;
      wait until rising_edge(clk);
      check(bram_write_cycles = exp_writes, tag & " exactly 4 ring words");
      check_slot(seq_exp, exp, tag);
    end procedure;

    procedure check_beats(tag : string) is
    begin
      check(s_beats = exp_s, tag & " input beats got " & integer'image(s_beats) &
            " exp " & integer'image(exp_s));
      check(m_beats = exp_m, tag & " output beats got " & integer'image(m_beats) &
            " exp " & integer'image(exp_m));
    end procedure;

  begin
    for i in 0 to 49 loop
      readline(f_stim, l);
      read(l, seqs(i));
      for c in 0 to 5 loop read(l, stim(i)(c)); end loop;
    end loop;
    for i in 0 to 19 loop
      readline(f_warm, l);
      for c in 0 to 5 loop read(l, exp_warm(i)(c)); end loop;
      readline(f_cold, l);
      for c in 0 to 5 loop read(l, exp_cold(i)(c)); end loop;
    end loop;
    for i in 0 to 3 loop
      readline(f_rest, l);
      for c in 0 to 5 loop read(l, exp_rest(i)(c)); end loop;
    end loop;
    for i in 0 to 2 loop
      readline(f_mid, l);
      for c in 0 to 5 loop read(l, exp_mid(i)(c)); end loop;
    end loop;
    readline(f_sing, l);
    for c in 0 to 5 loop read(l, exp_sing(c)); end loop;

    rst <= '1';
    wait for 60 ns;
    rst <= '0';
    wait for 20 ns;

    read_reg(16#000#, rv);
    check(rv = x"47530018", "VARIANT_ID iir replay cnn");

    -- 1. Warm start, 20 real samples
    write_reg(16#004#, x"00000007");
    for i in 1 to 20 loop wait until rising_edge(clk); end loop;
    for i in 0 to 19 loop
      if i = 5 then
        -- Forced ring stall on sample 5
        write_reg(16#004#, x"00000027");
        bram_snapshot := bram_write_cycles;
        mailbox_push(stim(i));
        for k in 1 to 500 loop wait until rising_edge(clk); end loop;
        check(bram_write_cycles = bram_snapshot, "stalled sample not written");
        read_reg(16#008#, rv);
        check(rv(8) = '1' and rv(1) = '1', "stall status busy");
        read_reg(16#030#, rv);
        check(rv = x"00000006", "IIR produced output during stall");
        write_reg(16#004#, x"00000007");
        wait_bram(exp_writes + 4, "stalled5");
        exp_writes := exp_writes + 4;
        wait until rising_edge(clk);
        check(bram_write_cycles = exp_writes, "stalled5 exactly 4 ring words");
        check_slot(5, exp_warm(5), "stalled5");
      else
        push_and_wait(stim(i), i, exp_warm(i), "warm" & integer'image(i));
      end if;
      read_reg(16#030#, rv);
      check(to_integer(unsigned(rv)) = i + 1, "warm out count " & integer'image(i + 1));
      read_reg(16#038#, rv);
      check(to_integer(unsigned(rv)) = i + 1, "warm ring write " & integer'image(i + 1));
    end loop;
    exp_s := exp_s + 120; exp_m := exp_m + 120;
    check_beats("warm");
    check(last_start_reset = '0' and last_start_warm = '0', "warm later arm flags");
    check(start_count = 20, "warm start count 20");
    read_reg(16#034#, rv);
    check(rv = x"00000000", "warm err count 0");
    read_reg(16#008#, rv);
    check(rv(2) = '1' and rv(3) = '0', "warm done no framing error");
    read_reg(16#02C#, rv);
    check(unsigned(rv) > 0 and unsigned(rv) < 200, "warm latency bounded");
    report "DBG iir core warm last_latency=" &
           integer'image(to_integer(unsigned(rv)));
    read_reg(16#028#, rv);
    report "DBG iir core warm busy_cycles=" &
           integer'image(to_integer(unsigned(rv)));
    check(ring1_en = '0', "ring1 idle iir replay");

    -- 2. Disable, then cold restart
    write_reg(16#004#, x"00000000");
    for i in 1 to 20 loop wait until rising_edge(clk); end loop;
    read_reg(16#008#, rv);
    check(rv(1) = '0' and rv(2) = '0', "disabled status");
    read_reg(16#038#, rv);
    check(rv = x"00000014", "counters kept on disable");
    write_reg(16#004#, x"00000003");
    for i in 1 to 20 loop wait until rising_edge(clk); end loop;
    for i in 0 to 19 loop
      push_and_wait(stim(20 + i), 20 + i, exp_cold(i), "cold" & integer'image(i));
      if i = 0 then
        check(last_start_reset = '1' and last_start_warm = '0', "cold first arm flags");
      elsif i = 1 then
        check(last_start_reset = '0' and last_start_warm = '0', "cold later arm flags");
      end if;
      exp_s := exp_s + 6; exp_m := exp_m + 6;
    end loop;
    check_beats("cold");
    read_reg(16#038#, rv);
    check(rv = x"00000028", "ring write count 40");
    read_reg(16#030#, rv);
    check(rv = x"00000028", "out count 40");
    read_reg(16#034#, rv);
    check(rv = x"00000000", "cold err count 0");
    read_reg(16#008#, rv);
    check(rv(2) = '1' and rv(3) = '0', "cold done status");

    -- 3. Disable, then warm restart (4 samples); state is rebuilt from the
    -- new first sample.  This matches the vector sequence of iirvec.
    write_reg(16#004#, x"00000000");
    for i in 1 to 20 loop wait until rising_edge(clk); end loop;
    write_reg(16#004#, x"00000007");
    for i in 1 to 20 loop wait until rising_edge(clk); end loop;
    for i in 0 to 3 loop
      push_and_wait(stim(40 + i), 40 + i, exp_rest(i), "restart" & integer'image(i));
      if i = 0 then
        check(last_start_reset = '1' and last_start_warm = '1', "restart first arm flags");
      elsif i = 1 then
        check(last_start_reset = '0' and last_start_warm = '0', "restart later arm flags");
      end if;
      exp_s := exp_s + 6; exp_m := exp_m + 6;
    end loop;
    check_beats("restart");
    read_reg(16#038#, rv);
    check(rv = x"0000002C", "ring write count 44");
    read_reg(16#030#, rv);
    check(rv = x"0000002C", "out count 44");
    read_reg(16#034#, rv);
    check(rv = x"00000000", "restart err count 0");
    read_reg(16#008#, rv);
    check(rv(2) = '1' and rv(3) = '0', "restart done status");

    -- 4. Malformed frames in mid-stream (debug_cfg 1 short, 2 long)
    -- seq 44: short 4-beat frame -> zero output, error 1
    write_reg(16#048#, x"00000001");
    for i in 1 to 3 loop wait until rising_edge(clk); end loop;
    push_and_wait(stim(44), 44, ZERO_VEC, "short");
    exp_s := exp_s + 4; exp_m := exp_m + 6;
    wait until rising_edge(clk);
    check_beats("short");
    read_reg(16#034#, rv);
    check(rv = x"00000001", "short err count 1");
    read_reg(16#008#, rv);
    check(rv(3) = '1', "short framing sticky");
    check(last_start_reset = '0' and last_start_warm = '0', "short arm flags 0/0");

    -- seq 45: valid -> exp_mid(0), no new error
    write_reg(16#048#, x"00000000");
    push_and_wait(stim(45), 45, exp_mid(0), "short_recover");
    exp_s := exp_s + 6; exp_m := exp_m + 6;
    wait until rising_edge(clk);
    check_beats("short_recover");
    read_reg(16#034#, rv);
    check(rv = x"00000001", "recover err count still 1");
    -- STATUS_CLEAR clears the sticky framing flag but not err_count
    write_reg(16#00C#, x"00000001");
    read_reg(16#008#, rv);
    check(rv(3) = '0', "status clear framing sticky");
    read_reg(16#034#, rv);
    check(rv = x"00000001", "status clear keeps err_count");

    -- seq 46: long 8-beat frame -> zero output, error 2
    write_reg(16#048#, x"00000002");
    for i in 1 to 3 loop wait until rising_edge(clk); end loop;
    push_and_wait(stim(46), 46, ZERO_VEC, "long");
    exp_s := exp_s + 8; exp_m := exp_m + 6;
    wait until rising_edge(clk);
    check_beats("long");
    read_reg(16#034#, rv);
    check(rv = x"00000002", "long err count 2");
    read_reg(16#008#, rv);
    check(rv(3) = '1', "long framing sticky");

    -- seq 47,48: valid -> exp_mid(1), exp_mid(2), errors stay 2
    write_reg(16#048#, x"00000000");
    push_and_wait(stim(47), 47, exp_mid(1), "long_recover1");
    exp_s := exp_s + 6; exp_m := exp_m + 6;
    push_and_wait(stim(48), 48, exp_mid(2), "long_recover2");
    exp_s := exp_s + 6; exp_m := exp_m + 6;
    wait until rising_edge(clk);
    check_beats("mid_end");
    read_reg(16#034#, rv);
    check(rv = x"00000002", "mid err count 2");
    read_reg(16#038#, rv);
    check(rv = x"00000031", "ring write count 49");
    read_reg(16#030#, rv);
    check(rv = x"00000031", "out count 49");
    read_reg(16#020#, rv);
    check(rv = x"00000031", "src count 49");
    read_reg(16#024#, rv);
    check(rv = x"00000000", "no mailbox rejects");

    -- 5. Datapath reset clears everything and restarts warm arming
    write_reg(16#004#, x"00000010");
    write_reg(16#004#, x"00000000");
    for i in 1 to 20 loop wait until rising_edge(clk); end loop;
    read_reg(16#020#, rv);
    check(rv = x"00000000", "dp src count cleared");
    read_reg(16#030#, rv);
    check(rv = x"00000000", "dp out count cleared");
    read_reg(16#034#, rv);
    check(rv = x"00000000", "dp err count cleared");
    read_reg(16#028#, rv);
    check(rv = x"00000000", "dp busy cycles cleared");
    read_reg(16#02C#, rv);
    check(rv = x"00000000", "dp latency cleared");
    read_reg(16#038#, rv);
    check(rv = x"00000000", "dp ring write cleared");
    read_reg(16#008#, rv);
    check(rv(3) = '0' and rv(2) = '0' and rv(1) = '0', "dp status cleared");

    write_reg(16#004#, x"00000007");
    for i in 1 to 20 loop wait until rising_edge(clk); end loop;
    bram_snapshot := bram_write_cycles;
    mailbox_push(stim(49));
    wait_bram(bram_snapshot + 4, "single");
    exp_writes := bram_snapshot + 4;
    wait until rising_edge(clk);
    check(bram_write_cycles = exp_writes, "single exactly 4 ring words");
    check_slot(0, exp_sing, "single");
    exp_s := exp_s + 6; exp_m := exp_m + 6;
    wait until rising_edge(clk);
    check_beats("single");
    check(last_start_reset = '1' and last_start_warm = '1', "single arm flags");
    check(start_count = 49 + 1, "total start count 50");
    read_reg(16#020#, rv);
    check(rv = x"00000001", "single src count 1");
    read_reg(16#030#, rv);
    check(rv = x"00000001", "single out count 1");
    read_reg(16#034#, rv);
    check(rv = x"00000000", "single err count 0");
    read_reg(16#008#, rv);
    check(rv(2) = '1', "single warm_done");
    check(bram_protocol_err = 0, "ring BRAM protocol clean");
    check(ring1_en = '0', "ring1 idle throughout");

    if errs = 0 then
      report "TB_GESTURE_CORE_IIR_REPLAY PASS" severity note;
    else
      report "TB_GESTURE_CORE_IIR_REPLAY FAIL errors=" & integer'image(errs) severity failure;
    end if;
    done <= true;
    std.env.stop;
    wait;
  end process;
end architecture;
