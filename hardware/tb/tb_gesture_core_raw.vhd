library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;
use work.gesture_pkg.all;

-- Integrated replay/raw core test through the real AXI-Lite register block,
-- replay mailbox, ring writer and ring BRAM write port.  Covers register
-- map, mailbox backpressure/reject accounting, ring layout, wrap, stall,
-- status clear and datapath reset.
entity tb_gesture_core_raw is
end entity;

architecture sim of tb_gesture_core_raw is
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

  signal ring1_en, ring1_we0 : std_logic;
  signal ring1_we   : std_logic_vector(3 downto 0);
  signal ring1_addr : std_logic_vector(31 downto 0);
  signal ring1_din  : std_logic_vector(31 downto 0);

  type mem_t is array (0 to 4095) of std_logic_vector(31 downto 0);
  signal ring_mem : mem_t := (others => (others => '0'));
  signal bram_write_cycles : integer := 0;

  function slot_addr(seq : integer; word_idx : integer) return integer is
  begin
    return ((seq mod 1024) * 4 + word_idx) * 4;
  end function;
begin
  clk <= not clk after CLK_HALF when not done else '0';

  dut : entity work.gesture_pl_core
    generic map (
      VARIANT_ID  => x"47530010",
      FILTER_MODE => 0,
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
      iir_ap_rst_n => open, iir_ap_start => open, iir_ap_done => '0',
      iir_ap_idle => '0', iir_ap_ready => '0', iir_in_tdata => open,
      iir_in_tvalid => open, iir_in_tready => '0', iir_in_tkeep => open,
      iir_in_tstrb => open, iir_in_tlast => open, iir_out_tdata => (others => '0'),
      iir_out_tvalid => '0', iir_out_tready => open, iir_out_tkeep => (others => '0'),
      iir_out_tstrb => (others => '0'), iir_out_tlast => "0",
      iir_reset_arm => open, iir_warm_start => open, iir_framing_error => "0"
    );

  -- Ring BRAM write-port model (16 KB, 4096 x 32)
  bram : process(clk)
  begin
    if rising_edge(clk) then
      if ring0_en = '1' then
        bram_write_cycles <= bram_write_cycles + 1;
        if ring0_we = "1111" then
          ring_mem(to_integer(unsigned(ring0_addr(13 downto 2)))) <= ring0_din;
        end if;
      end if;
    end if;
  end process;

  stim : process
    variable errs : integer := 0;
    variable ok : boolean;
    variable rv : std_logic_vector(31 downto 0);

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
      check(bresp = "00", "bresp ok");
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
      check(rresp = "00", "rresp ok");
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

    type vec_t is array (0 to 5) of integer;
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

    procedure mailbox_push(p : push_t) is
    begin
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
      for i in 1 to 5000 loop
        wait until rising_edge(clk);
        if bram_write_cycles >= expected then ok := true; exit; end if;
      end loop;
      check(ok, tag & " bram writes timeout");
      wait until rising_edge(clk);
    end procedure;

    variable p, q : push_t;
    variable v, v2 : vec_t;
    variable exp_writes : integer := 0;
    variable bram_before : integer;
    variable fails_before : integer;
  begin
    v := (100, -200, 300, -400, 500, -600);
    v2 := (32767, -32768, 12345, -12345, 0, -1);
    p := pack(v);
    q := pack(v2);

    rst <= '1';
    wait for 60 ns;
    check(awready = '0' and arready = '0', "AXI idle in reset");
    rst <= '0';
    wait for 20 ns;

    -- 1. Identity / reset register values
    read_reg(16#000#, rv);
    check(rv = x"47530010", "VARIANT_ID raw replay cnn");
    read_reg(16#004#, rv);
    check(rv = x"00000000", "CTRL reset");
    read_reg(16#008#, rv);
    check(rv(15 downto 0) = x"0000", "STATUS reset");
    write_reg(16#04C#, x"DEADBEEF");
    read_reg(16#04C#, rv);
    check(rv = x"DEADBEEF", "SCRATCH rw");

    -- 2. Enable source: mailbox ready and status reflect it
    write_reg(16#004#, x"00000001");
    read_reg(16#004#, rv);
    check(rv = x"00000001", "CTRL readback src_en");
    read_reg(16#008#, rv);
    check(rv(0) = '1' and rv(9) = '1', "status mbox ready after src_en");

    -- 3. First sample written raw to ring slot 0
    mailbox_push(p);
    exp_writes := exp_writes + 4;
    wait_bram(exp_writes, "first sample");
    check_slot(0, v, "first");
    read_reg(16#020#, rv);
    check(rv = x"00000001", "SRC_COUNT 1");
    read_reg(16#038#, rv);
    check(rv = x"00000001", "RING0_WRITE_COUNT 1");
    read_reg(16#040#, rv);
    check(rv = x"00000000", "RING0_WRAP_COUNT 0");
    check(ring0_addr(1 downto 0) = "00", "last addr word aligned");

    -- 4. Forced stall: pending sample blocks mailbox_ready; second push rejected
    write_reg(16#004#, x"00000021");  -- src_en + ring_stall
    read_reg(16#008#, rv);
    check(rv(8) = '1', "status ring_stall");
    bram_before := bram_write_cycles;
    mailbox_push(p);
    -- Give the source time; pending must hold because ring is stalled
    for i in 1 to 20 loop wait until rising_edge(clk); end loop;
    check(bram_write_cycles = bram_before, "no ring write while stalled");
    read_reg(16#008#, rv);
    check(rv(0) = '0' and rv(9) = '0', "mailbox not ready while pending");
    -- Reject second sample while pending
    mailbox_push(q);
    for i in 1 to 5 loop wait until rising_edge(clk); end loop;
    read_reg(16#024#, rv);
    check(rv = x"00000001", "SRC_DROP_COUNT reject 1");
    read_reg(16#008#, rv);
    check(rv(10) = '1', "status mailbox overflow sticky");
    read_reg(16#008#, rv);
    check(rv(10) = '1', "mailbox overflow stays sticky");

    -- Release stall: pending first sample (seq 1) is written
    write_reg(16#004#, x"00000001");
    exp_writes := exp_writes + 4;
    wait_bram(exp_writes, "stalled sample");
    check_slot(1, v, "stalled");
    read_reg(16#038#, rv);
    check(rv = x"00000002", "RING0_WRITE_COUNT 2");
    read_reg(16#020#, rv);
    check(rv = x"00000002", "SRC_COUNT 2 after accepted writes");

    -- 5. STATUS_CLEAR clears sticky flags only
    write_reg(16#00C#, x"00000001");
    read_reg(16#008#, rv);
    check(rv(10) = '0', "status clear sticky");
    read_reg(16#024#, rv);
    check(rv = x"00000001", "reject count kept after status clear");

    -- 6. Ring wrap over 1024 slots: feed samples seq 2..1024
    -- Use simple incrementing vectors; storage check at wrap boundary.
    for seq_i in 2 to 1024 loop
      for c in 0 to 5 loop
        v(c) := ((seq_i * 13 + c * 7) mod 65536) - 32768;
      end loop;
      p := pack(v);
      mailbox_push(p);
      exp_writes := exp_writes + 4;
      -- Wait for this slot to be written before pushing the next one so no
      -- mailbox rejection occurs.
      ok := false;
      for i in 1 to 2000 loop
        wait until rising_edge(clk);
        if bram_write_cycles >= exp_writes then ok := true; exit; end if;
      end loop;
      check(ok, "bulk write timeout seq " & integer'image(seq_i));
    end loop;
    wait until rising_edge(clk);
    read_reg(16#038#, rv);
    check(to_integer(unsigned(rv)) = 1025, "RING0_WRITE_COUNT 1025");
    read_reg(16#040#, rv);
    check(to_integer(unsigned(rv)) = 1, "RING0_WRAP_COUNT 1");
    read_reg(16#020#, rv);
    check(to_integer(unsigned(rv)) = 1025, "SRC_COUNT 1025");
    read_reg(16#024#, rv);
    check(to_integer(unsigned(rv)) = 1, "reject count unchanged in bulk");
    -- Slot 0 now holds seq 1024; slot 1 still holds seq 1; slot 1023 holds 1023
    v := (0, 0, 0, 0, 0, 0);
    for c in 0 to 5 loop
      v(c) := ((1024 * 13 + c * 7) mod 65536) - 32768;
    end loop;
    check_slot(1024, v, "wrapped slot 0");
    v2 := (100, -200, 300, -400, 500, -600);
    -- slot 1 was not overwritten yet (seq 1)
    check_slot(1, v2, "slot 1 preserved");

    -- 7. Ring1 unused in raw replay; writes count reads zero
    read_reg(16#03C#, rv);
    check(rv = x"00000000", "RING1_WRITE_COUNT 0 raw");
    check(ring1_en = '0', "ring1 port idle raw");

    -- 8. Datapath reset clears counters, source, ring writer and sticky flags
    -- Mailbox overflow sticky is currently clear; make it sticky again first.
    write_reg(16#004#, x"00000001");
    -- Re-stall and reject to set sticky and reject count
    write_reg(16#004#, x"00000021");
    mailbox_push(p);
    mailbox_push(q);
    for i in 1 to 5 loop wait until rising_edge(clk); end loop;
    read_reg(16#008#, rv);
    check(rv(10) = '1', "mailbox sticky before dp reset");
    -- Datapath reset pulse with src_en=0; pulse bit reads 0
    write_reg(16#004#, x"00000010");
    write_reg(16#004#, x"00000000");
    wait for 20 ns;
    read_reg(16#004#, rv);
    check(rv = x"00000000", "CTRL pulses read 0");
    read_reg(16#020#, rv);
    check(rv = x"00000000", "SRC_COUNT cleared");
    read_reg(16#024#, rv);
    check(rv = x"00000000", "reject count cleared");
    read_reg(16#038#, rv);
    check(rv = x"00000000", "RING0_WRITE_COUNT cleared");
    read_reg(16#040#, rv);
    check(rv = x"00000000", "RING0_WRAP_COUNT cleared");
    read_reg(16#008#, rv);
    check(rv(10) = '0' and rv(8) = '0', "status sticky cleared by dp reset");
    -- Restart after datapath reset: new sample gets seq 0 and slot 0
    for c in 0 to 5 loop
      v(c) := ((1024 * 13 + c * 7) mod 65536) - 32768;
    end loop;
    p := pack(v);
    write_reg(16#004#, x"00000001");
    mailbox_push(p);
    exp_writes := exp_writes + 4;
    wait_bram(exp_writes, "post reset");
    read_reg(16#020#, rv);
    check(rv = x"00000001", "SRC_COUNT restart 1");
    read_reg(16#038#, rv);
    check(rv = x"00000001", "RING0_WRITE_COUNT restart 1");
    check_slot(0, v, "post reset seq0");

    if errs = 0 then
      report "TB_GESTURE_CORE_RAW PASS" severity note;
    else
      report "TB_GESTURE_CORE_RAW FAIL errors=" & integer'image(errs) severity failure;
    end if;
    done <= true;
    std.env.stop;
    wait;
  end process;
end architecture;
