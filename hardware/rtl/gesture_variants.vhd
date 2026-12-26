library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

-- Six thin variant wrappers around gesture_pl_core.  Each exposes only the
-- ports required by its fixed filter/source combination and carries the
-- AXI4-Lite interface attributes used by the block design.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

entity gesture_pl_raw_live is
  generic (
    MODEL_ID : integer range 0 to 1 := 0   -- 0 CNN, 1 SNN
  );
  port (
    s_axi_aclk           : in  std_logic;
    s_axi_aresetn        : in  std_logic;
    s_axi_awaddr         : in  std_logic_vector(11 downto 0);
    s_axi_awprot         : in  std_logic_vector(2 downto 0);
    s_axi_awvalid        : in  std_logic;
    s_axi_awready        : out std_logic;
    s_axi_wdata          : in  std_logic_vector(31 downto 0);
    s_axi_wstrb          : in  std_logic_vector(3 downto 0);
    s_axi_wvalid         : in  std_logic;
    s_axi_wready         : out std_logic;
    s_axi_bresp          : out std_logic_vector(1 downto 0);
    s_axi_bvalid         : out std_logic;
    s_axi_bready         : in  std_logic;
    s_axi_araddr         : in  std_logic_vector(11 downto 0);
    s_axi_arprot         : in  std_logic_vector(2 downto 0);
    s_axi_arvalid        : in  std_logic;
    s_axi_arready        : out std_logic;
    s_axi_rdata          : out std_logic_vector(31 downto 0);
    s_axi_rresp          : out std_logic_vector(1 downto 0);
    s_axi_rvalid         : out std_logic;
    s_axi_rready         : in  std_logic;
    ring0_bram_en        : out std_logic;
    ring0_bram_we        : out std_logic_vector(3 downto 0);
    ring0_bram_addr      : out std_logic_vector(31 downto 0);
    ring0_bram_din       : out std_logic_vector(31 downto 0);
    clk5                 : in  std_logic;
    rst5_n               : in  std_logic;
    miso                 : in  std_logic;
    mosi                 : out std_logic;
    sclk                 : out std_logic;
    cs                   : out std_logic;
    cfg_done             : out std_logic;
    timeout_error        : out std_logic;
    busy                 : out std_logic
  );
  attribute X_INTERFACE_INFO : string;
  attribute X_INTERFACE_PARAMETER : string;
  attribute X_INTERFACE_INFO of s_axi_aclk : signal is "xilinx.com:signal:clock:1.0 s_axi_aclk CLK";
  attribute X_INTERFACE_PARAMETER of s_axi_aclk : signal is "XIL_INTERFACENAME s_axi_aclk, ASSOCIATED_BUSIF s_axi, ASSOCIATED_RESET s_axi_aresetn, FREQ_HZ 100000000, FREQ_TOLERANCE_HZ 0, PHASE 0.0, INSERT_VIP 0";
  attribute X_INTERFACE_INFO of s_axi_aresetn : signal is "xilinx.com:signal:reset:1.0 s_axi_aresetn RST";
  attribute X_INTERFACE_PARAMETER of s_axi_aresetn : signal is "XIL_INTERFACENAME s_axi_aresetn, POLARITY ACTIVE_LOW, INSERT_VIP 0";
  attribute X_INTERFACE_INFO of s_axi_awaddr : signal is "xilinx.com:interface:aximm:1.0 s_axi AWADDR";
  attribute X_INTERFACE_INFO of s_axi_awprot : signal is "xilinx.com:interface:aximm:1.0 s_axi AWPROT";
  attribute X_INTERFACE_INFO of s_axi_awvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi AWVALID";
  attribute X_INTERFACE_INFO of s_axi_awready : signal is "xilinx.com:interface:aximm:1.0 s_axi AWREADY";
  attribute X_INTERFACE_INFO of s_axi_wdata : signal is "xilinx.com:interface:aximm:1.0 s_axi WDATA";
  attribute X_INTERFACE_INFO of s_axi_wstrb : signal is "xilinx.com:interface:aximm:1.0 s_axi WSTRB";
  attribute X_INTERFACE_INFO of s_axi_wvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi WVALID";
  attribute X_INTERFACE_INFO of s_axi_wready : signal is "xilinx.com:interface:aximm:1.0 s_axi WREADY";
  attribute X_INTERFACE_INFO of s_axi_bresp : signal is "xilinx.com:interface:aximm:1.0 s_axi BRESP";
  attribute X_INTERFACE_INFO of s_axi_bvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi BVALID";
  attribute X_INTERFACE_INFO of s_axi_bready : signal is "xilinx.com:interface:aximm:1.0 s_axi BREADY";
  attribute X_INTERFACE_INFO of s_axi_araddr : signal is "xilinx.com:interface:aximm:1.0 s_axi ARADDR";
  attribute X_INTERFACE_INFO of s_axi_arprot : signal is "xilinx.com:interface:aximm:1.0 s_axi ARPROT";
  attribute X_INTERFACE_INFO of s_axi_arvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi ARVALID";
  attribute X_INTERFACE_INFO of s_axi_arready : signal is "xilinx.com:interface:aximm:1.0 s_axi ARREADY";
  attribute X_INTERFACE_INFO of s_axi_rdata : signal is "xilinx.com:interface:aximm:1.0 s_axi RDATA";
  attribute X_INTERFACE_INFO of s_axi_rresp : signal is "xilinx.com:interface:aximm:1.0 s_axi RRESP";
  attribute X_INTERFACE_INFO of s_axi_rvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi RVALID";
  attribute X_INTERFACE_INFO of s_axi_rready : signal is "xilinx.com:interface:aximm:1.0 s_axi RREADY";
  attribute X_INTERFACE_PARAMETER of s_axi_awaddr : signal is "XIL_INTERFACENAME s_axi, PROTOCOL AXI4LITE, FREQ_HZ 100000000, ID_WIDTH 0, ADDR_WIDTH 12, DATA_WIDTH 32, READ_WRITE_MODE READ_WRITE, HAS_BURST 0, HAS_LOCK 0, HAS_PROT 1, HAS_CACHE 0, HAS_QOS 0, HAS_REGION 0, HAS_WSTRB 1, HAS_BRESP 1, HAS_RRESP 1, SUPPORTS_NARROW_BURST 0, NUM_READ_OUTSTANDING 1, NUM_WRITE_OUTSTANDING 1, MAX_BURST_LENGTH 1, PHASE 0.0, INSERT_VIP 0";
end entity;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

architecture rtl of gesture_pl_raw_live is
  signal rst : std_logic;
  constant variant_id_c : std_logic_vector(31 downto 0) :=
    x"47530000" or std_logic_vector(to_unsigned(0*16 + 0*4 + MODEL_ID, 32));
