library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

-- Generic phase-3 PL integration core.  The six thin wrappers select one
-- source and zero or one filter statically via generics; no runtime muxes
-- exist.  See docs/13-phase3-plan.md for the frozen contract.
entity gesture_pl_core is
  generic (
    VARIANT_ID  : std_logic_vector(31 downto 0) := x"47530000";
    FILTER_MODE : integer range 0 to 2 := 0;   -- 0 raw, 1 FIR, 2 IIR
    SOURCE_MODE : integer range 0 to 1 := 0;   -- 0 live, 1 replay
    -- Live acquisition scheduler generics (defaults match the 104 Hz design;
    -- overridable for faster integrated simulation).
    LIVE_POLL_INC           : natural := 104;
    LIVE_POLL_MOD           : natural := 5000000;
    LIVE_IMU_TIMEOUT_CYCLES : natural := 100000;
    LIVE_FIFO_DEPTH         : natural := 64
  );
  port (
    clk : in  std_logic;
    rst : in  std_logic;

    s_axi_awaddr  : in  std_logic_vector(11 downto 0);
    s_axi_awprot  : in  std_logic_vector(2 downto 0);
    s_axi_awvalid : in  std_logic;
    s_axi_awready : out std_logic;
    s_axi_wdata   : in  std_logic_vector(31 downto 0);
    s_axi_wstrb   : in  std_logic_vector(3 downto 0);
    s_axi_wvalid  : in  std_logic;
    s_axi_wready  : out std_logic;
    s_axi_bresp   : out std_logic_vector(1 downto 0);
    s_axi_bvalid  : out std_logic;
    s_axi_bready  : in  std_logic;
    s_axi_araddr  : in  std_logic_vector(11 downto 0);
    s_axi_arprot  : in  std_logic_vector(2 downto 0);
    s_axi_arvalid : in  std_logic;
    s_axi_arready : out std_logic;
    s_axi_rdata   : out std_logic_vector(31 downto 0);
    s_axi_rresp   : out std_logic_vector(1 downto 0);
    s_axi_rvalid  : out std_logic;
    s_axi_rready  : in  std_logic;

    -- Ring 0 native BRAM write port (relative byte addresses)
    ring0_bram_en   : out std_logic;
    ring0_bram_we   : out std_logic_vector(3 downto 0);
    ring0_bram_addr : out std_logic_vector(31 downto 0);
    ring0_bram_din  : out std_logic_vector(31 downto 0);

    -- Ring 1 native BRAM write port (live filtered builds only)
    ring1_bram_en   : out std_logic;
    ring1_bram_we   : out std_logic_vector(3 downto 0);
    ring1_bram_addr : out std_logic_vector(31 downto 0);
    ring1_bram_din  : out std_logic_vector(31 downto 0);

    -- Live acquisition pins / LED levels
    clk5         : in  std_logic;
    rst5_n       : in  std_logic;
    miso         : in  std_logic;
    mosi         : out std_logic;
    sclk         : out std_logic;
    cs           : out std_logic;
    cfg_done_led : out std_logic;
    timeout_led  : out std_logic;
    busy_led     : out std_logic;

    -- FIR Compiler interface
    fir_aresetn : out std_logic;
    fir_s_tvalid : out std_logic;
    fir_s_tready : in  std_logic;
    fir_s_tdata  : out std_logic_vector(15 downto 0);
    fir_m_tvalid : in  std_logic;
    fir_m_tready : out std_logic;
    fir_m_tdata  : in  std_logic_vector(23 downto 0);

    -- IIR HLS core interface
    iir_ap_rst_n      : out std_logic;
    iir_ap_start      : out std_logic;
    iir_ap_done       : in  std_logic;
    iir_ap_idle       : in  std_logic;
    iir_ap_ready      : in  std_logic;
    iir_in_tdata      : out std_logic_vector(15 downto 0);
    iir_in_tvalid     : out std_logic;
    iir_in_tready     : in  std_logic;
    iir_in_tkeep      : out std_logic_vector(1 downto 0);
    iir_in_tstrb      : out std_logic_vector(1 downto 0);
    iir_in_tlast      : out std_logic_vector(0 downto 0);
    iir_out_tdata     : in  std_logic_vector(15 downto 0);
    iir_out_tvalid    : in  std_logic;
    iir_out_tready    : out std_logic;
    iir_out_tkeep     : in  std_logic_vector(1 downto 0);
    iir_out_tstrb     : in  std_logic_vector(1 downto 0);
    iir_out_tlast     : in  std_logic_vector(0 downto 0);
    iir_reset_arm     : out std_logic_vector(0 downto 0);
    iir_warm_start    : out std_logic_vector(0 downto 0);
    iir_framing_error : in  std_logic_vector(0 downto 0)
  );
