library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

-- One-entry PS sample mailbox.  PS writes MBOX_W0..W2 and pulses push.
-- The sample is held until the downstream sink accepts it; sequence numbers
-- are assigned on the downstream handshake.
entity gesture_replay_source is
  port (
    clk          : in  std_logic;
    rst          : in  std_logic;
    src_en       : in  std_logic;
    mbox_push    : in  std_logic;
    mbox_w0      : in  std_logic_vector(31 downto 0);
    mbox_w1      : in  std_logic_vector(31 downto 0);
    mbox_w2      : in  std_logic_vector(31 downto 0);
    out_valid    : out std_logic;
    out_ready    : in  std_logic;
    out_sample   : out sample_t;
    mailbox_ready : out std_logic;
    push_reject  : out std_logic;
    seq_out      : out std_logic_vector(31 downto 0)
  );
end entity;

architecture rtl of gesture_replay_source is
  signal pending : std_logic := '0';
  signal sample96_r : std_logic_vector(95 downto 0) := (others => '0');
  signal seq_r : unsigned(31 downto 0) := (others => '0');
  signal reject_r : std_logic := '0';
begin
  mailbox_ready <= src_en and (not pending) and (not rst);
  out_valid <= pending and src_en and (not rst);
  out_sample <= std_logic_vector(seq_r) & sample96_r;
  out_ready_handshake : process(clk)
  begin
    if rising_edge(clk) then
      if rst = '1' then
        pending <= '0';
        sample96_r <= (others => '0');
        seq_r <= (others => '0');
        reject_r <= '0';
      else
        reject_r <= '0';
        if src_en = '0' then
          pending <= '0';
          if mbox_push = '1' then
            reject_r <= '1';
          end if;
        else
          if pending = '1' and out_ready = '1' then
            pending <= '0';
            seq_r <= seq_r + 1;
          end if;
          if mbox_push = '1' then
            if pending = '0' then
              -- accept whenever the mailbox is empty; downstream sees valid
              -- on the next cycle
              sample96_r <= mbox_w2 & mbox_w1 & mbox_w0;
              pending <= '1';
            else
              reject_r <= '1';
            end if;
          end if;
        end if;
      end if;
    end if;
  end process;
  push_reject <= reject_r;
  seq_out <= std_logic_vector(seq_r);
end architecture;