begin
  rst <= not s_axi_aresetn;

  u_core : entity work.gesture_pl_core
    generic map (
      VARIANT_ID  => variant_id_c,
      FILTER_MODE => 0,
      SOURCE_MODE => 0
    )
    port map (
      clk => s_axi_aclk,
      rst => rst,
      s_axi_awaddr => s_axi_awaddr,
      s_axi_awprot => s_axi_awprot,
      s_axi_awvalid => s_axi_awvalid,
      s_axi_awready => s_axi_awready,
      s_axi_wdata => s_axi_wdata,
      s_axi_wstrb => s_axi_wstrb,
      s_axi_wvalid => s_axi_wvalid,
      s_axi_wready => s_axi_wready,
      s_axi_bresp => s_axi_bresp,
      s_axi_bvalid => s_axi_bvalid,
      s_axi_bready => s_axi_bready,
      s_axi_araddr => s_axi_araddr,
      s_axi_arprot => s_axi_arprot,
      s_axi_arvalid => s_axi_arvalid,
      s_axi_arready => s_axi_arready,
      s_axi_rdata => s_axi_rdata,
      s_axi_rresp => s_axi_rresp,
      s_axi_rvalid => s_axi_rvalid,
      s_axi_rready => s_axi_rready,
      ring0_bram_en => ring0_bram_en,
      ring0_bram_we => ring0_bram_we,
      ring0_bram_addr => ring0_bram_addr,
      ring0_bram_din => ring0_bram_din,
      ring1_bram_en => open,
      ring1_bram_we => open,
      ring1_bram_addr => open,
      ring1_bram_din => open,
      clk5 => clk5,
      rst5_n => rst5_n,
      miso => miso,
      mosi => mosi,
      sclk => sclk,
      cs => cs,
      cfg_done_led => cfg_done,
      timeout_led => timeout_error,
      busy_led => busy,
      fir_aresetn => open,
      fir_s_tvalid => open,
      fir_s_tready => '0',
      fir_s_tdata => open,
      fir_m_tvalid => '0',
      fir_m_tready => open,
      fir_m_tdata => (others => '0'),
      iir_ap_rst_n => open,
      iir_ap_start => open,
      iir_ap_done => '0',
      iir_ap_idle => '0',
      iir_ap_ready => '0',
      iir_in_tdata => open,
      iir_in_tvalid => open,
      iir_in_tready => '0',
      iir_in_tkeep => open,
      iir_in_tstrb => open,
      iir_in_tlast => open,
      iir_out_tdata => (others => '0'),
      iir_out_tvalid => '0',
      iir_out_tready => open,
      iir_out_tkeep => (others => '0'),
      iir_out_tstrb => (others => '0'),
      iir_out_tlast => "0",
      iir_reset_arm => open,
      iir_warm_start => open,
      iir_framing_error => "0"
    );
end architecture;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

entity gesture_pl_raw_replay is
  generic (
    MODEL_ID : integer range 0 to 1 := 0   -- 0 CNN, 1 SNN
  );
  port (
    s_axi_aclk           : in  std_logic;
    s_axi_aresetn        : in  std_logic;
    s_axi_awaddr         : in  std_logic_vector(11 downto 0);
    s_axi_awprot         : in  std_logic_vector(2 downto 0);
    s_axi_awvalid        : in  std_logic;
    s_axi_awready        : out std_logic;
    s_axi_wdata          : in  std_logic_vector(31 downto 0);
    s_axi_wstrb          : in  std_logic_vector(3 downto 0);
    s_axi_wvalid         : in  std_logic;
    s_axi_wready         : out std_logic;
    s_axi_bresp          : out std_logic_vector(1 downto 0);
    s_axi_bvalid         : out std_logic;
    s_axi_bready         : in  std_logic;
    s_axi_araddr         : in  std_logic_vector(11 downto 0);
    s_axi_arprot         : in  std_logic_vector(2 downto 0);
    s_axi_arvalid        : in  std_logic;
    s_axi_arready        : out std_logic;
    s_axi_rdata          : out std_logic_vector(31 downto 0);
    s_axi_rresp          : out std_logic_vector(1 downto 0);
    s_axi_rvalid         : out std_logic;
    s_axi_rready         : in  std_logic;
    ring0_bram_en        : out std_logic;
    ring0_bram_we        : out std_logic_vector(3 downto 0);
    ring0_bram_addr      : out std_logic_vector(31 downto 0);
    ring0_bram_din       : out std_logic_vector(31 downto 0)
  );
  attribute X_INTERFACE_INFO : string;
  attribute X_INTERFACE_PARAMETER : string;
  attribute X_INTERFACE_INFO of s_axi_aclk : signal is "xilinx.com:signal:clock:1.0 s_axi_aclk CLK";
  attribute X_INTERFACE_PARAMETER of s_axi_aclk : signal is "XIL_INTERFACENAME s_axi_aclk, ASSOCIATED_BUSIF s_axi, ASSOCIATED_RESET s_axi_aresetn, FREQ_HZ 100000000, FREQ_TOLERANCE_HZ 0, PHASE 0.0, INSERT_VIP 0";
  attribute X_INTERFACE_INFO of s_axi_aresetn : signal is "xilinx.com:signal:reset:1.0 s_axi_aresetn RST";
  attribute X_INTERFACE_PARAMETER of s_axi_aresetn : signal is "XIL_INTERFACENAME s_axi_aresetn, POLARITY ACTIVE_LOW, INSERT_VIP 0";
  attribute X_INTERFACE_INFO of s_axi_awaddr : signal is "xilinx.com:interface:aximm:1.0 s_axi AWADDR";
  attribute X_INTERFACE_INFO of s_axi_awprot : signal is "xilinx.com:interface:aximm:1.0 s_axi AWPROT";
  attribute X_INTERFACE_INFO of s_axi_awvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi AWVALID";
  attribute X_INTERFACE_INFO of s_axi_awready : signal is "xilinx.com:interface:aximm:1.0 s_axi AWREADY";
  attribute X_INTERFACE_INFO of s_axi_wdata : signal is "xilinx.com:interface:aximm:1.0 s_axi WDATA";
  attribute X_INTERFACE_INFO of s_axi_wstrb : signal is "xilinx.com:interface:aximm:1.0 s_axi WSTRB";
  attribute X_INTERFACE_INFO of s_axi_wvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi WVALID";
  attribute X_INTERFACE_INFO of s_axi_wready : signal is "xilinx.com:interface:aximm:1.0 s_axi WREADY";
  attribute X_INTERFACE_INFO of s_axi_bresp : signal is "xilinx.com:interface:aximm:1.0 s_axi BRESP";
  attribute X_INTERFACE_INFO of s_axi_bvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi BVALID";
  attribute X_INTERFACE_INFO of s_axi_bready : signal is "xilinx.com:interface:aximm:1.0 s_axi BREADY";
  attribute X_INTERFACE_INFO of s_axi_araddr : signal is "xilinx.com:interface:aximm:1.0 s_axi ARADDR";
  attribute X_INTERFACE_INFO of s_axi_arprot : signal is "xilinx.com:interface:aximm:1.0 s_axi ARPROT";
  attribute X_INTERFACE_INFO of s_axi_arvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi ARVALID";
  attribute X_INTERFACE_INFO of s_axi_arready : signal is "xilinx.com:interface:aximm:1.0 s_axi ARREADY";
  attribute X_INTERFACE_INFO of s_axi_rdata : signal is "xilinx.com:interface:aximm:1.0 s_axi RDATA";
  attribute X_INTERFACE_INFO of s_axi_rresp : signal is "xilinx.com:interface:aximm:1.0 s_axi RRESP";
  attribute X_INTERFACE_INFO of s_axi_rvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi RVALID";
  attribute X_INTERFACE_INFO of s_axi_rready : signal is "xilinx.com:interface:aximm:1.0 s_axi RREADY";
  attribute X_INTERFACE_PARAMETER of s_axi_awaddr : signal is "XIL_INTERFACENAME s_axi, PROTOCOL AXI4LITE, FREQ_HZ 100000000, ID_WIDTH 0, ADDR_WIDTH 12, DATA_WIDTH 32, READ_WRITE_MODE READ_WRITE, HAS_BURST 0, HAS_LOCK 0, HAS_PROT 1, HAS_CACHE 0, HAS_QOS 0, HAS_REGION 0, HAS_WSTRB 1, HAS_BRESP 1, HAS_RRESP 1, SUPPORTS_NARROW_BURST 0, NUM_READ_OUTSTANDING 1, NUM_WRITE_OUTSTANDING 1, MAX_BURST_LENGTH 1, PHASE 0.0, INSERT_VIP 0";
