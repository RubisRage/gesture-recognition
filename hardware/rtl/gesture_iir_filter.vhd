library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

-- Boundary controller around the HLS iir_filter core.
-- First invocation after reset drives reset_arm=1 and warm_start=warm.
-- Only real sample frames are forwarded.  framing_error is sampled at ap_done;
-- malformed frames return a six-beat zero frame from the HLS core and are
-- counted/sticky in the core.  DEBUG_CFG[1:0] injects malformed input frames:
-- 1 = short (TLAST on beat 4), 2 = long (8 beats, TLAST on beat 8).
entity gesture_iir_filter is
  port (
    clk                : in  std_logic;
    rst                : in  std_logic;              -- active high, synchronous
    enable             : in  std_logic;
    warm               : in  std_logic;
    debug_cfg          : in  std_logic_vector(1 downto 0);

    in_valid           : in  std_logic;
    in_ready           : out std_logic;
    in_sample          : in  sample_t;

    out_valid          : out std_logic;
    out_ready          : in  std_logic;
    out_sample         : out sample_t;

    iir_ap_rst_n       : out std_logic;
    iir_ap_start       : out std_logic;
    iir_ap_done        : in  std_logic;
    iir_ap_idle        : in  std_logic;
    iir_ap_ready       : in  std_logic;
    iir_in_tdata       : out std_logic_vector(15 downto 0);
    iir_in_tvalid      : out std_logic;
    iir_in_tready      : in  std_logic;
    iir_in_tkeep       : out std_logic_vector(1 downto 0);
    iir_in_tstrb       : out std_logic_vector(1 downto 0);
    iir_in_tlast       : out std_logic_vector(0 downto 0);
    iir_out_tdata      : in  std_logic_vector(15 downto 0);
    iir_out_tvalid     : in  std_logic;
    iir_out_tready     : out std_logic;
    iir_out_tkeep      : in  std_logic_vector(1 downto 0);
    iir_out_tstrb      : in  std_logic_vector(1 downto 0);
    iir_out_tlast      : in  std_logic_vector(0 downto 0);
    iir_reset_arm      : out std_logic_vector(0 downto 0);
    iir_warm_start     : out std_logic_vector(0 downto 0);
    iir_framing_error  : in  std_logic_vector(0 downto 0);

    busy               : out std_logic;
    warm_done          : out std_logic;
    err_pulse          : out std_logic;
    busy_cycles        : out std_logic_vector(31 downto 0);
    last_latency       : out std_logic_vector(31 downto 0);
    out_count          : out std_logic_vector(31 downto 0);
    err_count          : out std_logic_vector(31 downto 0)
  );
end entity;

architecture rtl of gesture_iir_filter is
  type state_t is (S_IP_RESET, S_IDLE, S_RUN, S_OUT);
  signal state : state_t := S_IP_RESET;

  signal ip_reset_cnt : integer range 0 to 15 := 0;

  signal sample_r : sample_t := (others => '0');
  signal seq_r : std_logic_vector(31 downto 0) := (others => '0');
  signal result96_r : std_logic_vector(95 downto 0) := (others => '0');
  signal out_sample_r : sample_t := (others => '0');

  signal started_r : std_logic := '0';
  signal first_job_r : std_logic := '0';
  signal warm_done_r : std_logic := '0';

  signal debug_mode_r : integer range 0 to 2 := 0;
  signal total_beats_r : integer range 4 to 8 := 6;
  signal last_idx_r : integer range 3 to 7 := 5;
  signal beat_idx : integer range 0 to 7 := 0;
  signal input_done : std_logic := '0';
  signal done_seen : std_logic := '0';
  signal out_frame_done : std_logic := '0';
  signal out_ch : integer range 0 to 5 := 0;

  signal ap_start_r : std_logic := '0';
  signal reset_arm_r : std_logic := '0';
  signal warm_start_r : std_logic := '0';

  signal out_valid_r : std_logic := '0';
  signal busy_r : std_logic := '0';
  signal err_pulse_r : std_logic := '0';
  signal run_cycles_r : unsigned(31 downto 0) := (others => '0');

  signal busy_cycles_r : unsigned(31 downto 0) := (others => '0');
  signal last_latency_r : unsigned(31 downto 0) := (others => '0');
  signal out_count_r : unsigned(31 downto 0) := (others => '0');
  signal err_count_r : unsigned(31 downto 0) := (others => '0');

  signal frame_err_now : std_logic;
