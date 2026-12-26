library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use work.gesture_pkg.all;

-- Writes a 128-bit sample as four 32-bit words into a 1024-slot ring:
-- byte offset = (seq mod 1024) * 16; word0=seq, word1=gx|gy<<16,
-- word2=gz|ax<<16, word3=ay|az<<16.  ready is low when stalled.
entity gesture_ring_writer is
  port (
    clk        : in  std_logic;
    rst        : in  std_logic;                       -- active high, synchronous
    stall      : in  std_logic;
    in_valid   : in  std_logic;
    in_ready   : out std_logic;
    in_sample  : in  sample_t;
    bram_en    : out std_logic;
    bram_we    : out std_logic_vector(3 downto 0);
    bram_addr  : out std_logic_vector(31 downto 0);
    bram_din   : out std_logic_vector(31 downto 0);
    write_count : out std_logic_vector(31 downto 0);
    wrap_count  : out std_logic_vector(31 downto 0)
  );
end entity;

architecture rtl of gesture_ring_writer is
  type state_t is (IDLE, WRITE);
  signal state : state_t := IDLE;
  signal sample_r : sample_t := (others => '0');
  signal word_idx : unsigned(1 downto 0) := (others => '0');
  signal write_count_r : unsigned(31 downto 0) := (others => '0');
  signal wrap_count_r  : unsigned(31 downto 0) := (others => '0');
  signal base_addr : std_logic_vector(31 downto 0);

  function ring_word(s : sample_t; idx : natural) return std_logic_vector is
  begin
    case idx is
      when 0 => return s(127 downto 96);  -- seq
      when 1 => return s(31 downto 0);    -- gx | gy<<16
      when 2 => return s(63 downto 32);   -- gz | ax<<16
      when others => return s(95 downto 64); -- ay | az<<16
    end case;
  end function;

begin
  write_count <= std_logic_vector(write_count_r);
  wrap_count  <= std_logic_vector(wrap_count_r);

  -- slot byte address: (seq(9:0)) * 16
  base_addr <= (17 downto 0 => '0') & sample_r(105 downto 96) & "0000";

  in_ready <= '1' when (state = IDLE and stall = '0' and rst = '0') else '0';

  bram_en   <= '1' when state = WRITE else '0';
  bram_we   <= "1111" when state = WRITE else "0000";
  bram_addr <= std_logic_vector(unsigned(base_addr) + (resize(word_idx, 32) sll 2));
  bram_din  <= ring_word(sample_r, to_integer(word_idx));

  process(clk)
    variable wc_next : unsigned(31 downto 0);
  begin
    if rising_edge(clk) then
      if rst = '1' then
        state <= IDLE;
        sample_r <= (others => '0');
        word_idx <= (others => '0');
        write_count_r <= (others => '0');
        wrap_count_r <= (others => '0');
      else
        case state is
          when IDLE =>
            if in_valid = '1' and in_ready = '1' then
              sample_r <= in_sample;
              word_idx <= (others => '0');
              state <= WRITE;
            end if;
          when WRITE =>
            if word_idx = "11" then
              wc_next := write_count_r + 1;
              write_count_r <= wc_next;
              -- a write to slot 0 after the first sample is a wrap
              if sample_r(105 downto 96) = "0000000000" and write_count_r /= 0 then
                wrap_count_r <= wrap_count_r + 1;
              end if;
              state <= IDLE;
            else
              word_idx <= word_idx + 1;
            end if;
          when others =>
            state <= IDLE;
        end case;
      end if;
    end if;
  end process;
end architecture;