end entity;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

architecture rtl of gesture_pl_raw_replay is
  signal rst : std_logic;
  constant variant_id_c : std_logic_vector(31 downto 0) :=
    x"47530000" or std_logic_vector(to_unsigned(1*16 + 0*4 + MODEL_ID, 32));
begin
  rst <= not s_axi_aresetn;

  u_core : entity work.gesture_pl_core
    generic map (
      VARIANT_ID  => variant_id_c,
      FILTER_MODE => 0,
      SOURCE_MODE => 1
    )
    port map (
      clk => s_axi_aclk,
      rst => rst,
      s_axi_awaddr => s_axi_awaddr,
      s_axi_awprot => s_axi_awprot,
      s_axi_awvalid => s_axi_awvalid,
      s_axi_awready => s_axi_awready,
      s_axi_wdata => s_axi_wdata,
      s_axi_wstrb => s_axi_wstrb,
      s_axi_wvalid => s_axi_wvalid,
      s_axi_wready => s_axi_wready,
      s_axi_bresp => s_axi_bresp,
      s_axi_bvalid => s_axi_bvalid,
      s_axi_bready => s_axi_bready,
      s_axi_araddr => s_axi_araddr,
      s_axi_arprot => s_axi_arprot,
      s_axi_arvalid => s_axi_arvalid,
      s_axi_arready => s_axi_arready,
      s_axi_rdata => s_axi_rdata,
      s_axi_rresp => s_axi_rresp,
      s_axi_rvalid => s_axi_rvalid,
      s_axi_rready => s_axi_rready,
      ring0_bram_en => ring0_bram_en,
      ring0_bram_we => ring0_bram_we,
      ring0_bram_addr => ring0_bram_addr,
      ring0_bram_din => ring0_bram_din,
      ring1_bram_en => open,
      ring1_bram_we => open,
      ring1_bram_addr => open,
      ring1_bram_din => open,
      clk5 => '0',
      rst5_n => '0',
      miso => '0',
      mosi => open,
      sclk => open,
      cs => open,
      cfg_done_led => open,
      timeout_led => open,
      busy_led => open,
      fir_aresetn => open,
      fir_s_tvalid => open,
      fir_s_tready => '0',
      fir_s_tdata => open,
      fir_m_tvalid => '0',
      fir_m_tready => open,
      fir_m_tdata => (others => '0'),
      iir_ap_rst_n => open,
      iir_ap_start => open,
      iir_ap_done => '0',
      iir_ap_idle => '0',
      iir_ap_ready => '0',
      iir_in_tdata => open,
      iir_in_tvalid => open,
      iir_in_tready => '0',
      iir_in_tkeep => open,
      iir_in_tstrb => open,
      iir_in_tlast => open,
      iir_out_tdata => (others => '0'),
      iir_out_tvalid => '0',
      iir_out_tready => open,
      iir_out_tkeep => (others => '0'),
      iir_out_tstrb => (others => '0'),
      iir_out_tlast => "0",
      iir_reset_arm => open,
      iir_warm_start => open,
      iir_framing_error => "0"
    );
end architecture;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

