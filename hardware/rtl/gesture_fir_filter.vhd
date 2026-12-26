library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

-- Boundary controller around the FIR Compiler v7.2 (single-rate, 6 channels,
-- 16-bit data, Q1.15 coefficients, 17-bit signed output).
-- First sample after reset is preceded by 54 copies (324 beats) when warm=1;
-- the first 54 output frames are discarded.  Only the real result frame is
-- forwarded.  All transfers are handshake driven because the IP accepts
-- roughly one beat per 28 clocks.
entity gesture_fir_filter is
  port (
    clk             : in  std_logic;
    rst             : in  std_logic;                 -- active high, synchronous
    enable          : in  std_logic;
    warm            : in  std_logic;

    in_valid        : in  std_logic;
    in_ready        : out std_logic;
    in_sample       : in  sample_t;

    out_valid       : out std_logic;
    out_ready       : in  std_logic;
    out_sample      : out sample_t;

    fir_aresetn     : out std_logic;
    fir_s_tvalid    : out std_logic;
    fir_s_tready    : in  std_logic;
    fir_s_tdata     : out std_logic_vector(15 downto 0);
    fir_m_tvalid    : in  std_logic;
    fir_m_tready    : out std_logic;
    fir_m_tdata     : in  std_logic_vector(23 downto 0);

    busy            : out std_logic;
    warm_done       : out std_logic;
    err_pulse       : out std_logic;
    busy_cycles     : out std_logic_vector(31 downto 0);
    last_latency    : out std_logic_vector(31 downto 0);
    out_count       : out std_logic_vector(31 downto 0);
    err_count       : out std_logic_vector(31 downto 0)
  );
end entity;

architecture rtl of gesture_fir_filter is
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
  signal preload_zero : std_logic := '0';

  signal frames_to_send : integer range 1 to 55 := 1;
  signal frame_idx : integer range 0 to 54 := 0;
  signal in_ch : integer range 0 to 5 := 0;
  signal send_done : std_logic := '0';
  signal discard_remaining : integer range 0 to 1023 := 0;
  signal out_ch : integer range 0 to 5 := 0;
  signal collect_done : std_logic := '0';

  signal out_valid_r : std_logic := '0';
  signal busy_r : std_logic := '0';
  signal run_cycles_r : unsigned(31 downto 0) := (others => '0');

  signal busy_cycles_r : unsigned(31 downto 0) := (others => '0');
  signal last_latency_r : unsigned(31 downto 0) := (others => '0');
  signal out_count_r : unsigned(31 downto 0) := (others => '0');
  signal err_count_r : unsigned(31 downto 0) := (others => '0');
begin
  in_ready <= '1' when (state = S_IDLE and enable = '1' and rst = '0') else '0';
  fir_aresetn <= '0' when (state = S_IP_RESET or enable = '0' or rst = '1') else '1';

  fir_s_tvalid <= '1' when (state = S_RUN and send_done = '0') else '0';
  -- Cold first job flushes the FIR Compiler delay line with 54 zero frames
  -- (aresetn does not clear the IP data memory); warm sends 54 copies of the
  -- first sample.  The real frame is always the last of the 55 frames.
  fir_s_tdata  <= (others => '0')
                  when (preload_zero = '1' and frame_idx < frames_to_send - 1)
                  else get_ch(sample_r, in_ch);
  fir_m_tready <= '1' when state = S_RUN else '0';

  out_valid <= out_valid_r;
  out_sample <= out_sample_r;
  busy <= busy_r;
  warm_done <= warm_done_r;
  err_pulse <= '0';

  busy_cycles  <= std_logic_vector(busy_cycles_r);
  last_latency <= std_logic_vector(last_latency_r);
  out_count    <= std_logic_vector(out_count_r);
  err_count    <= std_logic_vector(err_count_r);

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
        preload_zero <= '0';
        frames_to_send <= 1;
        frame_idx <= 0;
        in_ch <= 0;
        send_done <= '0';
        discard_remaining <= 0;
        out_ch <= 0;
        collect_done <= '0';
        out_valid_r <= '0';
        busy_r <= '0';
        run_cycles_r <= (others => '0');
        busy_cycles_r <= (others => '0');
        last_latency_r <= (others => '0');
        out_count_r <= (others => '0');
        err_count_r <= (others => '0');
      elsif enable = '0' then
        -- Disabled: hold the FIR IP in reset and abandon any job; keep
        -- counters until a filter/datapath reset.
        state <= S_IP_RESET;
        ip_reset_cnt <= 0;
        started_r <= '0';
        first_job_r <= '0';
        warm_done_r <= '0';
        preload_zero <= '0';
        send_done <= '0';
        collect_done <= '0';
        out_valid_r <= '0';
        busy_r <= '0';
      else
        if busy_r = '1' then
          busy_cycles_r <= busy_cycles_r + 1;
        end if;

        case state is
          when S_IP_RESET =>
            out_valid_r <= '0';
            busy_r <= '0';
            if ip_reset_cnt = 5 then
              state <= S_IDLE;
              ip_reset_cnt <= 0;
            else
              ip_reset_cnt <= ip_reset_cnt + 1;
            end if;

          when S_IDLE =>
            out_valid_r <= '0';
            busy_r <= '0';
            if in_valid = '1' and in_ready = '1' then
              sample_r <= in_sample;
              seq_r <= in_sample(127 downto 96);
              first_job_r <= not started_r;
              if started_r = '0' then
                frames_to_send <= 55;
                discard_remaining <= 324;
                if warm = '1' then
                  preload_zero <= '0';
                else
                  preload_zero <= '1';
                end if;
              else
                frames_to_send <= 1;
                discard_remaining <= 0;
                preload_zero <= '0';
              end if;
              started_r <= '1';
              frame_idx <= 0;
              in_ch <= 0;
              send_done <= '0';
              out_ch <= 0;
              collect_done <= '0';
              result96_r <= (others => '0');
              run_cycles_r <= (others => '0');
              busy_r <= '1';
              state <= S_RUN;
            end if;

          when S_RUN =>
            busy_r <= '1';
            if run_cycles_r /= x"FFFFFFFF" then
              run_cycles_r <= run_cycles_r + 1;
            end if;

            if send_done = '0' then
              if fir_s_tvalid = '1' and fir_s_tready = '1' then
                if in_ch = 5 then
                  in_ch <= 0;
                  if frame_idx = frames_to_send - 1 then
                    send_done <= '1';
                  else
                    frame_idx <= frame_idx + 1;
                  end if;
                else
                  in_ch <= in_ch + 1;
                end if;
              end if;
            end if;

            if fir_m_tvalid = '1' and fir_m_tready = '1' then
              if discard_remaining /= 0 then
                discard_remaining <= discard_remaining - 1;
              else
                result96_r(out_ch*16 + 15 downto out_ch*16) <= fir_clamp(fir_m_tdata);
                if out_ch = 5 then
                  collect_done <= '1';
                else
                  out_ch <= out_ch + 1;
                end if;
              end if;
            end if;

            if send_done = '1' and collect_done = '1' then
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
