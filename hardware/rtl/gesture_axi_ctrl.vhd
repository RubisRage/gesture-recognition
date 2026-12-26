library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

entity gesture_axi_ctrl is
  port (
    clk : in std_logic;
    rst : in std_logic;                     -- active high, synchronous

    s_axi_awaddr  : in  std_logic_vector(7 downto 0);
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
    s_axi_araddr  : in  std_logic_vector(7 downto 0);
    s_axi_arprot  : in  std_logic_vector(2 downto 0);
    s_axi_arvalid : in  std_logic;
    s_axi_arready : out std_logic;
    s_axi_rdata   : out std_logic_vector(31 downto 0);
    s_axi_rresp   : out std_logic_vector(1 downto 0);
    s_axi_rvalid  : out std_logic;
    s_axi_rready  : in  std_logic;

    variant_id            : in  std_logic_vector(31 downto 0);
    status                : in  std_logic_vector(15 downto 0);
    src_count             : in  std_logic_vector(31 downto 0);
    src_drop_count        : in  std_logic_vector(31 downto 0);
    filter_busy_cycles    : in  std_logic_vector(31 downto 0);
    filter_last_latency   : in  std_logic_vector(31 downto 0);
    filter_out_count      : in  std_logic_vector(31 downto 0);
    filter_err_count      : in  std_logic_vector(31 downto 0);
    ring0_write_count     : in  std_logic_vector(31 downto 0);
    ring1_write_count     : in  std_logic_vector(31 downto 0);
    ring0_wrap_count      : in  std_logic_vector(31 downto 0);
    ring1_wrap_count      : in  std_logic_vector(31 downto 0);

    ctrl_src_en           : out std_logic;
    ctrl_filter_en        : out std_logic;
    ctrl_filter_warm      : out std_logic;
    ctrl_ring_stall       : out std_logic;
    ctrl_filter_reset     : out std_logic;
    ctrl_datapath_reset   : out std_logic;
    mbox_push             : out std_logic;
    mbox_w0               : out std_logic_vector(31 downto 0);
    mbox_w1               : out std_logic_vector(31 downto 0);
    mbox_w2               : out std_logic_vector(31 downto 0);
    debug_cfg             : out std_logic_vector(1 downto 0);
    status_clear          : out std_logic;
    scratch_out           : out std_logic_vector(31 downto 0)
  );
end entity;

architecture rtl of gesture_axi_ctrl is
  signal aw_pending : std_logic := '0';
  signal w_pending  : std_logic := '0';
  signal awaddr_r   : std_logic_vector(7 downto 0) := (others => '0');
  signal wdata_r    : std_logic_vector(31 downto 0) := (others => '0');
  signal wstrb_r    : std_logic_vector(3 downto 0) := (others => '0');
  signal bvalid_r   : std_logic := '0';
  signal ar_pending : std_logic := '0';
  signal araddr_r   : std_logic_vector(7 downto 0) := (others => '0');
  signal rvalid_r   : std_logic := '0';
  signal rdata_r    : std_logic_vector(31 downto 0) := (others => '0');

  signal src_en_r      : std_logic := '0';
  signal filter_en_r   : std_logic := '0';
  signal filter_warm_r : std_logic := '0';
  signal ring_stall_r  : std_logic := '0';
  signal filter_reset_pulse : std_logic := '0';
  signal datapath_reset_pulse : std_logic := '0';
  signal mbox_push_pulse : std_logic := '0';
  signal status_clear_pulse : std_logic := '0';
  signal mbox_w0_r : std_logic_vector(31 downto 0) := (others => '0');
  signal mbox_w1_r : std_logic_vector(31 downto 0) := (others => '0');
  signal mbox_w2_r : std_logic_vector(31 downto 0) := (others => '0');
  signal debug_cfg_r : std_logic_vector(1 downto 0) := (others => '0');
  signal scratch_r : std_logic_vector(31 downto 0) := (others => '0');

  signal ctrl_word : std_logic_vector(31 downto 0);
  signal awready_i : std_logic;
  signal wready_i  : std_logic;
  signal arready_i : std_logic;