entity gesture_pl_fir_live is
  generic (
    MODEL_ID : integer range 0 to 1 := 0   -- 0 CNN, 1 SNN
  );
  port (
    s_axi_aclk           : in  std_logic;
    s_axi_aresetn        : in  std_logic;
    s_axi_awaddr         : in  std_logic_vector(11 downto 0);
    s_axi_awprot         : in  std_logic_vector(2 downto 0);
    s_axi_awvalid        : in  std_logic;
    s_axi_awready        : out std_logic;
    s_axi_wdata          : in  std_logic_vector(31 downto 0);
    s_axi_wstrb          : in  std_logic_vector(3 downto 0);
    s_axi_wvalid         : in  std_logic;
    s_axi_wready         : out std_logic;
    s_axi_bresp          : out std_logic_vector(1 downto 0);
    s_axi_bvalid         : out std_logic;
    s_axi_bready         : in  std_logic;
    s_axi_araddr         : in  std_logic_vector(11 downto 0);
    s_axi_arprot         : in  std_logic_vector(2 downto 0);
    s_axi_arvalid        : in  std_logic;
    s_axi_arready        : out std_logic;
    s_axi_rdata          : out std_logic_vector(31 downto 0);
    s_axi_rresp          : out std_logic_vector(1 downto 0);
    s_axi_rvalid         : out std_logic;
    s_axi_rready         : in  std_logic;
    ring0_bram_en        : out std_logic;
    ring0_bram_we        : out std_logic_vector(3 downto 0);
    ring0_bram_addr      : out std_logic_vector(31 downto 0);
    ring0_bram_din       : out std_logic_vector(31 downto 0);
    ring1_bram_en        : out std_logic;
    ring1_bram_we        : out std_logic_vector(3 downto 0);
    ring1_bram_addr      : out std_logic_vector(31 downto 0);
    ring1_bram_din       : out std_logic_vector(31 downto 0);
    clk5                 : in  std_logic;
    rst5_n               : in  std_logic;
    miso                 : in  std_logic;
    mosi                 : out std_logic;
    sclk                 : out std_logic;
    cs                   : out std_logic;
    cfg_done             : out std_logic;
    timeout_error        : out std_logic;
    busy                 : out std_logic;
    fir_aresetn          : out std_logic;
    fir_s_tvalid         : out std_logic;
    fir_s_tready         : in  std_logic;
    fir_s_tdata          : out std_logic_vector(15 downto 0);
    fir_m_tvalid         : in  std_logic;
    fir_m_tready         : out std_logic;
    fir_m_tdata          : in  std_logic_vector(23 downto 0)
  );
  attribute X_INTERFACE_INFO : string;
  attribute X_INTERFACE_PARAMETER : string;
  attribute X_INTERFACE_INFO of s_axi_aclk : signal is "xilinx.com:signal:clock:1.0 s_axi_aclk CLK";
  attribute X_INTERFACE_PARAMETER of s_axi_aclk : signal is "XIL_INTERFACENAME s_axi_aclk, ASSOCIATED_BUSIF s_axi, ASSOCIATED_RESET s_axi_aresetn, FREQ_HZ 100000000, FREQ_TOLERANCE_HZ 0, PHASE 0.0, INSERT_VIP 0";
  attribute X_INTERFACE_INFO of s_axi_aresetn : signal is "xilinx.com:signal:reset:1.0 s_axi_aresetn RST";
  attribute X_INTERFACE_PARAMETER of s_axi_aresetn : signal is "XIL_INTERFACENAME s_axi_aresetn, POLARITY ACTIVE_LOW, INSERT_VIP 0";
  attribute X_INTERFACE_INFO of s_axi_awaddr : signal is "xilinx.com:interface:aximm:1.0 s_axi AWADDR";
  attribute X_INTERFACE_INFO of s_axi_awprot : signal is "xilinx.com:interface:aximm:1.0 s_axi AWPROT";
  attribute X_INTERFACE_INFO of s_axi_awvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi AWVALID";
  attribute X_INTERFACE_INFO of s_axi_awready : signal is "xilinx.com:interface:aximm:1.0 s_axi AWREADY";
  attribute X_INTERFACE_INFO of s_axi_wdata : signal is "xilinx.com:interface:aximm:1.0 s_axi WDATA";
  attribute X_INTERFACE_INFO of s_axi_wstrb : signal is "xilinx.com:interface:aximm:1.0 s_axi WSTRB";
  attribute X_INTERFACE_INFO of s_axi_wvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi WVALID";
  attribute X_INTERFACE_INFO of s_axi_wready : signal is "xilinx.com:interface:aximm:1.0 s_axi WREADY";
  attribute X_INTERFACE_INFO of s_axi_bresp : signal is "xilinx.com:interface:aximm:1.0 s_axi BRESP";
  attribute X_INTERFACE_INFO of s_axi_bvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi BVALID";
  attribute X_INTERFACE_INFO of s_axi_bready : signal is "xilinx.com:interface:aximm:1.0 s_axi BREADY";
  attribute X_INTERFACE_INFO of s_axi_araddr : signal is "xilinx.com:interface:aximm:1.0 s_axi ARADDR";
  attribute X_INTERFACE_INFO of s_axi_arprot : signal is "xilinx.com:interface:aximm:1.0 s_axi ARPROT";
  attribute X_INTERFACE_INFO of s_axi_arvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi ARVALID";
  attribute X_INTERFACE_INFO of s_axi_arready : signal is "xilinx.com:interface:aximm:1.0 s_axi ARREADY";
  attribute X_INTERFACE_INFO of s_axi_rdata : signal is "xilinx.com:interface:aximm:1.0 s_axi RDATA";
  attribute X_INTERFACE_INFO of s_axi_rresp : signal is "xilinx.com:interface:aximm:1.0 s_axi RRESP";
  attribute X_INTERFACE_INFO of s_axi_rvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi RVALID";
  attribute X_INTERFACE_INFO of s_axi_rready : signal is "xilinx.com:interface:aximm:1.0 s_axi RREADY";
  attribute X_INTERFACE_PARAMETER of s_axi_awaddr : signal is "XIL_INTERFACENAME s_axi, PROTOCOL AXI4LITE, FREQ_HZ 100000000, ID_WIDTH 0, ADDR_WIDTH 12, DATA_WIDTH 32, READ_WRITE_MODE READ_WRITE, HAS_BURST 0, HAS_LOCK 0, HAS_PROT 1, HAS_CACHE 0, HAS_QOS 0, HAS_REGION 0, HAS_WSTRB 1, HAS_BRESP 1, HAS_RRESP 1, SUPPORTS_NARROW_BURST 0, NUM_READ_OUTSTANDING 1, NUM_WRITE_OUTSTANDING 1, MAX_BURST_LENGTH 1, PHASE 0.0, INSERT_VIP 0";
end entity;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

architecture rtl of gesture_pl_fir_live is
  signal rst : std_logic;
  constant variant_id_c : std_logic_vector(31 downto 0) :=
    x"47530000" or std_logic_vector(to_unsigned(0*16 + 1*4 + MODEL_ID, 32));
begin
  rst <= not s_axi_aresetn;

  u_core : entity work.gesture_pl_core
    generic map (
      VARIANT_ID  => variant_id_c,
      FILTER_MODE => 1,
      SOURCE_MODE => 0
    )
    port map (
      clk => s_axi_aclk,
      rst => rst,
      s_axi_awaddr => s_axi_awaddr,
      s_axi_awprot => s_axi_awprot,
      s_axi_awvalid => s_axi_awvalid,
      s_axi_awready => s_axi_awready,
      s_axi_wdata => s_axi_wdata,
      s_axi_wstrb => s_axi_wstrb,
      s_axi_wvalid => s_axi_wvalid,
      s_axi_wready => s_axi_wready,
      s_axi_bresp => s_axi_bresp,
      s_axi_bvalid => s_axi_bvalid,
      s_axi_bready => s_axi_bready,
      s_axi_araddr => s_axi_araddr,
      s_axi_arprot => s_axi_arprot,
      s_axi_arvalid => s_axi_arvalid,
      s_axi_arready => s_axi_arready,
      s_axi_rdata => s_axi_rdata,
      s_axi_rresp => s_axi_rresp,
      s_axi_rvalid => s_axi_rvalid,
      s_axi_rready => s_axi_rready,
      ring0_bram_en => ring0_bram_en,
      ring0_bram_we => ring0_bram_we,
      ring0_bram_addr => ring0_bram_addr,
      ring0_bram_din => ring0_bram_din,
      ring1_bram_en => ring1_bram_en,
      ring1_bram_we => ring1_bram_we,
      ring1_bram_addr => ring1_bram_addr,
      ring1_bram_din => ring1_bram_din,
      clk5 => clk5,
      rst5_n => rst5_n,
      miso => miso,
      mosi => mosi,
      sclk => sclk,
      cs => cs,
      cfg_done_led => cfg_done,
      timeout_led => timeout_error,
      busy_led => busy,
      fir_aresetn => fir_aresetn,
      fir_s_tvalid => fir_s_tvalid,
      fir_s_tready => fir_s_tready,
      fir_s_tdata => fir_s_tdata,
      fir_m_tvalid => fir_m_tvalid,
      fir_m_tready => fir_m_tready,
      fir_m_tdata => fir_m_tdata,
      iir_ap_rst_n => open,
      iir_ap_start => open,
      iir_ap_done => '0',
      iir_ap_idle => '0',
      iir_ap_ready => '0',
      iir_in_tdata => open,
      iir_in_tvalid => open,
      iir_in_tready => '0',
      iir_in_tkeep => open,
      iir_in_tstrb => open,
      iir_in_tlast => open,
      iir_out_tdata => (others => '0'),
      iir_out_tvalid => '0',
      iir_out_tready => open,
      iir_out_tkeep => (others => '0'),
      iir_out_tstrb => (others => '0'),
      iir_out_tlast => "0",
      iir_reset_arm => open,
      iir_warm_start => open,
      iir_framing_error => "0"
    );
end architecture;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

