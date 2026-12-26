library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.env.all;
use work.gesture_pkg.all;

-- Live source test: pin-level SPI IMU slave drives the real spi_master /
-- imu_controller chain.  Fast scheduler generics keep simulation short; the
-- hardware defaults remain 104 Hz / 64-deep FIFO / 20 ms timeout.
entity tb_gesture_live_source is
end entity;

architecture sim of tb_gesture_live_source is
  constant CLK100_HALF : time := 5 ns;
  constant CLK5_HALF   : time := 100 ns;

  signal clk100 : std_logic := '0';
  signal clk5   : std_logic := '0';
  signal done   : boolean := false;

  signal rst_sys : std_logic := '1';
  signal rst5_n  : std_logic := '0';
  signal soft_reset : std_logic := '0';
  signal src_en : std_logic := '0';

  signal out_valid : std_logic;
  signal out_ready : std_logic := '0';
  signal out_sample : sample_t;

  signal src_ready_status, fifo_empty : std_logic;
  signal drop_count : std_logic_vector(31 downto 0);
  signal overflow_evt, timeout_evt : std_logic;
  signal cfg_done_100, busy_100, timeout_level : std_logic;

  signal miso, mosi, sclk, cs : std_logic;
  signal cfg_done_led, timeout_led, busy_led : std_logic;

  signal poll_bursts : integer := 0;
  signal seen_ctrl1, seen_ctrl2, seen_ctrl3 : std_logic_vector(7 downto 0) := x"00";

  -- collector
  type sample_arr_t is array (0 to 511) of sample_t;
  type int_arr_t is array (0 to 511) of integer;
  signal rec_samples : sample_arr_t := (others => (others => '0'));
  signal rec_seq : int_arr_t := (others => 0);
  signal rec_count : integer := 0;
  signal ovf_evt_count, tmo_evt_count : integer := 0;

  function pat(p : natural; i : natural) return std_logic_vector is
  begin
    return std_logic_vector(to_unsigned((p * 37 + i * 11 + 5) mod 256, 8));
  end function;

  function exp_ch(seq : natural; c : natural) return integer is
    variable lo, hi, v : integer;
  begin
    lo := to_integer(unsigned(pat(seq, 2 * c)));
    hi := to_integer(unsigned(pat(seq, 2 * c + 1)));
    v := lo + 256 * hi;
    if v >= 32768 then
      v := v - 65536;
    end if;
    return v;
  end function;