begin
  awready_i <= (not aw_pending) and (not bvalid_r) and (not rst);
  wready_i  <= (not w_pending)  and (not bvalid_r) and (not rst);
  arready_i <= (not ar_pending) and (not rvalid_r) and (not rst);
  s_axi_awready <= awready_i;
  s_axi_wready  <= wready_i;
  s_axi_arready <= arready_i;
  s_axi_bresp   <= "00";
  s_axi_bvalid  <= bvalid_r;
  s_axi_rresp   <= "00";
  s_axi_rvalid  <= rvalid_r;
  s_axi_rdata   <= rdata_r;

  ctrl_word <= (31 downto 6 => '0') & ring_stall_r & '0' & '0' &
               filter_warm_r & filter_en_r & src_en_r;

  ctrl_src_en         <= src_en_r;
  ctrl_filter_en      <= filter_en_r;
  ctrl_filter_warm    <= filter_warm_r;
  ctrl_ring_stall     <= ring_stall_r;
  ctrl_filter_reset   <= filter_reset_pulse;
  ctrl_datapath_reset <= datapath_reset_pulse;
  mbox_push           <= mbox_push_pulse;
  mbox_w0             <= mbox_w0_r;
  mbox_w1             <= mbox_w1_r;
  mbox_w2             <= mbox_w2_r;
  debug_cfg           <= debug_cfg_r;
  status_clear        <= status_clear_pulse;
  scratch_out         <= scratch_r;

  process(clk)
    variable rv : std_logic_vector(31 downto 0);
  begin
    if rising_edge(clk) then
      if rst = '1' then
        aw_pending <= '0';
        w_pending  <= '0';
        awaddr_r   <= (others => '0');
        wdata_r    <= (others => '0');
        wstrb_r    <= (others => '0');
        bvalid_r   <= '0';
        ar_pending <= '0';
        araddr_r   <= (others => '0');
        rvalid_r   <= '0';
        rdata_r    <= (others => '0');
        src_en_r   <= '0';
        filter_en_r <= '0';
        filter_warm_r <= '0';
        ring_stall_r <= '0';
        filter_reset_pulse <= '0';
        datapath_reset_pulse <= '0';
        mbox_push_pulse <= '0';
        status_clear_pulse <= '0';
        mbox_w0_r <= (others => '0');
        mbox_w1_r <= (others => '0');
        mbox_w2_r <= (others => '0');
        debug_cfg_r <= (others => '0');
        scratch_r <= (others => '0');
      else
        filter_reset_pulse <= '0';
        datapath_reset_pulse <= '0';
        mbox_push_pulse <= '0';
        status_clear_pulse <= '0';

        -- Write channel capture
        if s_axi_awvalid = '1' and awready_i = '1' then
          awaddr_r <= s_axi_awaddr;
          aw_pending <= '1';
        end if;
        if s_axi_wvalid = '1' and wready_i = '1' then
          wdata_r <= s_axi_wdata;
          wstrb_r <= s_axi_wstrb;
          w_pending <= '1';
        end if;

        -- Perform write when both captured
        if aw_pending = '1' and w_pending = '1' and bvalid_r = '0' then
          case awaddr_r(7 downto 2) is
            when "000001" =>  -- 0x04 CTRL
              if wstrb_r(0) = '1' then
                src_en_r <= wdata_r(0);
                filter_en_r <= wdata_r(1);
                filter_warm_r <= wdata_r(2);
                ring_stall_r <= wdata_r(5);
                if wdata_r(3) = '1' then
                  filter_reset_pulse <= '1';
                end if;
                if wdata_r(4) = '1' then
                  datapath_reset_pulse <= '1';
                end if;
              end if;
            when "000011" =>  -- 0x0C STATUS_CLEAR (write-only)
              status_clear_pulse <= '1';
            when "000100" =>  -- 0x10 MBOX_W0
              mbox_w0_r <= apply_wstrb(mbox_w0_r, wdata_r, wstrb_r);
            when "000101" =>  -- 0x14 MBOX_W1
              mbox_w1_r <= apply_wstrb(mbox_w1_r, wdata_r, wstrb_r);
            when "000110" =>  -- 0x18 MBOX_W2
              mbox_w2_r <= apply_wstrb(mbox_w2_r, wdata_r, wstrb_r);
            when "000111" =>  -- 0x1C MBOX_PUSH
              if wstrb_r(0) = '1' and wdata_r(0) = '1' then
                mbox_push_pulse <= '1';
              elsif wstrb_r(0) = '1' then
                -- any write to MBOX_PUSH is accepted as a push; typical write is 1
                mbox_push_pulse <= '1';
              end if;
            when "010010" =>  -- 0x48 DEBUG_CFG
              if wstrb_r(0) = '1' then
                debug_cfg_r <= wdata_r(1 downto 0);
              end if;
            when "010011" =>  -- 0x4C SCRATCH
              scratch_r <= apply_wstrb(scratch_r, wdata_r, wstrb_r);
            when others =>
              null;
          end case;
          aw_pending <= '0';
          w_pending  <= '0';
          bvalid_r   <= '1';
        elsif bvalid_r = '1' and s_axi_bready = '1' then
          bvalid_r <= '0';
        end if;

        -- Read channel
        if s_axi_arvalid = '1' and arready_i = '1' then
          araddr_r <= s_axi_araddr;
          ar_pending <= '1';
        end if;
        if ar_pending = '1' and rvalid_r = '0' then
          rv := (others => '0');
          case araddr_r(7 downto 2) is
            when "000000" => rv := variant_id;
            when "000001" => rv := ctrl_word;
            when "000010" => rv := (31 downto 16 => '0') & status;
            when "000100" => rv := mbox_w0_r;
            when "000101" => rv := mbox_w1_r;
            when "000110" => rv := mbox_w2_r;
            when "001000" => rv := src_count;
            when "001001" => rv := src_drop_count;
            when "001010" => rv := filter_busy_cycles;
            when "001011" => rv := filter_last_latency;
            when "001100" => rv := filter_out_count;
            when "001101" => rv := filter_err_count;
            when "001110" => rv := ring0_write_count;
            when "001111" => rv := ring1_write_count;
            when "010000" => rv := ring0_wrap_count;
            when "010001" => rv := ring1_wrap_count;
            when "010010" => rv := (31 downto 2 => '0') & debug_cfg_r;
            when "010011" => rv := scratch_r;
            when others => rv := (others => '0');
          end case;
          rdata_r <= rv;
          rvalid_r <= '1';
          ar_pending <= '0';
        elsif rvalid_r = '1' and s_axi_rready = '1' then
          rvalid_r <= '0';
        end if;
      end if;
    end if;
  end process;
end architecture;