entity gesture_pl_fir_replay is
  generic (
    MODEL_ID : integer range 0 to 1 := 0   -- 0 CNN, 1 SNN
  );
  port (
    s_axi_aclk           : in  std_logic;
    s_axi_aresetn        : in  std_logic;
    s_axi_awaddr         : in  std_logic_vector(11 downto 0);
    s_axi_awprot         : in  std_logic_vector(2 downto 0);
    s_axi_awvalid        : in  std_logic;
    s_axi_awready        : out std_logic;
    s_axi_wdata          : in  std_logic_vector(31 downto 0);
    s_axi_wstrb          : in  std_logic_vector(3 downto 0);
    s_axi_wvalid         : in  std_logic;
    s_axi_wready         : out std_logic;
    s_axi_bresp          : out std_logic_vector(1 downto 0);
    s_axi_bvalid         : out std_logic;
    s_axi_bready         : in  std_logic;
    s_axi_araddr         : in  std_logic_vector(11 downto 0);
    s_axi_arprot         : in  std_logic_vector(2 downto 0);
    s_axi_arvalid        : in  std_logic;
    s_axi_arready        : out std_logic;
    s_axi_rdata          : out std_logic_vector(31 downto 0);
    s_axi_rresp          : out std_logic_vector(1 downto 0);
    s_axi_rvalid         : out std_logic;
    s_axi_rready         : in  std_logic;
    ring0_bram_en        : out std_logic;
    ring0_bram_we        : out std_logic_vector(3 downto 0);
    ring0_bram_addr      : out std_logic_vector(31 downto 0);
    ring0_bram_din       : out std_logic_vector(31 downto 0);
    fir_aresetn          : out std_logic;
    fir_s_tvalid         : out std_logic;
    fir_s_tready         : in  std_logic;
    fir_s_tdata          : out std_logic_vector(15 downto 0);
    fir_m_tvalid         : in  std_logic;
    fir_m_tready         : out std_logic;
    fir_m_tdata          : in  std_logic_vector(23 downto 0)
  );
  attribute X_INTERFACE_INFO : string;
  attribute X_INTERFACE_PARAMETER : string;
  attribute X_INTERFACE_INFO of s_axi_aclk : signal is "xilinx.com:signal:clock:1.0 s_axi_aclk CLK";
  attribute X_INTERFACE_PARAMETER of s_axi_aclk : signal is "XIL_INTERFACENAME s_axi_aclk, ASSOCIATED_BUSIF s_axi, ASSOCIATED_RESET s_axi_aresetn, FREQ_HZ 100000000, FREQ_TOLERANCE_HZ 0, PHASE 0.0, INSERT_VIP 0";
  attribute X_INTERFACE_INFO of s_axi_aresetn : signal is "xilinx.com:signal:reset:1.0 s_axi_aresetn RST";
  attribute X_INTERFACE_PARAMETER of s_axi_aresetn : signal is "XIL_INTERFACENAME s_axi_aresetn, POLARITY ACTIVE_LOW, INSERT_VIP 0";
  attribute X_INTERFACE_INFO of s_axi_awaddr : signal is "xilinx.com:interface:aximm:1.0 s_axi AWADDR";
  attribute X_INTERFACE_INFO of s_axi_awprot : signal is "xilinx.com:interface:aximm:1.0 s_axi AWPROT";
  attribute X_INTERFACE_INFO of s_axi_awvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi AWVALID";
  attribute X_INTERFACE_INFO of s_axi_awready : signal is "xilinx.com:interface:aximm:1.0 s_axi AWREADY";
  attribute X_INTERFACE_INFO of s_axi_wdata : signal is "xilinx.com:interface:aximm:1.0 s_axi WDATA";
  attribute X_INTERFACE_INFO of s_axi_wstrb : signal is "xilinx.com:interface:aximm:1.0 s_axi WSTRB";
  attribute X_INTERFACE_INFO of s_axi_wvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi WVALID";
  attribute X_INTERFACE_INFO of s_axi_wready : signal is "xilinx.com:interface:aximm:1.0 s_axi WREADY";
  attribute X_INTERFACE_INFO of s_axi_bresp : signal is "xilinx.com:interface:aximm:1.0 s_axi BRESP";
  attribute X_INTERFACE_INFO of s_axi_bvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi BVALID";
  attribute X_INTERFACE_INFO of s_axi_bready : signal is "xilinx.com:interface:aximm:1.0 s_axi BREADY";
  attribute X_INTERFACE_INFO of s_axi_araddr : signal is "xilinx.com:interface:aximm:1.0 s_axi ARADDR";
  attribute X_INTERFACE_INFO of s_axi_arprot : signal is "xilinx.com:interface:aximm:1.0 s_axi ARPROT";
  attribute X_INTERFACE_INFO of s_axi_arvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi ARVALID";
  attribute X_INTERFACE_INFO of s_axi_arready : signal is "xilinx.com:interface:aximm:1.0 s_axi ARREADY";
  attribute X_INTERFACE_INFO of s_axi_rdata : signal is "xilinx.com:interface:aximm:1.0 s_axi RDATA";
  attribute X_INTERFACE_INFO of s_axi_rresp : signal is "xilinx.com:interface:aximm:1.0 s_axi RRESP";
  attribute X_INTERFACE_INFO of s_axi_rvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi RVALID";
  attribute X_INTERFACE_INFO of s_axi_rready : signal is "xilinx.com:interface:aximm:1.0 s_axi RREADY";
  attribute X_INTERFACE_PARAMETER of s_axi_awaddr : signal is "XIL_INTERFACENAME s_axi, PROTOCOL AXI4LITE, FREQ_HZ 100000000, ID_WIDTH 0, ADDR_WIDTH 12, DATA_WIDTH 32, READ_WRITE_MODE READ_WRITE, HAS_BURST 0, HAS_LOCK 0, HAS_PROT 1, HAS_CACHE 0, HAS_QOS 0, HAS_REGION 0, HAS_WSTRB 1, HAS_BRESP 1, HAS_RRESP 1, SUPPORTS_NARROW_BURST 0, NUM_READ_OUTSTANDING 1, NUM_WRITE_OUTSTANDING 1, MAX_BURST_LENGTH 1, PHASE 0.0, INSERT_VIP 0";
end entity;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

architecture rtl of gesture_pl_fir_replay is
  signal rst : std_logic;
  constant variant_id_c : std_logic_vector(31 downto 0) :=
    x"47530000" or std_logic_vector(to_unsigned(1*16 + 1*4 + MODEL_ID, 32));