end entity;

architecture rtl of gesture_pl_core is
  -- Control / status
  signal ctrl_src_en         : std_logic;
  signal ctrl_filter_en      : std_logic;
  signal ctrl_filter_warm    : std_logic;
  signal ctrl_ring_stall     : std_logic;
  signal ctrl_filter_reset   : std_logic;
  signal ctrl_datapath_reset : std_logic;
  signal mbox_push           : std_logic;
  signal mbox_w0, mbox_w1, mbox_w2 : std_logic_vector(31 downto 0);
  signal debug_cfg           : std_logic_vector(1 downto 0);
  signal status_clear        : std_logic;
  signal scratch_unused      : std_logic_vector(31 downto 0);

  -- Source
  signal src_valid  : std_logic;
  signal src_ready  : std_logic;
  signal src_sample : sample_t;

  signal live_ready_status : std_logic;
  signal live_fifo_empty   : std_logic;
  signal live_drop_count   : std_logic_vector(31 downto 0);
  signal live_overflow_evt : std_logic;
  signal live_timeout_evt  : std_logic;
  signal live_cfg_done     : std_logic;
  signal live_busy         : std_logic;
  signal live_timeout_level : std_logic;
  signal live_mosi, live_sclk, live_cs : std_logic;
  signal live_cfg_led, live_timeout_led, live_busy_led : std_logic;

  signal mbox_ready       : std_logic;
  signal mbox_push_reject : std_logic;
  signal replay_seq_unused : std_logic_vector(31 downto 0);

  -- Fork / ring paths
  signal r0_in_valid  : std_logic;
  signal r0_in_ready  : std_logic;
  signal r0_in_sample : sample_t;
  signal r1_in_valid  : std_logic;
  signal r1_in_ready  : std_logic;
  signal r1_in_sample : sample_t;

  signal r0_bram_en_i   : std_logic;
  signal r0_bram_we_i   : std_logic_vector(3 downto 0);
  signal r0_bram_addr_i : std_logic_vector(31 downto 0);
  signal r0_bram_din_i  : std_logic_vector(31 downto 0);
  signal r1_bram_en_i   : std_logic;
  signal r1_bram_we_i   : std_logic_vector(3 downto 0);
  signal r1_bram_addr_i : std_logic_vector(31 downto 0);
  signal r1_bram_din_i  : std_logic_vector(31 downto 0);

  signal ring0_write_count, ring1_write_count : std_logic_vector(31 downto 0);
  signal ring0_wrap_count,  ring1_wrap_count  : std_logic_vector(31 downto 0);

  -- Filter
  signal flt_in_valid  : std_logic;
  signal flt_in_ready  : std_logic;
  signal flt_in_sample : sample_t;
  signal flt_out_valid : std_logic;
  signal flt_out_ready : std_logic;
  signal flt_out_sample : sample_t;
  signal flt_busy         : std_logic;
  signal flt_warm_done    : std_logic;
  signal flt_err_pulse    : std_logic;
  signal flt_busy_cycles  : std_logic_vector(31 downto 0);
  signal flt_last_latency : std_logic_vector(31 downto 0);
  signal flt_out_count    : std_logic_vector(31 downto 0);
  signal flt_err_count    : std_logic_vector(31 downto 0);
  signal flt_rst          : std_logic;
  signal dp_ring_rst      : std_logic;
  signal dp_src_rst       : std_logic;

  -- Sticky flags, counters, status
  signal framing_error_sticky     : std_logic := '0';
  signal live_overflow_sticky     : std_logic := '0';
  signal live_timeout_sticky      : std_logic := '0';
  signal mailbox_overflow_sticky  : std_logic := '0';
  signal src_count_r              : unsigned(31 downto 0) := (others => '0');
  signal reject_count_r           : unsigned(31 downto 0) := (others => '0');
  signal status_vec               : std_logic_vector(15 downto 0);
  signal src_drop_count_vec       : std_logic_vector(31 downto 0);
  signal src_count_vec            : std_logic_vector(31 downto 0);
