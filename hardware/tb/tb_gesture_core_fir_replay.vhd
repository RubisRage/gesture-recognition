library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.std_logic_textio.all;
use std.textio.all;
use std.env.all;
use work.gesture_pkg.all;

-- Integrated FIR replay path: AXI-Lite control -> replay mailbox -> FIR
-- controller -> real FIR Compiler v7.2 IP -> ring writer -> ring BRAM write
-- port.  Verifies bit-exact outputs against firvec (ml/filters.py), the
-- absence of any visible preload ring entries or sequence shift, forced
-- ring stalls, cold restart after disable, counters/status via AXI, and
-- datapath reset followed by a warm restart.
entity tb_gesture_core_fir_replay is
end entity;

architecture sim of tb_gesture_core_fir_replay is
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

  signal fir_aresetn  : std_logic;
  signal fir_s_tvalid : std_logic;
  signal fir_s_tready : std_logic;
  signal fir_s_tdata  : std_logic_vector(15 downto 0);
  signal fir_m_tvalid : std_logic;
  signal fir_m_tready : std_logic;
  signal fir_m_tdata  : std_logic_vector(23 downto 0);

  type mem_t is array (0 to 4095) of std_logic_vector(31 downto 0);
  signal ring_mem : mem_t := (others => (others => '0'));
  signal bram_write_cycles : integer := 0;
  signal bram_protocol_err : integer := 0;

  type vec_t is array (0 to 5) of integer;
  type arr10_t is array (0 to 9) of vec_t;
  type arr4_t is array (0 to 3) of vec_t;
  type arr25_t is array (0 to 24) of vec_t;
  type seq_arr_t is array (0 to 24) of integer;
  type push_t is record
    w0, w1, w2 : std_logic_vector(31 downto 0);
  end record;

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
      VARIANT_ID  => x"47530014",
      FILTER_MODE => 1,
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
      fir_aresetn => fir_aresetn, fir_s_tvalid => fir_s_tvalid,
      fir_s_tready => fir_s_tready, fir_s_tdata => fir_s_tdata,
      fir_m_tvalid => fir_m_tvalid, fir_m_tready => fir_m_tready,
      fir_m_tdata => fir_m_tdata,
      iir_ap_rst_n => open, iir_ap_start => open, iir_ap_done => '0',
      iir_ap_idle => '0', iir_ap_ready => '0', iir_in_tdata => open,
      iir_in_tvalid => open, iir_in_tready => '0', iir_in_tkeep => open,
      iir_in_tstrb => open, iir_in_tlast => open, iir_out_tdata => (others => '0'),
      iir_out_tvalid => '0', iir_out_tready => open, iir_out_tkeep => (others => '0'),
      iir_out_tstrb => (others => '0'), iir_out_tlast => "0",
      iir_reset_arm => open, iir_warm_start => open, iir_framing_error => "0"
    );

  u_fir : entity work.d_fir_0_0
    port map (
      aresetn => fir_aresetn, aclk => clk,
      s_axis_data_tvalid => fir_s_tvalid, s_axis_data_tready => fir_s_tready,
      s_axis_data_tdata => fir_s_tdata,
      m_axis_data_tvalid => fir_m_tvalid, m_axis_data_tready => fir_m_tready,
      m_axis_data_tdata => fir_m_tdata
    );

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
    file f_stim : text open read_mode is "firvec/stim.txt";
    file f_warm : text open read_mode is "firvec/exp_warm.txt";
    file f_cold : text open read_mode is "firvec/exp_cold.txt";
    file f_rest : text open read_mode is "firvec/exp_restart.txt";
    file f_sing : text open read_mode is "firvec/exp_single.txt";
    variable l : line;
    variable stim : arr25_t;
    variable seqs : seq_arr_t;
    variable exp_warm, exp_cold : arr10_t;
    variable exp_rest : arr4_t;
    variable exp_sing : vec_t;
    variable errs : integer := 0;
    variable ok : boolean;
    variable rv : std_logic_vector(31 downto 0);
    variable exp_writes : integer := 0;
    variable bram_snapshot : integer;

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
      for i in 1 to 50000 loop
        wait until rising_edge(clk);
        if bram_write_cycles >= expected then ok := true; exit; end if;
      end loop;
      check(ok, tag & " bram writes timeout got " & integer'image(bram_write_cycles) &
            " exp " & integer'image(expected));
      wait until rising_edge(clk);
    end procedure;

    procedure push_and_wait(v : vec_t; seq_exp : integer; exp : vec_t;
                            tag : string) is
    begin
      mailbox_push(v);
      wait_bram(exp_writes + 4, tag);
      exp_writes := exp_writes + 4;
      wait until rising_edge(clk);
      check(bram_write_cycles = exp_writes, tag & " exactly 4 ring words");
      check_slot(seq_exp, exp, tag);
    end procedure;

  begin
    -- Load vectors
    for i in 0 to 24 loop
      readline(f_stim, l);
      read(l, seqs(i));
      for c in 0 to 5 loop read(l, stim(i)(c)); end loop;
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

    rst <= '1';
    wait for 60 ns;
    rst <= '0';
    wait for 20 ns;

    read_reg(16#000#, rv);
    check(rv = x"47530014", "VARIANT_ID fir replay cnn");
    read_reg(16#004#, rv);
    check(rv = x"00000000", "CTRL reset");

    -- Enable source + filter, warm start (CTRL bits src_en, filter_en, warm)
    write_reg(16#004#, x"00000007");
    for i in 1 to 20 loop wait until rising_edge(clk); end loop;

    -- 1. Warm first job: 54 preload frames are internal only
    -- Push sample 4 as the first sample? Use stim(0) first.
    mailbox_push(stim(0));
    wait_bram(4, "warm0");
    exp_writes := 4;
    wait until rising_edge(clk);
    check(bram_write_cycles = 4, "warm0 no extra ring writes from preload");
    check_slot(0, exp_warm(0), "warm0");
    read_reg(16#038#, rv);
    check(rv = x"00000001", "warm0 ring0 write count 1");
    read_reg(16#030#, rv);
    check(rv = x"00000001", "warm0 filter out count 1");
    read_reg(16#034#, rv);
    check(rv = x"00000000", "warm0 filter err count 0");
    read_reg(16#028#, rv);
    check(unsigned(rv) > 300, "warm0 busy cycles includes preload");
    read_reg(16#02C#, rv);
    check(unsigned(rv) > 300, "warm0 last latency includes preload");
    read_reg(16#008#, rv);
    check(rv(2) = '1', "warm0 warm_done status");
    check(rv(1) = '0', "warm0 filter idle after job");
    check(ring1_en = '0', "no ring1 activity");
    read_reg(16#03C#, rv);
    check(rv = x"00000000", "ring1 write count 0");
    read_reg(16#020#, rv);
    check(rv = x"00000001", "src count 1");

    -- 2. Warm samples 1..3 (single frame each, low latency)
    for i in 1 to 3 loop
      push_and_wait(stim(i), i, exp_warm(i), "warm" & integer'image(i));
      read_reg(16#030#, rv);
      check(to_integer(unsigned(rv)) = i + 1, "warm out count " & integer'image(i + 1));
      read_reg(16#038#, rv);
      check(to_integer(unsigned(rv)) = i + 1, "warm ring write count " & integer'image(i + 1));
    end loop;
    read_reg(16#02C#, rv);
    check(unsigned(rv) > 0 and unsigned(rv) < 400, "warm steady-state latency bounded");
    report "DBG fir core warm steady last_latency=" &
           integer'image(to_integer(unsigned(rv)));
    read_reg(16#028#, rv);
    report "DBG fir core warm busy_cycles=" &
           integer'image(to_integer(unsigned(rv)));

    -- 3. Forced ring stall on sample 4: output held in filter S_OUT
    write_reg(16#004#, x"00000027");  -- + ring_stall bit5
    bram_snapshot := bram_write_cycles;
    mailbox_push(stim(4));
    for i in 1 to 1500 loop wait until rising_edge(clk); end loop;
    check(bram_write_cycles = bram_snapshot, "stalled sample not written");
    read_reg(16#008#, rv);
    check(rv(8) = '1' and rv(1) = '1', "stall status busy");
    read_reg(16#038#, rv);
    check(rv = x"00000004", "ring write count unchanged during stall");
    read_reg(16#030#, rv);
    check(rv = x"00000005", "filter produced output during stall");
    write_reg(16#004#, x"00000007");
    wait_bram(exp_writes + 4, "stalled4");
    exp_writes := exp_writes + 4;
    wait until rising_edge(clk);
    check_slot(4, exp_warm(4), "stalled4");
    read_reg(16#038#, rv);
    check(rv = x"00000005", "ring write count after stall release");

    -- 4. Remaining warm samples 5..9
    for i in 5 to 9 loop
      push_and_wait(stim(i), i, exp_warm(i), "warm" & integer'image(i));
    end loop;
    read_reg(16#038#, rv);
    check(rv = x"0000000A", "ring0 write count 10 warm");
    read_reg(16#030#, rv);
    check(rv = x"0000000A", "filter out count 10 warm");
    read_reg(16#020#, rv);
    check(rv = x"0000000A", "src count 10 warm");
    check(exp_writes = 40, "40 ring word writes for 10 samples");
    check(bram_protocol_err = 0, "ring BRAM protocol clean warm");

    -- 5. Disable filter (and source), then cold restart
    write_reg(16#004#, x"00000000");
    for i in 1 to 20 loop wait until rising_edge(clk); end loop;
    read_reg(16#008#, rv);
    check(rv(2) = '0' and rv(1) = '0', "disabled status cleared");
    read_reg(16#038#, rv);
    check(rv = x"0000000A", "counters kept on disable");
    read_reg(16#030#, rv);
    check(rv = x"0000000A", "filter out count kept on disable");
    write_reg(16#004#, x"00000003");  -- src_en + filter_en, warm=0
    for i in 1 to 20 loop wait until rising_edge(clk); end loop;
    for i in 0 to 9 loop
      push_and_wait(stim(10 + i), 10 + i, exp_cold(i), "cold" & integer'image(i));
      read_reg(16#030#, rv);
      check(to_integer(unsigned(rv)) = 11 + i, "cold out count");
    end loop;
    read_reg(16#038#, rv);
    check(rv = x"00000014", "ring0 write count 20");
    read_reg(16#008#, rv);
    check(rv(2) = '1', "cold warm_done status set");
    -- Sequence numbers must continue 10..19 with no shift from preload frames
    read_reg(16#020#, rv);
    check(rv = x"00000014", "src count 20");
    check(bram_protocol_err = 0, "ring BRAM protocol clean cold");

    -- 6. Datapath reset clears rings/filter/replay and restarts warm sequence
    write_reg(16#004#, x"00000010");  -- pulse datapath_reset, src/filter off
    write_reg(16#004#, x"00000000");
    for i in 1 to 20 loop wait until rising_edge(clk); end loop;
    read_reg(16#020#, rv);
    check(rv = x"00000000", "src count cleared");
    read_reg(16#030#, rv);
    check(rv = x"00000000", "filter out count cleared");
    read_reg(16#028#, rv);
    check(rv = x"00000000", "filter busy cycles cleared");
    read_reg(16#02C#, rv);
    check(rv = x"00000000", "filter latency cleared");
    read_reg(16#034#, rv);
    check(rv = x"00000000", "filter err count cleared");
    read_reg(16#038#, rv);
    check(rv = x"00000000", "ring0 write count cleared");
    read_reg(16#008#, rv);
    check(rv(2) = '0' and rv(1) = '0', "status cleared by dp reset");

    write_reg(16#004#, x"00000007");
    for i in 1 to 20 loop wait until rising_edge(clk); end loop;
    bram_snapshot := bram_write_cycles;
    mailbox_push(stim(20));
    wait_bram(bram_snapshot + 4, "restart0");
    exp_writes := bram_snapshot + 4;
    wait until rising_edge(clk);
    check(bram_write_cycles = exp_writes, "restart0 exactly 4 ring words");
    check_slot(0, exp_rest(0), "restart0");
    read_reg(16#020#, rv);
    check(rv = x"00000001", "restart src seq 0");
    read_reg(16#038#, rv);
    check(rv = x"00000001", "restart ring0 count 1");
    read_reg(16#030#, rv);
    check(rv = x"00000001", "restart filter out count 1");
    check(bram_protocol_err = 0, "ring BRAM protocol clean final");
    check(ring1_en = '0', "ring1 idle throughout");

    if errs = 0 then
      report "TB_GESTURE_CORE_FIR_REPLAY PASS" severity note;
    else
      report "TB_GESTURE_CORE_FIR_REPLAY FAIL errors=" & integer'image(errs) severity failure;
    end if;
    done <= true;
    std.env.stop;
    wait;
  end process;
end architecture;