begin
  rst <= not s_axi_aresetn;

  u_core : entity work.gesture_pl_core
    generic map (
      VARIANT_ID  => variant_id_c,
      FILTER_MODE => 1,
      SOURCE_MODE => 1
    )
    port map (
      clk => s_axi_aclk,
      rst => rst,
      s_axi_awaddr => s_axi_awaddr,
      s_axi_awprot => s_axi_awprot,
      s_axi_awvalid => s_axi_awvalid,
      s_axi_awready => s_axi_awready,
      s_axi_wdata => s_axi_wdata,
      s_axi_wstrb => s_axi_wstrb,
      s_axi_wvalid => s_axi_wvalid,
      s_axi_wready => s_axi_wready,
      s_axi_bresp => s_axi_bresp,
      s_axi_bvalid => s_axi_bvalid,
      s_axi_bready => s_axi_bready,
      s_axi_araddr => s_axi_araddr,
      s_axi_arprot => s_axi_arprot,
      s_axi_arvalid => s_axi_arvalid,
      s_axi_arready => s_axi_arready,
      s_axi_rdata => s_axi_rdata,
      s_axi_rresp => s_axi_rresp,
      s_axi_rvalid => s_axi_rvalid,
      s_axi_rready => s_axi_rready,
      ring0_bram_en => ring0_bram_en,
      ring0_bram_we => ring0_bram_we,
      ring0_bram_addr => ring0_bram_addr,
      ring0_bram_din => ring0_bram_din,
      ring1_bram_en => open,
      ring1_bram_we => open,
      ring1_bram_addr => open,
      ring1_bram_din => open,
      clk5 => '0',
      rst5_n => '0',
      miso => '0',
      mosi => open,
      sclk => open,
      cs => open,
      cfg_done_led => open,
      timeout_led => open,
      busy_led => open,
      fir_aresetn => fir_aresetn,
      fir_s_tvalid => fir_s_tvalid,
      fir_s_tready => fir_s_tready,
      fir_s_tdata => fir_s_tdata,
      fir_m_tvalid => fir_m_tvalid,
      fir_m_tready => fir_m_tready,
      fir_m_tdata => fir_m_tdata,
      iir_ap_rst_n => open,
      iir_ap_start => open,
      iir_ap_done => '0',
      iir_ap_idle => '0',
      iir_ap_ready => '0',
      iir_in_tdata => open,
      iir_in_tvalid => open,
      iir_in_tready => '0',
      iir_in_tkeep => open,
      iir_in_tstrb => open,
      iir_in_tlast => open,
      iir_out_tdata => (others => '0'),
      iir_out_tvalid => '0',
      iir_out_tready => open,
      iir_out_tkeep => (others => '0'),
      iir_out_tstrb => (others => '0'),
      iir_out_tlast => "0",
      iir_reset_arm => open,
      iir_warm_start => open,
      iir_framing_error => "0"
    );
end architecture;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

entity gesture_pl_iir_live is
  generic (
    MODEL_ID : integer range 0 to 1 := 0   -- 0 CNN, 1 SNN
  );
  port (
    s_axi_aclk           : in  std_logic;
    s_axi_aresetn        : in  std_logic;
    s_axi_awaddr         : in  std_logic_vector(11 downto 0);
    s_axi_awprot         : in  std_logic_vector(2 downto 0);
    s_axi_awvalid        : in  std_logic;
    s_axi_awready        : out std_logic;
    s_axi_wdata          : in  std_logic_vector(31 downto 0);
    s_axi_wstrb          : in  std_logic_vector(3 downto 0);
    s_axi_wvalid         : in  std_logic;
    s_axi_wready         : out std_logic;
    s_axi_bresp          : out std_logic_vector(1 downto 0);
    s_axi_bvalid         : out std_logic;
    s_axi_bready         : in  std_logic;
    s_axi_araddr         : in  std_logic_vector(11 downto 0);
    s_axi_arprot         : in  std_logic_vector(2 downto 0);
    s_axi_arvalid        : in  std_logic;
    s_axi_arready        : out std_logic;
    s_axi_rdata          : out std_logic_vector(31 downto 0);
    s_axi_rresp          : out std_logic_vector(1 downto 0);
    s_axi_rvalid         : out std_logic;
    s_axi_rready         : in  std_logic;
    ring0_bram_en        : out std_logic;
    ring0_bram_we        : out std_logic_vector(3 downto 0);
    ring0_bram_addr      : out std_logic_vector(31 downto 0);
    ring0_bram_din       : out std_logic_vector(31 downto 0);
    ring1_bram_en        : out std_logic;
    ring1_bram_we        : out std_logic_vector(3 downto 0);
    ring1_bram_addr      : out std_logic_vector(31 downto 0);
    ring1_bram_din       : out std_logic_vector(31 downto 0);
    clk5                 : in  std_logic;
    rst5_n               : in  std_logic;
    miso                 : in  std_logic;
    mosi                 : out std_logic;
    sclk                 : out std_logic;
    cs                   : out std_logic;
    cfg_done             : out std_logic;
    timeout_error        : out std_logic;
    busy                 : out std_logic;
    iir_ap_rst_n         : out std_logic;
    iir_ap_start         : out std_logic;
    iir_ap_done          : in  std_logic;
    iir_ap_idle          : in  std_logic;
    iir_ap_ready         : in  std_logic;
    iir_in_tdata         : out std_logic_vector(15 downto 0);
    iir_in_tvalid        : out std_logic;
    iir_in_tready        : in  std_logic;
    iir_in_tkeep         : out std_logic_vector(1 downto 0);
    iir_in_tstrb         : out std_logic_vector(1 downto 0);
    iir_in_tlast         : out std_logic_vector(0 downto 0);
    iir_out_tdata        : in  std_logic_vector(15 downto 0);
    iir_out_tvalid       : in  std_logic;
    iir_out_tready       : out std_logic;
    iir_out_tkeep        : in  std_logic_vector(1 downto 0);
    iir_out_tstrb        : in  std_logic_vector(1 downto 0);
    iir_out_tlast        : in  std_logic_vector(0 downto 0);
    iir_reset_arm        : out std_logic_vector(0 downto 0);
    iir_warm_start       : out std_logic_vector(0 downto 0);
    iir_framing_error    : in  std_logic_vector(0 downto 0)
  );
  attribute X_INTERFACE_INFO : string;
  attribute X_INTERFACE_PARAMETER : string;
  attribute X_INTERFACE_INFO of s_axi_aclk : signal is "xilinx.com:signal:clock:1.0 s_axi_aclk CLK";
  attribute X_INTERFACE_PARAMETER of s_axi_aclk : signal is "XIL_INTERFACENAME s_axi_aclk, ASSOCIATED_BUSIF s_axi, ASSOCIATED_RESET s_axi_aresetn, FREQ_HZ 100000000, FREQ_TOLERANCE_HZ 0, PHASE 0.0, INSERT_VIP 0";
  attribute X_INTERFACE_INFO of s_axi_aresetn : signal is "xilinx.com:signal:reset:1.0 s_axi_aresetn RST";
  attribute X_INTERFACE_PARAMETER of s_axi_aresetn : signal is "XIL_INTERFACENAME s_axi_aresetn, POLARITY ACTIVE_LOW, INSERT_VIP 0";
  attribute X_INTERFACE_INFO of s_axi_awaddr : signal is "xilinx.com:interface:aximm:1.0 s_axi AWADDR";
  attribute X_INTERFACE_INFO of s_axi_awprot : signal is "xilinx.com:interface:aximm:1.0 s_axi AWPROT";
  attribute X_INTERFACE_INFO of s_axi_awvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi AWVALID";
  attribute X_INTERFACE_INFO of s_axi_awready : signal is "xilinx.com:interface:aximm:1.0 s_axi AWREADY";
  attribute X_INTERFACE_INFO of s_axi_wdata : signal is "xilinx.com:interface:aximm:1.0 s_axi WDATA";
  attribute X_INTERFACE_INFO of s_axi_wstrb : signal is "xilinx.com:interface:aximm:1.0 s_axi WSTRB";
  attribute X_INTERFACE_INFO of s_axi_wvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi WVALID";
  attribute X_INTERFACE_INFO of s_axi_wready : signal is "xilinx.com:interface:aximm:1.0 s_axi WREADY";
  attribute X_INTERFACE_INFO of s_axi_bresp : signal is "xilinx.com:interface:aximm:1.0 s_axi BRESP";
  attribute X_INTERFACE_INFO of s_axi_bvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi BVALID";
  attribute X_INTERFACE_INFO of s_axi_bready : signal is "xilinx.com:interface:aximm:1.0 s_axi BREADY";
  attribute X_INTERFACE_INFO of s_axi_araddr : signal is "xilinx.com:interface:aximm:1.0 s_axi ARADDR";
  attribute X_INTERFACE_INFO of s_axi_arprot : signal is "xilinx.com:interface:aximm:1.0 s_axi ARPROT";
  attribute X_INTERFACE_INFO of s_axi_arvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi ARVALID";
  attribute X_INTERFACE_INFO of s_axi_arready : signal is "xilinx.com:interface:aximm:1.0 s_axi ARREADY";
  attribute X_INTERFACE_INFO of s_axi_rdata : signal is "xilinx.com:interface:aximm:1.0 s_axi RDATA";
  attribute X_INTERFACE_INFO of s_axi_rresp : signal is "xilinx.com:interface:aximm:1.0 s_axi RRESP";
  attribute X_INTERFACE_INFO of s_axi_rvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi RVALID";
  attribute X_INTERFACE_INFO of s_axi_rready : signal is "xilinx.com:interface:aximm:1.0 s_axi RREADY";
  attribute X_INTERFACE_PARAMETER of s_axi_awaddr : signal is "XIL_INTERFACENAME s_axi, PROTOCOL AXI4LITE, FREQ_HZ 100000000, ID_WIDTH 0, ADDR_WIDTH 12, DATA_WIDTH 32, READ_WRITE_MODE READ_WRITE, HAS_BURST 0, HAS_LOCK 0, HAS_PROT 1, HAS_CACHE 0, HAS_QOS 0, HAS_REGION 0, HAS_WSTRB 1, HAS_BRESP 1, HAS_RRESP 1, SUPPORTS_NARROW_BURST 0, NUM_READ_OUTSTANDING 1, NUM_WRITE_OUTSTANDING 1, MAX_BURST_LENGTH 1, PHASE 0.0, INSERT_VIP 0";
