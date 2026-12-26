library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.std_logic_textio.all;
use std.textio.all;
use std.env.all;
use work.gesture_pkg.all;

-- Integrated live FIR fork path: pin-level SPI IMU slave -> live source ->
-- broadcast to raw ring1 and FIR controller -> real FIR Compiler -> ring0.
-- Verifies that raw and filtered rings carry the same sequence numbers, the
-- raw ring matches the acquired pattern samples, the filtered ring matches
-- ml/filters.py::fir_fixed (warm), and the 54 preload frames create no ring
-- entries or sequence shift.  The live scheduler generics are shortened for
-- simulation; hardware defaults are unchanged.
entity tb_gesture_core_fir_live is
end entity;

architecture sim of tb_gesture_core_fir_live is
  constant CLK100_HALF : time := 5 ns;
  constant CLK5_HALF   : time := 100 ns;

  signal clk100 : std_logic := '0';
  signal clk5   : std_logic := '0';
  signal done   : boolean := false;
  signal rst    : std_logic := '1';
  signal rst5_n : std_logic := '0';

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

  signal miso, mosi, sclk, cs : std_logic;
  signal cfg_done_led, timeout_led, busy_led : std_logic;

  signal fir_aresetn  : std_logic;
  signal fir_s_tvalid : std_logic;
  signal fir_s_tready : std_logic;
  signal fir_s_tdata  : std_logic_vector(15 downto 0);
  signal fir_m_tvalid : std_logic;
  signal fir_m_tready : std_logic;
  signal fir_m_tdata  : std_logic_vector(23 downto 0);

  type mem_t is array (0 to 4095) of std_logic_vector(31 downto 0);
  signal ring0_mem, ring1_mem : mem_t := (others => (others => '0'));
  signal ring0_writes, ring1_writes : integer := 0;
  signal ring0_proto_err, ring1_proto_err : integer := 0;

  type vec_t is array (0 to 5) of integer;
  type row_t is array (0 to 11) of integer;
  type rows_t is array (0 to 7) of row_t;

  function pat(p : natural; i : natural) return std_logic_vector is
  begin
    return std_logic_vector(to_unsigned((p * 37 + i * 11 + 5) mod 256, 8));
  end function;
