library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity imu_data_writer is
  port (
    ------------------------------------------------------------------
    -- System
    ------------------------------------------------------------------
    clk            : in  std_logic;
    rst            : in  std_logic;                       -- active-high

    ------------------------------------------------------------------
    -- Byte stream from IMU controller
    ------------------------------------------------------------------
    din            : in  std_logic_vector(7 downto 0);    -- one byte per data_ready
    data_ready     : in  std_logic;                       -- one-cycle pulse per byte
    capture_start  : in  std_logic;                       -- one-cycle pulse per poll
    capture_en     : in  std_logic;                       -- level, gates writes

    ------------------------------------------------------------------
    -- Handshake back to IMU controller
    ------------------------------------------------------------------
    data_done      : out std_logic;                       -- after 12th byte

    ------------------------------------------------------------------
    -- BRAM native port (AXI BRAM controller conventions)
    ------------------------------------------------------------------
    bram_en        : out std_logic;                       -- port enable
    bram_we        : out std_logic_vector(3 downto 0);    -- byte write enable
    bram_addr      : out std_logic_vector(31 downto 0);   -- byte address
    bram_din       : out std_logic_vector(31 downto 0)    -- 32-bit word
  );
end entity imu_data_writer;

architecture rtl of imu_data_writer is

  type state_t is (IDLE, COLLECT, WRITE, DONE);
  signal state : state_t := IDLE;

  -- Byte counter: 0..12 (4 bits is enough for 0..15)
  signal byte_cnt    : unsigned(3 downto 0) := (others => '0');

  -- 32-bit word accumulator; bytes fill lanes 0..3
  signal word_buf    : std_logic_vector(31 downto 0) := (others => '0');

  -- Byte address for the next BRAM write (increments by 4)
  signal byte_addr_r : unsigned(31 downto 0) := (others => '0');

  -- Registered done flag
  signal data_done_r : std_logic := '0';

  -- Combinational: word_buf with din inserted at the current lane
  signal next_word   : std_logic_vector(31 downto 0);

begin

  ------------------------------------------------------------------
  -- Combinational word assembly
  -- Lane = byte_cnt(1 downto 0): 0->bits[7:0], 1->bits[15:8],
  -- 2->bits[23:16], 3->bits[31:24]
  ------------------------------------------------------------------
  process(word_buf, din, byte_cnt)
  begin
    next_word <= word_buf;
    case byte_cnt(1 downto 0) is
      when "00"   => next_word(7  downto 0)  <= din;
      when "01"   => next_word(15 downto 8)  <= din;
      when "10"   => next_word(23 downto 16) <= din;
      when "11"   => next_word(31 downto 24) <= din;
      when others => null;
    end case;
  end process;

  ------------------------------------------------------------------
  -- BRAM native port outputs (combinational)
  --
  -- bram_en is high only in state WRITE. During that cycle:
  --   - bram_din  = word_buf (the just-completed 32-bit word)
  --   - bram_we   = "1111"   (all four byte lanes)
  --   - bram_addr = byte_addr_r (current word address, pre-increment)
  --
  -- The BRAM samples these on the rising edge at the end of the WRITE
  -- cycle. At that same edge we increment byte_addr_r by 4, but
  -- because non-blocking assignments don't take effect until after
  -- the edge, the BRAM still sees the un-incremented address. Clean.
  ------------------------------------------------------------------
  bram_en   <= '1'    when state = WRITE else '0';
  bram_we   <= "1111" when state = WRITE else "0000";
  bram_din  <= word_buf;
  bram_addr <= std_logic_vector(byte_addr_r);

  ------------------------------------------------------------------
  -- Handshake output
  ------------------------------------------------------------------
  data_done <= data_done_r;

  ------------------------------------------------------------------
  -- Main FSM
  ------------------------------------------------------------------
  process(clk)
  begin
    if rising_edge(clk) then
      if rst = '1' then
        state       <= IDLE;
        byte_cnt    <= (others => '0');
        word_buf    <= (others => '0');
        byte_addr_r <= (others => '0');
        data_done_r <= '0';

      else
        case state is

          ----------------------------------------------------------
          -- IDLE: wait for capture_start
          ----------------------------------------------------------
          when IDLE =>
            if capture_start = '1' then
              byte_cnt    <= (others => '0');
              word_buf    <= (others => '0');
              byte_addr_r <= (others => '0');
              data_done_r <= '0';
              state       <= COLLECT;
            end if;

          ----------------------------------------------------------
          -- COLLECT: accumulate bytes into word_buf
          ----------------------------------------------------------
          when COLLECT =>
            if (capture_en = '1') and (data_ready = '1') then
              word_buf <= next_word;
              byte_cnt <= byte_cnt + 1;

              -- Lane 3 just filled -> word complete -> write next cycle
              if byte_cnt(1 downto 0) = "11" then
                state <= WRITE;
              end if;
            end if;

          ----------------------------------------------------------
          -- WRITE: issue the 32-bit word write combinationally.
          -- After this cycle, byte_addr_r advances by 4.
          ----------------------------------------------------------
          when WRITE =>
            -- Increment address for the next write
            byte_addr_r <= byte_addr_r + 4;

            -- If the next byte happens to arrive during this cycle,
            -- start the next word in parallel so no byte is lost.
            if (capture_en = '1') and (data_ready = '1') then
              word_buf <= next_word;
              byte_cnt <= byte_cnt + 1;
            end if;

            -- byte_cnt == 12 means this was the last (12th) byte
            if byte_cnt = 12 then
              data_done_r <= '1';
              state       <= DONE;
            else
              state       <= COLLECT;
            end if;

          ----------------------------------------------------------
          -- DONE: hold data_done until the next poll begins
          ----------------------------------------------------------
          when DONE =>
            -- data_done_r is already '1'; wait for the next poll
            if capture_start = '1' then
              byte_cnt    <= (others => '0');
              word_buf    <= (others => '0');
              byte_addr_r <= (others => '0');
              data_done_r <= '0';
              state       <= COLLECT;
            end if;

          when others =>
            state <= IDLE;

        end case;
      end if;
    end if;
  end process;

end architecture rtl;