end entity;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

architecture rtl of gesture_pl_iir_live is
  signal rst : std_logic;
  constant variant_id_c : std_logic_vector(31 downto 0) :=
    x"47530000" or std_logic_vector(to_unsigned(0*16 + 2*4 + MODEL_ID, 32));
begin
  rst <= not s_axi_aresetn;

  u_core : entity work.gesture_pl_core
    generic map (
      VARIANT_ID  => variant_id_c,
      FILTER_MODE => 2,
      SOURCE_MODE => 0
    )
    port map (
      clk => s_axi_aclk,
      rst => rst,
      s_axi_awaddr => s_axi_awaddr,
      s_axi_awprot => s_axi_awprot,
      s_axi_awvalid => s_axi_awvalid,
      s_axi_awready => s_axi_awready,
      s_axi_wdata => s_axi_wdata,
      s_axi_wstrb => s_axi_wstrb,
      s_axi_wvalid => s_axi_wvalid,
      s_axi_wready => s_axi_wready,
      s_axi_bresp => s_axi_bresp,
      s_axi_bvalid => s_axi_bvalid,
      s_axi_bready => s_axi_bready,
      s_axi_araddr => s_axi_araddr,
      s_axi_arprot => s_axi_arprot,
      s_axi_arvalid => s_axi_arvalid,
      s_axi_arready => s_axi_arready,
      s_axi_rdata => s_axi_rdata,
      s_axi_rresp => s_axi_rresp,
      s_axi_rvalid => s_axi_rvalid,
      s_axi_rready => s_axi_rready,
      ring0_bram_en => ring0_bram_en,
      ring0_bram_we => ring0_bram_we,
      ring0_bram_addr => ring0_bram_addr,
      ring0_bram_din => ring0_bram_din,
      ring1_bram_en => ring1_bram_en,
      ring1_bram_we => ring1_bram_we,
      ring1_bram_addr => ring1_bram_addr,
      ring1_bram_din => ring1_bram_din,
      clk5 => clk5,
      rst5_n => rst5_n,
      miso => miso,
      mosi => mosi,
      sclk => sclk,
      cs => cs,
      cfg_done_led => cfg_done,
      timeout_led => timeout_error,
      busy_led => busy,
      fir_aresetn => open,
      fir_s_tvalid => open,
      fir_s_tready => '0',
      fir_s_tdata => open,
      fir_m_tvalid => '0',
      fir_m_tready => open,
      fir_m_tdata => (others => '0'),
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
      iir_framing_error => iir_framing_error
    );
end architecture;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