begin
  flt_rst      <= rst or ctrl_datapath_reset or ctrl_filter_reset;
  dp_ring_rst  <= rst or ctrl_datapath_reset;
  dp_src_rst   <= rst or ctrl_datapath_reset;

  ------------------------------------------------------------------
  -- AXI-Lite control
  ------------------------------------------------------------------
  u_ctrl : entity work.gesture_axi_ctrl
    port map (
      clk => clk,
      rst => rst,
      s_axi_awaddr  => s_axi_awaddr(7 downto 0),
      s_axi_awprot  => s_axi_awprot,
      s_axi_awvalid => s_axi_awvalid,
      s_axi_awready => s_axi_awready,
      s_axi_wdata   => s_axi_wdata,
      s_axi_wstrb   => s_axi_wstrb,
      s_axi_wvalid  => s_axi_wvalid,
      s_axi_wready  => s_axi_wready,
      s_axi_bresp   => s_axi_bresp,
      s_axi_bvalid  => s_axi_bvalid,
      s_axi_bready  => s_axi_bready,
      s_axi_araddr  => s_axi_araddr(7 downto 0),
      s_axi_arprot  => s_axi_arprot,
      s_axi_arvalid => s_axi_arvalid,
      s_axi_arready => s_axi_arready,
      s_axi_rdata   => s_axi_rdata,
      s_axi_rresp   => s_axi_rresp,
      s_axi_rvalid  => s_axi_rvalid,
      s_axi_rready  => s_axi_rready,
      variant_id          => VARIANT_ID,
      status              => status_vec,
      src_count           => src_count_vec,
      src_drop_count      => src_drop_count_vec,
      filter_busy_cycles  => flt_busy_cycles,
      filter_last_latency => flt_last_latency,
      filter_out_count    => flt_out_count,
      filter_err_count    => flt_err_count,
      ring0_write_count   => ring0_write_count,
      ring1_write_count   => ring1_write_count,
      ring0_wrap_count    => ring0_wrap_count,
      ring1_wrap_count    => ring1_wrap_count,
      ctrl_src_en         => ctrl_src_en,
      ctrl_filter_en      => ctrl_filter_en,
      ctrl_filter_warm    => ctrl_filter_warm,
      ctrl_ring_stall     => ctrl_ring_stall,
      ctrl_filter_reset   => ctrl_filter_reset,
      ctrl_datapath_reset => ctrl_datapath_reset,
      mbox_push           => mbox_push,
      mbox_w0             => mbox_w0,
      mbox_w1             => mbox_w1,
      mbox_w2             => mbox_w2,
      debug_cfg           => debug_cfg,
      status_clear        => status_clear,
      scratch_out         => scratch_unused
    );

  ------------------------------------------------------------------
  -- Sample source: live IMU acquisition or replay mailbox
  ------------------------------------------------------------------
  g_src_live : if SOURCE_MODE = 0 generate
    u_live : entity work.gesture_live_source
      generic map (
        POLL_INC => LIVE_POLL_INC,
        POLL_MOD => LIVE_POLL_MOD,
        IMU_TIMEOUT_CYCLES => LIVE_IMU_TIMEOUT_CYCLES,
        FIFO_DEPTH => LIVE_FIFO_DEPTH
      )
      port map (
        clk100   => clk,
        rst_sys  => rst,
        soft_reset => ctrl_datapath_reset,
        clk5     => clk5,
        rst5_n   => rst5_n,
        src_en   => ctrl_src_en,
        out_valid => src_valid,
        out_ready => src_ready,
        out_sample => src_sample,
        src_ready_status => live_ready_status,
        fifo_empty => live_fifo_empty,
        drop_count => live_drop_count,
        overflow_evt => live_overflow_evt,
        timeout_evt => live_timeout_evt,
        cfg_done_100 => live_cfg_done,
        busy_100 => live_busy,
        timeout_level => live_timeout_level,
        miso => miso,
        mosi => live_mosi,
        sclk => live_sclk,
        cs => live_cs,
        cfg_done_led => live_cfg_led,
        timeout_led => live_timeout_led,
        busy_led => live_busy_led
      );
    mbox_ready <= '0';
    mbox_push_reject <= '0';
    replay_seq_unused <= (others => '0');
  else generate
    u_replay : entity work.gesture_replay_source
      port map (
        clk => clk,
        rst => dp_src_rst,
        src_en => ctrl_src_en,
        mbox_push => mbox_push,
        mbox_w0 => mbox_w0,
        mbox_w1 => mbox_w1,
        mbox_w2 => mbox_w2,
        out_valid => src_valid,
        out_ready => src_ready,
        out_sample => src_sample,
        mailbox_ready => mbox_ready,
        push_reject => mbox_push_reject,
        seq_out => replay_seq_unused
      );
    live_ready_status <= '0';
    live_fifo_empty <= '0';
    live_drop_count <= (others => '0');
    live_overflow_evt <= '0';
    live_timeout_evt <= '0';
    live_cfg_done <= '0';
    live_busy <= '0';
    live_timeout_level <= '0';
    live_mosi <= '0';
    live_sclk <= '0';
    live_cs <= '1';
    live_cfg_led <= '0';
    live_timeout_led <= '0';
    live_busy_led <= '0';
  end generate;

  mosi <= live_mosi;
  sclk <= live_sclk;
  cs <= live_cs;
  cfg_done_led <= live_cfg_led;
  timeout_led <= live_timeout_led;
  busy_led <= live_busy_led;

  ------------------------------------------------------------------
  -- Source-to-ring/filter routing (statically selected by generics)
  ------------------------------------------------------------------
  g_route_raw : if FILTER_MODE = 0 generate
    r0_in_valid  <= src_valid;
    r0_in_sample <= src_sample;
    src_ready    <= r0_in_ready;

    r1_in_valid  <= '0';
    r1_in_sample <= src_sample;

    flt_in_valid  <= '0';
    flt_in_sample <= (others => '0');
    flt_out_ready <= '0';

  elsif FILTER_MODE /= 0 and SOURCE_MODE = 0 generate
    -- Filtered live: atomic broadcast of raw to ring1 and filter.  Both
    -- sinks must accept in the same cycle, otherwise a source sample held
    -- under backpressure would be written/processed repeatedly.
    r1_in_valid  <= src_valid and (flt_in_ready or (not ctrl_filter_en));
    r1_in_sample <= src_sample;

    flt_in_valid  <= src_valid and r1_in_ready and ctrl_filter_en;
    flt_in_sample <= src_sample;

    src_ready <= r1_in_ready and (flt_in_ready or (not ctrl_filter_en));

    r0_in_valid  <= flt_out_valid;
    r0_in_sample <= flt_out_sample;
    flt_out_ready <= r0_in_ready;
  else generate
    -- Filtered replay: source -> filter -> ring0; no raw ring.
    r1_in_valid  <= '0';
    r1_in_sample <= src_sample;

    flt_in_valid  <= src_valid;
    flt_in_sample <= src_sample;
    src_ready     <= flt_in_ready;

    r0_in_valid  <= flt_out_valid;
    r0_in_sample <= flt_out_sample;
    flt_out_ready <= r0_in_ready;
  end generate;

  ------------------------------------------------------------------
  -- Selected filter (or none)
  ------------------------------------------------------------------
  g_filter_fir : if FILTER_MODE = 1 generate
    u_fir : entity work.gesture_fir_filter
      port map (
        clk => clk,
        rst => flt_rst,
        enable => ctrl_filter_en,
        warm => ctrl_filter_warm,
        in_valid => flt_in_valid,
        in_ready => flt_in_ready,
        in_sample => flt_in_sample,
        out_valid => flt_out_valid,
        out_ready => flt_out_ready,
        out_sample => flt_out_sample,
        fir_aresetn => fir_aresetn,
        fir_s_tvalid => fir_s_tvalid,
        fir_s_tready => fir_s_tready,
        fir_s_tdata => fir_s_tdata,
        fir_m_tvalid => fir_m_tvalid,
        fir_m_tready => fir_m_tready,
        fir_m_tdata => fir_m_tdata,
        busy => flt_busy,
        warm_done => flt_warm_done,
        err_pulse => flt_err_pulse,
        busy_cycles => flt_busy_cycles,
        last_latency => flt_last_latency,
        out_count => flt_out_count,
        err_count => flt_err_count
      );
    iir_ap_rst_n <= '0';
    iir_ap_start <= '0';
    iir_in_tdata <= (others => '0');
    iir_in_tvalid <= '0';
    iir_in_tkeep <= "00";
    iir_in_tstrb <= "00";
    iir_in_tlast <= "0";
    iir_out_tready <= '0';
    iir_reset_arm <= "0";
    iir_warm_start <= "0";

  elsif FILTER_MODE = 2 generate
    u_iir : entity work.gesture_iir_filter
      port map (
        clk => clk,
        rst => flt_rst,
        enable => ctrl_filter_en,
        warm => ctrl_filter_warm,
        debug_cfg => debug_cfg,
        in_valid => flt_in_valid,
        in_ready => flt_in_ready,
        in_sample => flt_in_sample,
        out_valid => flt_out_valid,
        out_ready => flt_out_ready,
        out_sample => flt_out_sample,
        iir_ap_rst_n => iir_ap_rst_n,
        iir_ap_start => iir_ap_start,
        iir_ap_done => iir_ap_done,
        iir_ap_idle => iir_ap_idle,
        iir_ap_ready => iir_ap_ready,
        iir_in_tdata => iir_in_tdata,
        iir_in_tvalid => iir_in_tvalid,
        iir_in_tready => iir_in_tready,
        iir_in_tkeep => iir_in_tkeep,
        iir_in_tstrb => iir_in_tstrb,
        iir_in_tlast => iir_in_tlast,
        iir_out_tdata => iir_out_tdata,
        iir_out_tvalid => iir_out_tvalid,
        iir_out_tready => iir_out_tready,
        iir_out_tkeep => iir_out_tkeep,
        iir_out_tstrb => iir_out_tstrb,
        iir_out_tlast => iir_out_tlast,
        iir_reset_arm => iir_reset_arm,
        iir_warm_start => iir_warm_start,
        iir_framing_error => iir_framing_error,
        busy => flt_busy,
        warm_done => flt_warm_done,
        err_pulse => flt_err_pulse,
        busy_cycles => flt_busy_cycles,
        last_latency => flt_last_latency,
        out_count => flt_out_count,
        err_count => flt_err_count
      );
    fir_aresetn <= '0';
    fir_s_tvalid <= '0';
    fir_s_tdata <= (others => '0');
    fir_m_tready <= '0';

  else generate
    flt_in_ready <= '0';
    flt_out_valid <= '0';
    flt_out_sample <= (others => '0');
    flt_busy <= '0';
    flt_warm_done <= '0';
    flt_err_pulse <= '0';
    flt_busy_cycles <= (others => '0');
    flt_last_latency <= (others => '0');
    flt_out_count <= (others => '0');
    flt_err_count <= (others => '0');

    fir_aresetn <= '0';
    fir_s_tvalid <= '0';
    fir_s_tdata <= (others => '0');
    fir_m_tready <= '0';

    iir_ap_rst_n <= '0';
    iir_ap_start <= '0';
    iir_in_tdata <= (others => '0');
    iir_in_tvalid <= '0';
    iir_in_tkeep <= "00";
    iir_in_tstrb <= "00";
    iir_in_tlast <= "0";
    iir_out_tready <= '0';
    iir_reset_arm <= "0";
    iir_warm_start <= "0";
  end generate;

  ------------------------------------------------------------------
  -- Ring writers
  ------------------------------------------------------------------
  u_ring0 : entity work.gesture_ring_writer
    port map (
      clk => clk,
      rst => dp_ring_rst,
      stall => ctrl_ring_stall,
      in_valid => r0_in_valid,
      in_ready => r0_in_ready,
      in_sample => r0_in_sample,
      bram_en => r0_bram_en_i,
      bram_we => r0_bram_we_i,
      bram_addr => r0_bram_addr_i,
      bram_din => r0_bram_din_i,
      write_count => ring0_write_count,
      wrap_count => ring0_wrap_count
    );

  ring0_bram_en <= r0_bram_en_i;
  ring0_bram_we <= r0_bram_we_i;
  ring0_bram_addr <= r0_bram_addr_i;
  ring0_bram_din <= r0_bram_din_i;

  g_ring1 : if (FILTER_MODE /= 0 and SOURCE_MODE = 0) generate
    u_ring1 : entity work.gesture_ring_writer
      port map (
        clk => clk,
        rst => dp_ring_rst,
        stall => ctrl_ring_stall,
        in_valid => r1_in_valid,
        in_ready => r1_in_ready,
        in_sample => r1_in_sample,
        bram_en => r1_bram_en_i,
        bram_we => r1_bram_we_i,
        bram_addr => r1_bram_addr_i,
        bram_din => r1_bram_din_i,
        write_count => ring1_write_count,
        wrap_count => ring1_wrap_count
      );
  else generate
    r1_in_ready <= '0';
    r1_bram_en_i <= '0';
    r1_bram_we_i <= "0000";
    r1_bram_addr_i <= (others => '0');
    r1_bram_din_i <= (others => '0');
    ring1_write_count <= (others => '0');
    ring1_wrap_count <= (others => '0');
  end generate;

  ring1_bram_en <= r1_bram_en_i;
  ring1_bram_we <= r1_bram_we_i;
  ring1_bram_addr <= r1_bram_addr_i;
  ring1_bram_din <= r1_bram_din_i;

  ------------------------------------------------------------------
  -- Counters and sticky flags
  ------------------------------------------------------------------
  process(clk)
  begin
    if rising_edge(clk) then
      if rst = '1' or ctrl_datapath_reset = '1' then
        src_count_r <= (others => '0');
      elsif src_valid = '1' and src_ready = '1' then
        src_count_r <= src_count_r + 1;
      end if;
    end if;
  end process;
  src_count_vec <= std_logic_vector(src_count_r);

  process(clk)
  begin
    if rising_edge(clk) then
      if rst = '1' or ctrl_datapath_reset = '1' then
        reject_count_r <= (others => '0');
      elsif mbox_push_reject = '1' then
        reject_count_r <= reject_count_r + 1;
      end if;
    end if;
  end process;

  src_drop_count_vec <= live_drop_count when SOURCE_MODE = 0
                        else std_logic_vector(reject_count_r);

  process(clk)
  begin
    if rising_edge(clk) then
      if rst = '1' then
        framing_error_sticky <= '0';
        live_overflow_sticky <= '0';
        live_timeout_sticky <= '0';
        mailbox_overflow_sticky <= '0';
      elsif ctrl_datapath_reset = '1' or status_clear = '1' then
        framing_error_sticky <= '0';
        live_overflow_sticky <= '0';
        live_timeout_sticky <= '0';
        mailbox_overflow_sticky <= '0';
      else
        if flt_err_pulse = '1' then
          framing_error_sticky <= '1';
        end if;
        if live_overflow_evt = '1' then
          live_overflow_sticky <= '1';
        end if;
        if live_timeout_evt = '1' then
          live_timeout_sticky <= '1';
        end if;
        if mbox_push_reject = '1' then
          mailbox_overflow_sticky <= '1';
        end if;
      end if;
    end if;
  end process;

  status_vec(0) <= live_ready_status when SOURCE_MODE = 0 else mbox_ready;
  status_vec(1) <= flt_busy;
  status_vec(2) <= flt_warm_done;
  status_vec(3) <= framing_error_sticky;
  status_vec(4) <= live_fifo_empty;
  status_vec(5) <= live_overflow_sticky;
  status_vec(6) <= live_cfg_done;
  status_vec(7) <= live_timeout_sticky;
  status_vec(8) <= ctrl_ring_stall;
  status_vec(9) <= mbox_ready when SOURCE_MODE = 1 else '0';
  status_vec(10) <= mailbox_overflow_sticky;
  status_vec(11) <= live_busy;
  status_vec(15 downto 12) <= (others => '0');
end architecture;