begin
  clk100 <= not clk100 after CLK100_HALF when not done else '0';
  clk5   <= not clk5 after CLK5_HALF when not done else '0';

  dut : entity work.gesture_live_source
    generic map (
      POLL_INC => 1,
      POLL_MOD => 300,
      IMU_TIMEOUT_CYCLES => 500,
      FIFO_DEPTH => 16
    )
    port map (
      clk100 => clk100, rst_sys => rst_sys, soft_reset => soft_reset,
      clk5 => clk5, rst5_n => rst5_n, src_en => src_en,
      out_valid => out_valid, out_ready => out_ready, out_sample => out_sample,
      src_ready_status => src_ready_status, fifo_empty => fifo_empty,
      drop_count => drop_count, overflow_evt => overflow_evt, timeout_evt => timeout_evt,
      cfg_done_100 => cfg_done_100, busy_100 => busy_100, timeout_level => timeout_level,
      miso => miso, mosi => mosi, sclk => sclk, cs => cs,
      cfg_done_led => cfg_done_led, timeout_led => timeout_led, busy_led => busy_led
    );

  -- Pin-level SPI mode-0 slave (IMU mock)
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
    variable pb : integer := 0;
    variable bb : std_logic_vector(7 downto 0);
  begin
    if rst5_n = '0' then
      miso <= '0';
      sclk_p := '1';
      bit_cnt := 0; byte_idx := 0;
      shift_in := (others => '0'); tx_shift := (others => '0');
      is_read := '0'; addr := 0; data_pos := 0;
      poll_idx := 0; cur_poll := 0; pb := 0;
      poll_bursts <= 0;
      seen_ctrl1 <= x"00"; seen_ctrl2 <= x"00"; seen_ctrl3 <= x"00";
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
          -- rising sclk: sample MOSI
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
                  poll_idx := 0;
                  tx_shift := x"6C";
                elsif addr = 16#22# then
                  cur_poll := poll_idx;
                  poll_idx := poll_idx + 1;
                  pb := pb + 1;
                  poll_bursts <= pb;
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
                if addr = 16#10# then seen_ctrl1 <= bval;
                elsif addr = 16#11# then seen_ctrl2 <= bval;
                elsif addr = 16#12# then seen_ctrl3 <= bval;
                end if;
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
          -- falling sclk: update MISO for the next bit
          miso <= tx_shift(7);
          tx_shift := tx_shift(6 downto 0) & '0';
        end if;
      end if;
      sclk_p := sclk;
    end if;
  end process;

  collector : process(clk100)
  begin
    if rising_edge(clk100) then
      if rst_sys = '1' then
        rec_count <= 0;
        ovf_evt_count <= 0;
        tmo_evt_count <= 0;
      else
        if out_valid = '1' and out_ready = '1' then
          rec_samples(rec_count) <= out_sample;
          rec_seq(rec_count) <= to_integer(unsigned(out_sample(127 downto 96)));
          rec_count <= rec_count + 1;
        end if;
        if overflow_evt = '1' then ovf_evt_count <= ovf_evt_count + 1; end if;
        if timeout_evt = '1' then tmo_evt_count <= tmo_evt_count + 1; end if;
      end if;
    end if;
  end process;

  stim : process
    variable errs : integer := 0;
    variable ok : boolean;
    variable drops : integer;
    variable buffered : integer;
    variable last_seq : integer;
    variable first_after : integer;
    variable cnt_before : integer;

    procedure check(cond : boolean; msg : string) is
    begin
      if not cond then
        report "FAIL: " & msg severity error;
        errs := errs + 1;
      end if;
    end procedure;

    procedure check_sample(idx : integer; seq : natural) is
      variable s : sample_t;
    begin
      s := rec_samples(idx);
      check(rec_seq(idx) = seq, "sample " & integer'image(idx) & " seq");
      check(s(127 downto 96) = std_logic_vector(to_unsigned(seq, 32)),
            "sample " & integer'image(idx) & " seq field");
      for c in 0 to 5 loop
        check(to_integer(signed(s(c*16 + 15 downto c*16))) = exp_ch(seq, c),
              "sample " & integer'image(idx) & " ch " & integer'image(c));
      end loop;
    end procedure;
  begin
    src_en <= '0';
    out_ready <= '0';
    wait for 800 ns;
    rst_sys <= '0';
    wait for 600 ns;
    rst5_n <= '1';
    wait for 1 us;

    check(cfg_done_100 = '0' and timeout_level = '0', "reset status");
    check(src_ready_status = '0' and out_valid = '0', "disabled outputs");
    ok := true;
    for i in 1 to 20 loop
      wait until rising_edge(clk5);
      if cs = '0' then ok := false; end if;
    end loop;
    check(ok, "no SPI activity while disabled");

    src_en <= '1';
    ok := false;
    for i in 1 to 5000 loop
      wait until rising_edge(clk5);
      if cfg_done_100 = '1' then ok := true; exit; end if;
    end loop;
    check(ok, "cfg_done asserted");
    check(seen_ctrl1 = x"40" and seen_ctrl2 = x"44" and seen_ctrl3 = x"44",
          "IMU config register values got " &
          integer'image(to_integer(unsigned(seen_ctrl1))) & " " &
          integer'image(to_integer(unsigned(seen_ctrl2))) & " " &
          integer'image(to_integer(unsigned(seen_ctrl3))));
    check(cfg_done_led = '1' and timeout_led = '0', "LED status");
    check(src_ready_status = '1', "src_ready_status");

    -- Normal acquisition with ready high
    out_ready <= '1';
    ok := false;
    for i in 1 to 200000 loop
      wait until rising_edge(clk100);
      if rec_count >= 5 then ok := true; exit; end if;
    end loop;
    check(ok, "received 5 samples");
    for k in 0 to 4 loop
      check_sample(k, k);
    end loop;

    -- Backpressure: fill the FIFO and overflow it
    out_ready <= '0';
    ok := false;
    for i in 1 to 30000 loop
      wait until rising_edge(clk5);
      if poll_bursts >= 30 then ok := true; exit; end if;
    end loop;
    check(ok, "polls ran during backpressure");
    -- Wait for the in-flight poll to complete while staying in the gap
    -- before the next scheduled poll.
    for i in 1 to 240 loop
      wait until rising_edge(clk5);
    end loop;
    wait until rising_edge(clk100);
    wait until rising_edge(clk100);
    check(fifo_empty = '0', "FIFO holds samples");
    check(out_valid = '1', "valid pending while backpressured");
    drops := to_integer(unsigned(drop_count));
    buffered := poll_bursts - rec_count - drops;
    report "DBG pre-drain polls=" & integer'image(poll_bursts) &
           " rec=" & integer'image(rec_count) &
           " drops=" & integer'image(drops) &
           " buffered=" & integer'image(buffered) &
           " ovf_evt=" & integer'image(ovf_evt_count);
    check(drops > 0, "drops accumulated while backpressured");
    check(buffered > 0, "samples buffered while backpressured");
    check(rec_count = 5, "no reads while backpressured");
    check(ovf_evt_count = drops, "overflow event count pre-drain");

    -- Resume: drain the buffered samples
    out_ready <= '1';
    ok := false;
    for i in 1 to 400 loop
      wait until rising_edge(clk100);
      if rec_count >= 5 + buffered then ok := true; exit; end if;
    end loop;
    check(ok, "drained buffered samples");
    wait until rising_edge(clk100);
    wait until rising_edge(clk100);
    wait until rising_edge(clk100);
    report "DBG post-drain polls=" & integer'image(poll_bursts) &
           " rec=" & integer'image(rec_count) &
           " drops=" & integer'image(to_integer(unsigned(drop_count))) &
           " lastseq=" & integer'image(rec_seq(rec_count-1));
    check(rec_count = 5 + buffered, "exactly buffered samples drained");
    for k in 5 to 5 + buffered - 1 loop
      check_sample(k, k);
    end loop;
    drops := to_integer(unsigned(drop_count));
    check(drops = poll_bursts - rec_count,
          "drop accounting drops=" & integer'image(drops) &
          " polls=" & integer'image(poll_bursts) &
          " rec=" & integer'image(rec_count));
    last_seq := 5 + buffered - 1;
    first_after := last_seq + drops + 1;

    -- Next samples continue after the dropped sequence gap
    ok := false;
    for i in 1 to 400000 loop
      wait until rising_edge(clk100);
      if rec_count >= 5 + buffered + 2 then ok := true; exit; end if;
    end loop;
    check(ok, "received post-gap samples");
    report "DBG gap next=" & integer'image(rec_seq(5 + buffered)) &
           " then=" & integer'image(rec_seq(5 + buffered + 1));
    check(rec_seq(5 + buffered) = first_after, "sequence jumps over dropped polls");
    check(rec_seq(5 + buffered + 1) = rec_seq(5 + buffered) + 1,
          "consecutive after gap");
    check_sample(5 + buffered, rec_seq(5 + buffered));
    check_sample(5 + buffered + 1, rec_seq(5 + buffered + 1));
    check(to_integer(unsigned(drop_count)) = drops, "no new drops after drain");

    -- Soft reset (datapath reset): sequence and drops clear, reconfigures
    cnt_before := rec_count;
    soft_reset <= '1';
    wait until rising_edge(clk100);
    soft_reset <= '0';
    ok := false;
    for i in 1 to 2000 loop
      wait until rising_edge(clk100);
      if cfg_done_100 = '0' then ok := true; exit; end if;
    end loop;
    check(ok, "cfg_done drops on soft reset");
    ok := false;
    for i in 1 to 5000 loop
      wait until rising_edge(clk100);
      if cfg_done_100 = '1' then ok := true; exit; end if;
    end loop;
    check(ok, "cfg_done reasserts after soft reset");
    check(to_integer(unsigned(drop_count)) = 0, "drop count cleared by soft reset");
    ok := false;
    for i in 1 to 200000 loop
      wait until rising_edge(clk100);
      if rec_count > cnt_before then ok := true; exit; end if;
    end loop;
    check(ok, "sample after soft reset");
    check(rec_seq(cnt_before) = 0, "sequence restarts at 0 after soft reset");
    check_sample(cnt_before, 0);

    if errs = 0 then
      report "TB_GESTURE_LIVE_SOURCE PASS" severity note;
    else
      report "TB_GESTURE_LIVE_SOURCE FAIL errors=" & integer'image(errs) severity failure;
    end if;
    done <= true;
    std.env.stop;
    wait;
  end process;
end architecture;