begin
  clk100 <= not clk100 after CLK100_HALF when not done else '0';
  clk5   <= not clk5 after CLK5_HALF when not done else '0';

  dut : entity work.gesture_pl_core
    generic map (
      VARIANT_ID  => x"47530004",
      FILTER_MODE => 1,
      SOURCE_MODE => 0,
      LIVE_POLL_INC => 1,
      LIVE_POLL_MOD => 300,
      LIVE_IMU_TIMEOUT_CYCLES => 500,
      LIVE_FIFO_DEPTH => 16
    )
    port map (
      clk => clk100, rst => rst,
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
      clk5 => clk5, rst5_n => rst5_n, miso => miso,
      mosi => mosi, sclk => sclk, cs => cs,
      cfg_done_led => cfg_done_led, timeout_led => timeout_led, busy_led => busy_led,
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
      aresetn => fir_aresetn, aclk => clk100,
      s_axis_data_tvalid => fir_s_tvalid, s_axis_data_tready => fir_s_tready,
      s_axis_data_tdata => fir_s_tdata,
      m_axis_data_tvalid => fir_m_tvalid, m_axis_data_tready => fir_m_tready,
      m_axis_data_tdata => fir_m_tdata
    );

  -- Pin-level SPI mode-0 slave (IMU mock), identical protocol to the live
  -- source testbench.  Poll p supplies the 12-byte pattern pat(p, 0..11).
  spi_slave : process(clk5, rst5_n)
    type reg_t is array (0 to 127) of std_logic_vector(7 downto 0);
    variable regfile : reg_t := (others => x"00");
    variable sclk_p : std_logic := '1';
    variable bit_cnt : integer := 0;
    variable byte_idx : integer := 0;
    variable shift_in : std_logic_vector(7 downto 0) := (others => '0');
    variable tx_shift : std_logic_vector(7 downto 0) := (others => '0');
    variable is_read : std_logic := '0';
    variable addr : integer := 0;
    variable data_pos : integer := 0;
    variable poll_idx : integer := 0;
    variable cur_poll : integer := 0;
    variable bval : std_logic_vector(7 downto 0);
  begin
    if rst5_n = '0' then
      miso <= '0';
      sclk_p := '1';
      bit_cnt := 0; byte_idx := 0;
      shift_in := (others => '0'); tx_shift := (others => '0');
      is_read := '0'; addr := 0; data_pos := 0;
      poll_idx := 0; cur_poll := 0;
      for i in 0 to 127 loop
        regfile(i) := x"00";
      end loop;
      regfile(16#0F#) := x"6C";
    elsif rising_edge(clk5) then
      if cs = '1' then
        miso <= '0';
        bit_cnt := 0; byte_idx := 0;
        shift_in := (others => '0'); tx_shift := (others => '0');
      else
        if sclk = '1' and sclk_p = '0' then
          bval := shift_in(6 downto 0) & mosi;
          shift_in := bval;
          if bit_cnt = 7 then
            bit_cnt := 0;
            shift_in := (others => '0');
            if byte_idx = 0 then
              is_read := bval(7);
              addr := to_integer(unsigned(bval(6 downto 0)));
              byte_idx := 1;
              data_pos := 0;
              if is_read = '1' then
                if addr = 16#0F# then
                  tx_shift := x"6C";
                elsif addr = 16#22# then
                  cur_poll := poll_idx;
                  poll_idx := poll_idx + 1;
                  tx_shift := pat(cur_poll, 0);
                else
                  tx_shift := regfile(addr);
                end if;
              else
                tx_shift := x"00";
              end if;
            else
              if is_read = '0' then
                regfile(addr) := bval;
                byte_idx := byte_idx + 1;
              else
                data_pos := data_pos + 1;
                addr := (addr + 1) mod 128;
                byte_idx := byte_idx + 1;
                if addr >= 16#22# and addr <= 16#2D# then
                  tx_shift := pat(cur_poll, data_pos);
                else
                  tx_shift := regfile(addr);
                end if;
              end if;
            end if;
          else
            bit_cnt := bit_cnt + 1;
          end if;
        elsif sclk = '0' and sclk_p = '1' then
          miso <= tx_shift(7);
          tx_shift := tx_shift(6 downto 0) & '0';
        end if;
      end if;
      sclk_p := sclk;
    end if;
  end process;

  ring0_bram : process(clk100)
  begin
    if rising_edge(clk100) then
      if ring0_en = '1' then
        ring0_writes <= ring0_writes + 1;
        if ring0_we /= "1111" or ring0_addr(1 downto 0) /= "00" then
          ring0_proto_err <= ring0_proto_err + 1;
        end if;
        ring0_mem(to_integer(unsigned(ring0_addr(13 downto 2)))) <= ring0_din;
      end if;
      if ring1_en = '1' then
        ring1_writes <= ring1_writes + 1;
        if ring1_we /= "1111" or ring1_addr(1 downto 0) /= "00" then
          ring1_proto_err <= ring1_proto_err + 1;
        end if;
        ring1_mem(to_integer(unsigned(ring1_addr(13 downto 2)))) <= ring1_din;
      end if;
    end if;
  end process;

  stim : process
    file f_vec : text open read_mode is "firlive/vec.txt";
    variable l : line;
    variable rows : rows_t;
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
        wait until rising_edge(clk100);
        if awvalid = '1' and awready = '1' then aw_d := true; awvalid <= '0'; end if;
        if wvalid = '1' and wready = '1' then w_d := true; wvalid <= '0'; end if;
      end loop;
      ok := false;
      for i in 1 to 20 loop
        wait until rising_edge(clk100);
        if bvalid = '1' then ok := true; exit; end if;
      end loop;
      check(ok, "bvalid timeout");
      bready <= '0';
      wait until rising_edge(clk100);
    end procedure;

    procedure axi_read(addr : std_logic_vector(11 downto 0);
                       variable data : out std_logic_vector(31 downto 0)) is
    begin
      araddr <= addr; arvalid <= '1'; rready <= '1';
      ok := false;
      for i in 1 to 20 loop
        wait until rising_edge(clk100);
        if arready = '1' then ok := true; exit; end if;
      end loop;
      check(ok, "arready timeout");
      arvalid <= '0';
      ok := false;
      for i in 1 to 20 loop
        wait until rising_edge(clk100);
        if rvalid = '1' then ok := true; exit; end if;
      end loop;
      check(ok, "rvalid timeout");
      data := rdata;
      rready <= '0';
      wait until rising_edge(clk100);
    end procedure;

    procedure write_reg(off : integer; data : std_logic_vector(31 downto 0)) is
    begin
      axi_write(std_logic_vector(to_unsigned(off, 12)), data);
    end procedure;

    procedure read_reg(off : integer; variable data : out std_logic_vector(31 downto 0)) is
    begin
      axi_read(std_logic_vector(to_unsigned(off, 12)), data);
    end procedure;

    procedure read_vec_row(idx : integer; variable v : out vec_t) is
    begin
      for c in 0 to 5 loop v(c) := rows(idx)(c); end loop;
    end procedure;

    procedure check_ring(sig_ring : in mem_t; seq_exp : integer; v : vec_t;
                         tag : string) is
      variable base : integer;
      variable w : std_logic_vector(31 downto 0);
    begin
      base := (seq_exp mod 1024) * 4;
      w := sig_ring(base);
      check(w = std_logic_vector(to_unsigned(seq_exp, 32)),
            tag & " slot seq got " & integer'image(to_integer(unsigned(w))) &
            " exp " & integer'image(seq_exp));
      w := sig_ring(base + 1);
      check(to_integer(signed(w(15 downto 0))) = v(0) and
            to_integer(signed(w(31 downto 16))) = v(1), tag & " ch0/ch1");
      w := sig_ring(base + 2);
      check(to_integer(signed(w(15 downto 0))) = v(2) and
            to_integer(signed(w(31 downto 16))) = v(3), tag & " ch2/ch3");
      w := sig_ring(base + 3);
      check(to_integer(signed(w(15 downto 0))) = v(4) and
            to_integer(signed(w(31 downto 16))) = v(5), tag & " ch4/ch5");
    end procedure;

    variable raw_v, flt_v : vec_t;
    variable cnt_src, cnt_r1, cnt_r0, cnt_out : integer;
  begin
    for i in 0 to 7 loop
      readline(f_vec, l);
      for c in 0 to 11 loop read(l, rows(i)(c)); end loop;
    end loop;

    rst <= '1'; rst5_n <= '0';
    wait for 800 ns;
    rst <= '0';
    wait for 600 ns;
    rst5_n <= '1';
    wait for 1 us;

    read_reg(16#000#, rv);
    check(rv = x"47530004", "VARIANT_ID fir live cnn");

    -- Enable source + filter, warm start
    write_reg(16#004#, x"00000007");
    -- Wait for IMU configuration done (status bit6)
    ok := false;
    for i in 1 to 20000 loop
      read_reg(16#008#, rv);
      if rv(6) = '1' then ok := true; exit; end if;
    end loop;
    check(ok, "cfg_done status asserted");
    check(cfg_done_led = '1' and timeout_led = '0', "LED status");
    read_reg(16#008#, rv);
    check(rv(0) = '1', "live ready status");

    -- Wait until 6 source samples accepted, then stop the source while
    -- keeping the filter enabled so the last accepted sample can drain.
    ok := false;
    for i in 1 to 200000 loop
      read_reg(16#020#, rv);
      if to_integer(unsigned(rv)) >= 6 then ok := true; exit; end if;
    end loop;
    check(ok, "6 source samples accepted");
    write_reg(16#004#, x"00000006");  -- src_en=0, filter_en=1, warm=1
    wait until rising_edge(clk100);

    -- Wait for filter drain and ring writes
    ok := false;
    for i in 1 to 20000 loop
      read_reg(16#038#, rv);
      if to_integer(unsigned(rv)) >= 6 then ok := true; exit; end if;
    end loop;
    check(ok, "6 filtered ring0 writes");
    for i in 1 to 50 loop wait until rising_edge(clk100); end loop;

    read_reg(16#020#, rv); cnt_src := to_integer(unsigned(rv));
    read_reg(16#03C#, rv); cnt_r1 := to_integer(unsigned(rv));
    read_reg(16#038#, rv); cnt_r0 := to_integer(unsigned(rv));
    read_reg(16#030#, rv); cnt_out := to_integer(unsigned(rv));
    report "DBG live fork counts src=" & integer'image(cnt_src) &
           " ring1=" & integer'image(cnt_r1) &
           " ring0=" & integer'image(cnt_r0) &
           " out=" & integer'image(cnt_out) &
           " ring1_writes=" & integer'image(ring1_writes) &
           " ring0_writes=" & integer'image(ring0_writes);
    check(cnt_src = 6, "src count 6");
    check(cnt_r1 = 6, "ring1 count 6");
    check(cnt_r0 = 6, "ring0 count 6");
    check(cnt_out = 6, "filter out count 6");
    check(ring1_writes = 24, "ring1 exactly 24 word writes");
    check(ring0_writes = 24, "ring0 exactly 24 word writes (no preload entries)");
    check(ring0_proto_err = 0 and ring1_proto_err = 0, "ring protocol clean");

    -- Compare both rings slot by slot
    for i in 0 to 5 loop
      read_vec_row(i, raw_v);
      for c in 0 to 5 loop flt_v(c) := rows(i)(6 + c); end loop;
      check_ring(ring1_mem, i, raw_v, "raw" & integer'image(i));
      check_ring(ring0_mem, i, flt_v, "fir" & integer'image(i));
    end loop;

    read_reg(16#034#, rv);
    check(rv = x"00000000", "filter err count 0");
    read_reg(16#024#, rv);
    check(rv = x"00000000", "live drop count 0");
    read_reg(16#008#, rv);
    check(rv(2) = '1', "warm_done status");
    check(rv(5) = '0' and rv(7) = '0', "no live overflow/timeout");
    check(rv(1) = '0', "filter idle after drain");
    read_reg(16#028#, rv);
    check(unsigned(rv) > 300, "busy cycles include warm preload");

    if errs = 0 then
      report "TB_GESTURE_CORE_FIR_LIVE PASS" severity note;
    else
      report "TB_GESTURE_CORE_FIR_LIVE FAIL errors=" & integer'image(errs) severity failure;
    end if;
    done <= true;
    std.env.stop;
    wait;
  end process;
end architecture;