entity gesture_pl_iir_replay is
  generic (
    MODEL_ID : integer range 0 to 1 := 0   -- 0 CNN, 1 SNN
  );
  port (
    s_axi_aclk           : in  std_logic;
    s_axi_aresetn        : in  std_logic;
    s_axi_awaddr         : in  std_logic_vector(11 downto 0);
    s_axi_awprot         : in  std_logic_vector(2 downto 0);
    s_axi_awvalid        : in  std_logic;
    s_axi_awready        : out std_logic;
    s_axi_wdata          : in  std_logic_vector(31 downto 0);
    s_axi_wstrb          : in  std_logic_vector(3 downto 0);
    s_axi_wvalid         : in  std_logic;
    s_axi_wready         : out std_logic;
    s_axi_bresp          : out std_logic_vector(1 downto 0);
    s_axi_bvalid         : out std_logic;
    s_axi_bready         : in  std_logic;
    s_axi_araddr         : in  std_logic_vector(11 downto 0);
    s_axi_arprot         : in  std_logic_vector(2 downto 0);
    s_axi_arvalid        : in  std_logic;
    s_axi_arready        : out std_logic;
    s_axi_rdata          : out std_logic_vector(31 downto 0);
    s_axi_rresp          : out std_logic_vector(1 downto 0);
    s_axi_rvalid         : out std_logic;
    s_axi_rready         : in  std_logic;
    ring0_bram_en        : out std_logic;
    ring0_bram_we        : out std_logic_vector(3 downto 0);
    ring0_bram_addr      : out std_logic_vector(31 downto 0);
    ring0_bram_din       : out std_logic_vector(31 downto 0);
    iir_ap_rst_n         : out std_logic;
    iir_ap_start         : out std_logic;
    iir_ap_done          : in  std_logic;
    iir_ap_idle          : in  std_logic;
    iir_ap_ready         : in  std_logic;
    iir_in_tdata         : out std_logic_vector(15 downto 0);
    iir_in_tvalid        : out std_logic;
    iir_in_tready        : in  std_logic;
    iir_in_tkeep         : out std_logic_vector(1 downto 0);
    iir_in_tstrb         : out std_logic_vector(1 downto 0);
    iir_in_tlast         : out std_logic_vector(0 downto 0);
    iir_out_tdata        : in  std_logic_vector(15 downto 0);
    iir_out_tvalid       : in  std_logic;
    iir_out_tready       : out std_logic;
    iir_out_tkeep        : in  std_logic_vector(1 downto 0);
    iir_out_tstrb        : in  std_logic_vector(1 downto 0);
    iir_out_tlast        : in  std_logic_vector(0 downto 0);
    iir_reset_arm        : out std_logic_vector(0 downto 0);
    iir_warm_start       : out std_logic_vector(0 downto 0);
    iir_framing_error    : in  std_logic_vector(0 downto 0)
  );
  attribute X_INTERFACE_INFO : string;
  attribute X_INTERFACE_PARAMETER : string;
  attribute X_INTERFACE_INFO of s_axi_aclk : signal is "xilinx.com:signal:clock:1.0 s_axi_aclk CLK";
  attribute X_INTERFACE_PARAMETER of s_axi_aclk : signal is "XIL_INTERFACENAME s_axi_aclk, ASSOCIATED_BUSIF s_axi, ASSOCIATED_RESET s_axi_aresetn, FREQ_HZ 100000000, FREQ_TOLERANCE_HZ 0, PHASE 0.0, INSERT_VIP 0";
  attribute X_INTERFACE_INFO of s_axi_aresetn : signal is "xilinx.com:signal:reset:1.0 s_axi_aresetn RST";
  attribute X_INTERFACE_PARAMETER of s_axi_aresetn : signal is "XIL_INTERFACENAME s_axi_aresetn, POLARITY ACTIVE_LOW, INSERT_VIP 0";
  attribute X_INTERFACE_INFO of s_axi_awaddr : signal is "xilinx.com:interface:aximm:1.0 s_axi AWADDR";
  attribute X_INTERFACE_INFO of s_axi_awprot : signal is "xilinx.com:interface:aximm:1.0 s_axi AWPROT";
  attribute X_INTERFACE_INFO of s_axi_awvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi AWVALID";
  attribute X_INTERFACE_INFO of s_axi_awready : signal is "xilinx.com:interface:aximm:1.0 s_axi AWREADY";
  attribute X_INTERFACE_INFO of s_axi_wdata : signal is "xilinx.com:interface:aximm:1.0 s_axi WDATA";
  attribute X_INTERFACE_INFO of s_axi_wstrb : signal is "xilinx.com:interface:aximm:1.0 s_axi WSTRB";
  attribute X_INTERFACE_INFO of s_axi_wvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi WVALID";
  attribute X_INTERFACE_INFO of s_axi_wready : signal is "xilinx.com:interface:aximm:1.0 s_axi WREADY";
  attribute X_INTERFACE_INFO of s_axi_bresp : signal is "xilinx.com:interface:aximm:1.0 s_axi BRESP";
  attribute X_INTERFACE_INFO of s_axi_bvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi BVALID";
  attribute X_INTERFACE_INFO of s_axi_bready : signal is "xilinx.com:interface:aximm:1.0 s_axi BREADY";
  attribute X_INTERFACE_INFO of s_axi_araddr : signal is "xilinx.com:interface:aximm:1.0 s_axi ARADDR";
  attribute X_INTERFACE_INFO of s_axi_arprot : signal is "xilinx.com:interface:aximm:1.0 s_axi ARPROT";
  attribute X_INTERFACE_INFO of s_axi_arvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi ARVALID";
  attribute X_INTERFACE_INFO of s_axi_arready : signal is "xilinx.com:interface:aximm:1.0 s_axi ARREADY";
  attribute X_INTERFACE_INFO of s_axi_rdata : signal is "xilinx.com:interface:aximm:1.0 s_axi RDATA";
  attribute X_INTERFACE_INFO of s_axi_rresp : signal is "xilinx.com:interface:aximm:1.0 s_axi RRESP";
  attribute X_INTERFACE_INFO of s_axi_rvalid : signal is "xilinx.com:interface:aximm:1.0 s_axi RVALID";
  attribute X_INTERFACE_INFO of s_axi_rready : signal is "xilinx.com:interface:aximm:1.0 s_axi RREADY";
  attribute X_INTERFACE_PARAMETER of s_axi_awaddr : signal is "XIL_INTERFACENAME s_axi, PROTOCOL AXI4LITE, FREQ_HZ 100000000, ID_WIDTH 0, ADDR_WIDTH 12, DATA_WIDTH 32, READ_WRITE_MODE READ_WRITE, HAS_BURST 0, HAS_LOCK 0, HAS_PROT 1, HAS_CACHE 0, HAS_QOS 0, HAS_REGION 0, HAS_WSTRB 1, HAS_BRESP 1, HAS_RRESP 1, SUPPORTS_NARROW_BURST 0, NUM_READ_OUTSTANDING 1, NUM_WRITE_OUTSTANDING 1, MAX_BURST_LENGTH 1, PHASE 0.0, INSERT_VIP 0";
end entity;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

architecture rtl of gesture_pl_iir_replay is
  signal rst : std_logic;
  constant variant_id_c : std_logic_vector(31 downto 0) :=
    x"47530000" or std_logic_vector(to_unsigned(1*16 + 2*4 + MODEL_ID, 32));
begin
  rst <= not s_axi_aresetn;

  u_core : entity work.gesture_pl_core
    generic map (
      VARIANT_ID  => variant_id_c,
      FILTER_MODE => 2,
      SOURCE_MODE => 1
    )
    port map (
      clk => s_axi_aclk,
      rst => rst,
      s_axi_awaddr => s_axi_awaddr,
      s_axi_awprot => s_axi_awprot,
      s_axi_awvalid => s_axi_awvalid,
      s_axi_awready => s_axi_awready,
      s_axi_wdata => s_axi_wdata,
      s_axi_wstrb => s_axi_wstrb,
      s_axi_wvalid => s_axi_wvalid,
      s_axi_wready => s_axi_wready,
      s_axi_bresp => s_axi_bresp,
      s_axi_bvalid => s_axi_bvalid,
      s_axi_bready => s_axi_bready,
      s_axi_araddr => s_axi_araddr,
      s_axi_arprot => s_axi_arprot,
      s_axi_arvalid => s_axi_arvalid,
      s_axi_arready => s_axi_arready,
      s_axi_rdata => s_axi_rdata,
      s_axi_rresp => s_axi_rresp,
      s_axi_rvalid => s_axi_rvalid,
      s_axi_rready => s_axi_rready,
      ring0_bram_en => ring0_bram_en,
      ring0_bram_we => ring0_bram_we,
      ring0_bram_addr => ring0_bram_addr,
      ring0_bram_din => ring0_bram_din,
      ring1_bram_en => open,
      ring1_bram_we => open,
      ring1_bram_addr => open,
      ring1_bram_din => open,
      clk5 => '0',
      rst5_n => '0',
      miso => '0',
      mosi => open,
      sclk => open,
      cs => open,
      cfg_done_led => open,
      timeout_led => open,
      busy_led => open,
      fir_aresetn => open,
      fir_s_tvalid => open,
      fir_s_tready => '0',
      fir_s_tdata => open,
      fir_m_tvalid => '0',
      fir_m_tready => open,
      fir_m_tdata => (others => '0'),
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
      iir_framing_error => iir_framing_error
    );
end architecture;
