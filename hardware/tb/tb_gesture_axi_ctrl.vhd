library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;

entity tb_gesture_axi_ctrl is
end entity;

architecture sim of tb_gesture_axi_ctrl is
  signal clk : std_logic := '0';
  signal rst : std_logic := '1';

  signal awaddr  : std_logic_vector(7 downto 0) := (others => '0');
  signal awprot  : std_logic_vector(2 downto 0) := (others => '0');
  signal awvalid : std_logic := '0';
  signal awready : std_logic;
  signal wdata   : std_logic_vector(31 downto 0) := (others => '0');
  signal wstrb   : std_logic_vector(3 downto 0) := (others => '0');
  signal wvalid  : std_logic := '0';
  signal wready  : std_logic;
  signal bresp   : std_logic_vector(1 downto 0);
  signal bvalid  : std_logic;
  signal bready  : std_logic := '0';
  signal araddr  : std_logic_vector(7 downto 0) := (others => '0');
  signal arprot  : std_logic_vector(2 downto 0) := (others => '0');
  signal arvalid : std_logic := '0';
  signal arready : std_logic;
  signal rdata   : std_logic_vector(31 downto 0);
  signal rresp   : std_logic_vector(1 downto 0);
  signal rvalid  : std_logic;
  signal rready  : std_logic := '0';

  constant VARIANT : std_logic_vector(31 downto 0) := x"475301A5";
  signal status_in : std_logic_vector(15 downto 0) := x"A53C";
  signal cnt_src, cnt_drop, cnt_busy, cnt_lat, cnt_out, cnt_err : std_logic_vector(31 downto 0) := (others => '0');
  signal cnt_r0w, cnt_r1w, cnt_r0wrap, cnt_r1wrap : std_logic_vector(31 downto 0) := (others => '0');

  signal ctrl_src_en, ctrl_filter_en, ctrl_filter_warm, ctrl_ring_stall : std_logic;
  signal ctrl_filter_reset, ctrl_datapath_reset, mbox_push, status_clear : std_logic;
  signal mbox_w0, mbox_w1, mbox_w2 : std_logic_vector(31 downto 0);
  signal debug_cfg : std_logic_vector(1 downto 0);
  signal scratch_out : std_logic_vector(31 downto 0);

  signal n_filter_reset, n_datapath_reset, n_mbox_push, n_status_clear : integer := 0;
  signal errors : integer := 0;
  signal done : boolean := false;