begin
  in_ready <= '1' when (state = S_IDLE and enable = '1' and rst = '0' and iir_ap_idle = '1') else '0';
  iir_ap_rst_n <= '0' when (state = S_IP_RESET or enable = '0' or rst = '1') else '1';

  iir_ap_start <= ap_start_r;
  iir_reset_arm <= "1" when reset_arm_r = '1' else "0";
  iir_warm_start <= "1" when warm_start_r = '1' else "0";

  iir_in_tvalid <= '1' when (state = S_RUN and input_done = '0') else '0';
  iir_in_tdata <= get_ch(sample_r, beat_idx) when beat_idx < 6 else (others => '0');
  iir_in_tkeep <= "11";
  iir_in_tstrb <= "11";
  iir_in_tlast <= "1" when beat_idx = last_idx_r else "0";

  iir_out_tready <= '1' when state = S_RUN else '0';

  out_valid <= out_valid_r;
  out_sample <= out_sample_r;
  busy <= busy_r;
  warm_done <= warm_done_r;
  err_pulse <= err_pulse_r;

  busy_cycles  <= std_logic_vector(busy_cycles_r);
  last_latency <= std_logic_vector(last_latency_r);
  out_count    <= std_logic_vector(out_count_r);
  err_count    <= std_logic_vector(err_count_r);

  frame_err_now <= '1' when iir_framing_error(0) = '1' else '0';

  process(clk)
  begin
    if rising_edge(clk) then
      if rst = '1' then
        state <= S_IP_RESET;
        ip_reset_cnt <= 0;
        sample_r <= (others => '0');
        seq_r <= (others => '0');
        result96_r <= (others => '0');
        out_sample_r <= (others => '0');
        started_r <= '0';
        first_job_r <= '0';
        warm_done_r <= '0';
        debug_mode_r <= 0;
        total_beats_r <= 6;
        last_idx_r <= 5;
        beat_idx <= 0;
        input_done <= '0';
        done_seen <= '0';
        out_frame_done <= '0';
        out_ch <= 0;
        ap_start_r <= '0';
        reset_arm_r <= '0';
        warm_start_r <= '0';
        out_valid_r <= '0';
        busy_r <= '0';
        err_pulse_r <= '0';
        run_cycles_r <= (others => '0');
        busy_cycles_r <= (others => '0');
        last_latency_r <= (others => '0');
        out_count_r <= (others => '0');
        err_count_r <= (others => '0');
      elsif enable = '0' then
        state <= S_IP_RESET;
        ip_reset_cnt <= 0;
        started_r <= '0';
        first_job_r <= '0';
        warm_done_r <= '0';
        input_done <= '0';
        done_seen <= '0';
        out_frame_done <= '0';
        ap_start_r <= '0';
        reset_arm_r <= '0';
        warm_start_r <= '0';
        out_valid_r <= '0';
        busy_r <= '0';
        err_pulse_r <= '0';
      else
        err_pulse_r <= '0';
        if busy_r = '1' then
          busy_cycles_r <= busy_cycles_r + 1;
        end if;

        case state is
          when S_IP_RESET =>
            out_valid_r <= '0';
            busy_r <= '0';
            ap_start_r <= '0';
            if ip_reset_cnt = 5 then
              state <= S_IDLE;
              ip_reset_cnt <= 0;
            else
              ip_reset_cnt <= ip_reset_cnt + 1;
            end if;

          when S_IDLE =>
            out_valid_r <= '0';
            busy_r <= '0';
            ap_start_r <= '0';
            if in_valid = '1' and in_ready = '1' then
              sample_r <= in_sample;
              seq_r <= in_sample(127 downto 96);
              first_job_r <= not started_r;
              if started_r = '0' then
                reset_arm_r <= '1';
                warm_start_r <= warm;
              else
                reset_arm_r <= '0';
                warm_start_r <= '0';
              end if;
              started_r <= '1';

              if debug_cfg = "01" then
                debug_mode_r <= 1;
                total_beats_r <= 4;
                last_idx_r <= 3;
              elsif debug_cfg = "10" then
                debug_mode_r <= 2;
                total_beats_r <= 8;
                last_idx_r <= 7;
              else
                debug_mode_r <= 0;
                total_beats_r <= 6;
                last_idx_r <= 5;
              end if;

              beat_idx <= 0;
              input_done <= '0';
              done_seen <= '0';
              out_frame_done <= '0';
              out_ch <= 0;
              result96_r <= (others => '0');
              run_cycles_r <= (others => '0');
              ap_start_r <= '1';
              busy_r <= '1';
              state <= S_RUN;
            end if;

          when S_RUN =>
            busy_r <= '1';
            ap_start_r <= '0';
            if run_cycles_r /= x"FFFFFFFF" then
              run_cycles_r <= run_cycles_r + 1;
            end if;

            -- Input stream beats
            if input_done = '0' and iir_in_tready = '1' then
              if beat_idx = last_idx_r then
                input_done <= '1';
              else
                beat_idx <= beat_idx + 1;
              end if;
            end if;

            -- Output stream collection (concurrent with input)
            if iir_out_tvalid = '1' and iir_out_tready = '1' then
              result96_r(out_ch*16 + 15 downto out_ch*16) <= iir_out_tdata;
              if out_ch = 5 then
                out_frame_done <= '1';
              else
                out_ch <= out_ch + 1;
              end if;
            end if;

            -- Completion and framing error capture
            if iir_ap_done = '1' and done_seen = '0' then
              done_seen <= '1';
              if frame_err_now = '1' then
                err_count_r <= err_count_r + 1;
                err_pulse_r <= '1';
              end if;
            end if;

            if done_seen = '1' and out_frame_done = '1' then
              out_sample_r <= seq_r & result96_r;
              out_valid_r <= '1';
              last_latency_r <= run_cycles_r + 1;
              out_count_r <= out_count_r + 1;
              if first_job_r = '1' then
                warm_done_r <= '1';
                first_job_r <= '0';
              end if;
              state <= S_OUT;
            end if;

          when S_OUT =>
            busy_r <= '1';
            out_valid_r <= '1';
            ap_start_r <= '0';
            if out_ready = '1' then
              out_valid_r <= '0';
              busy_r <= '0';
              state <= S_IDLE;
            end if;

          when others =>
            state <= S_IP_RESET;
        end case;
      end if;
    end if;
  end process;
end architecture;