begin
  clk <= not clk after 5 ns when not done else '0';

  dut : entity work.gesture_axi_ctrl
    port map (
      clk => clk, rst => rst,
      s_axi_awaddr => awaddr, s_axi_awprot => awprot, s_axi_awvalid => awvalid, s_axi_awready => awready,
      s_axi_wdata => wdata, s_axi_wstrb => wstrb, s_axi_wvalid => wvalid, s_axi_wready => wready,
      s_axi_bresp => bresp, s_axi_bvalid => bvalid, s_axi_bready => bready,
      s_axi_araddr => araddr, s_axi_arprot => arprot, s_axi_arvalid => arvalid, s_axi_arready => arready,
      s_axi_rdata => rdata, s_axi_rresp => rresp, s_axi_rvalid => rvalid, s_axi_rready => rready,
      variant_id => VARIANT, status => status_in,
      src_count => cnt_src, src_drop_count => cnt_drop,
      filter_busy_cycles => cnt_busy, filter_last_latency => cnt_lat,
      filter_out_count => cnt_out, filter_err_count => cnt_err,
      ring0_write_count => cnt_r0w, ring1_write_count => cnt_r1w,
      ring0_wrap_count => cnt_r0wrap, ring1_wrap_count => cnt_r1wrap,
      ctrl_src_en => ctrl_src_en, ctrl_filter_en => ctrl_filter_en,
      ctrl_filter_warm => ctrl_filter_warm, ctrl_ring_stall => ctrl_ring_stall,
      ctrl_filter_reset => ctrl_filter_reset, ctrl_datapath_reset => ctrl_datapath_reset,
      mbox_push => mbox_push, mbox_w0 => mbox_w0, mbox_w1 => mbox_w1, mbox_w2 => mbox_w2,
      debug_cfg => debug_cfg, status_clear => status_clear, scratch_out => scratch_out
    );

  mon : process(clk)
  begin
    if rising_edge(clk) then
      if ctrl_filter_reset = '1' then n_filter_reset <= n_filter_reset + 1; end if;
      if ctrl_datapath_reset = '1' then n_datapath_reset <= n_datapath_reset + 1; end if;
      if mbox_push = '1' then n_mbox_push <= n_mbox_push + 1; end if;
      if status_clear = '1' then n_status_clear <= n_status_clear + 1; end if;
    end if;
  end process;

  stim : process
    variable rd : std_logic_vector(31 downto 0);
    variable errs : integer := 0;

    procedure check(cond : boolean; msg : string) is
    begin
      if not cond then
        report "FAIL: " & msg severity error;
        errs := errs + 1;
      end if;
    end procedure;

    procedure wr(addr : std_logic_vector(7 downto 0); data : std_logic_vector(31 downto 0);
                 strb : std_logic_vector(3 downto 0)) is
    begin
      awaddr <= addr; wdata <= data; wstrb <= strb;
      awvalid <= '1'; wvalid <= '1';
      loop
        wait until rising_edge(clk);
        exit when awready = '1' and wready = '1';
      end loop;
      awvalid <= '0'; wvalid <= '0';
      loop
        wait until rising_edge(clk);
        exit when bvalid = '1';
      end loop;
      check(bresp = "00", "bresp nonzero");
      bready <= '1';
      wait until rising_edge(clk);
      bready <= '0';
    end procedure;

    procedure rdr(addr : std_logic_vector(7 downto 0); data : out std_logic_vector(31 downto 0)) is
    begin
      araddr <= addr; arvalid <= '1';
      loop
        wait until rising_edge(clk);
        exit when arready = '1';
      end loop;
      arvalid <= '0';
      loop
        wait until rising_edge(clk);
        exit when rvalid = '1';
      end loop;
      data := rdata;
      check(rresp = "00", "rresp nonzero");
      rready <= '1';
      wait until rising_edge(clk);
      rready <= '0';
    end procedure;
  begin
    rst <= '1';
    wait for 25 ns;
    check(awready = '0' and wready = '0' and arready = '0', "ready not low in reset");
    rst <= '0';
    wait until rising_edge(clk);

    rdr(x"00", rd);
    check(rd = VARIANT, "VARIANT_ID read");

    rdr(x"08", rd);
    check(rd = x"0000A53C", "STATUS read");

    wr(x"4C", x"11223344", "1111");
    rdr(x"4C", rd);
    check(rd = x"11223344", "SCRATCH full write");
    check(scratch_out = x"11223344", "SCRATCH output");
    wr(x"4C", x"AABBCCDD", "0101");
    rdr(x"4C", rd);
    check(rd = x"11BB33DD", "SCRATCH partial wstrb");

    wr(x"04", x"0000002F", "0001");  -- src_en,filter_en,warm,filter_reset,ring_stall
    wait until rising_edge(clk);
    check(ctrl_src_en = '1' and ctrl_filter_en = '1' and ctrl_filter_warm = '1'
          and ctrl_ring_stall = '1', "CTRL bits");
    check(n_filter_reset = 1 and n_datapath_reset = 0, "filter_reset pulse count");
    rdr(x"04", rd);
    check(rd = x"00000027", "CTRL readback pulse bit reads 0");

    wr(x"04", x"00000010", "0001");  -- datapath_reset only, disables enables
    wait until rising_edge(clk);
    check(n_datapath_reset = 1, "datapath_reset pulse");
    check(ctrl_src_en = '0' and ctrl_filter_en = '0', "CTRL clear");
    rdr(x"04", rd);
    check(rd = x"00000000", "CTRL readback after reset");

    wr(x"10", x"11112222", "1111");
    wr(x"14", x"33334444", "1111");
    wr(x"18", x"55556666", "1111");
    check(mbox_w0 = x"11112222" and mbox_w1 = x"33334444" and mbox_w2 = x"55556666",
          "MBOX words");
    rdr(x"10", rd); check(rd = x"11112222", "MBOX_W0 read");
    rdr(x"14", rd); check(rd = x"33334444", "MBOX_W1 read");
    rdr(x"18", rd); check(rd = x"55556666", "MBOX_W2 read");
    wr(x"1C", x"00000001", "0001");
    wait until rising_edge(clk);
    check(n_mbox_push = 1, "MBOX_PUSH pulse");

    wr(x"0C", x"00000000", "0001");
    wait until rising_edge(clk);
    check(n_status_clear = 1, "STATUS_CLEAR pulse");

    wr(x"48", x"00000002", "0001");
    rdr(x"48", rd); check(rd = x"00000002", "DEBUG_CFG read");
    check(debug_cfg = "10", "DEBUG_CFG output");

    -- Counters pass-through
    cnt_src <= x"01020304"; cnt_drop <= x"02030405"; cnt_busy <= x"03040506";
    cnt_lat <= x"04050607"; cnt_out <= x"05060708"; cnt_err <= x"06070809";
    cnt_r0w <= x"0708090A"; cnt_r1w <= x"08090A0B"; cnt_r0wrap <= x"090A0B0C";
    cnt_r1wrap <= x"0A0B0C0D";
    wait until rising_edge(clk);
    rdr(x"20", rd); check(rd = x"01020304", "SRC_COUNT");
    rdr(x"24", rd); check(rd = x"02030405", "SRC_DROP_COUNT");
    rdr(x"28", rd); check(rd = x"03040506", "FILTER_BUSY_CYCLES");
    rdr(x"2C", rd); check(rd = x"04050607", "FILTER_LAST_LATENCY");
    rdr(x"30", rd); check(rd = x"05060708", "FILTER_OUT_COUNT");
    rdr(x"34", rd); check(rd = x"06070809", "FILTER_ERR_COUNT");
    rdr(x"38", rd); check(rd = x"0708090A", "RING0_WRITE_COUNT");
    rdr(x"3C", rd); check(rd = x"08090A0B", "RING1_WRITE_COUNT");
    rdr(x"40", rd); check(rd = x"090A0B0C", "RING0_WRAP_COUNT");
    rdr(x"44", rd); check(rd = x"0A0B0C0D", "RING1_WRAP_COUNT");

    -- Separate AW then W ordering
    awaddr <= x"4C"; awvalid <= '1';
    loop wait until rising_edge(clk); exit when awready = '1'; end loop;
    awvalid <= '0';
    wait for 15 ns;
    check(bvalid = '0', "no bvalid before W");
    wdata <= x"DEADBEEF"; wstrb <= "1111"; wvalid <= '1';
    loop wait until rising_edge(clk); exit when wready = '1'; end loop;
    wvalid <= '0';
    loop wait until rising_edge(clk); exit when bvalid = '1'; end loop;
    bready <= '1'; wait until rising_edge(clk); bready <= '0';
    rdr(x"4C", rd); check(rd = x"DEADBEEF", "AW-then-W write");

    if errs = 0 then
      report "TB_GESTURE_AXI_CTRL PASS" severity note;
    else
      report "TB_GESTURE_AXI_CTRL FAIL errors=" & integer'image(errs) severity failure;
    end if;
    done <= true;
    std.env.stop;
    wait;
  end process;
end architecture;
