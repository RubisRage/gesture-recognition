library ieee;
  use ieee.std_logic_1164.all;
  use ieee.numeric_std.all;

entity spi_master is
  port (
    -- System
    clk        : in  std_logic;
    rst        : in  std_logic;
    en         : in  std_logic;

    -- Transaction description
    rw         : in  std_logic;                      -- '0' = write, '1' = read
    addr       : in  std_logic_vector(6 downto 0);   -- IMU register address (0x01..0x7E)
    din        : in  std_logic_vector(7 downto 0);   -- Write data (ignored for reads)
    read_count : in  std_logic_vector(6 downto 0);   -- Bytes to read (ignored for writes)

    -- Transaction result
    dout       : out std_logic_vector(7 downto 0);
    data_ready : out std_logic;

    -- SPI bus (mode 0)
    miso       : in  std_logic;
    mosi       : out std_logic;
    sclk       : out std_logic;
    cs         : out std_logic
  );
end entity spi_master;

architecture behavioral of spi_master is

  type state_t is (IDLE, START, BIT_LOW, BIT_HIGH, BYTE_END, FINISH);

  -- State register
  signal current_state : state_t := IDLE;
  signal next_state    : state_t;

  -- Datapath registers and their next values
  signal bit_cnt          : unsigned(2 downto 0) := (others => '0');
  signal bit_cnt_next     : unsigned(2 downto 0);
  signal byte_idx         : unsigned(7 downto 0) := (others => '0');
  signal byte_idx_next    : unsigned(7 downto 0);
  signal total_bytes      : unsigned(7 downto 0) := (others => '0');
  signal total_bytes_next : unsigned(7 downto 0);
  signal is_read          : std_logic := '0';
  signal is_read_next     : std_logic;
  signal tx_shift         : std_logic_vector(7 downto 0) := (others => '0');
  signal tx_shift_next    : std_logic_vector(7 downto 0);
  signal rx_shift         : std_logic_vector(7 downto 0) := (others => '0');
  signal rx_shift_next    : std_logic_vector(7 downto 0);
  signal dout_reg         : std_logic_vector(7 downto 0) := (others => '0');
  signal dout_next        : std_logic_vector(7 downto 0);

  -- Registered outputs and their next values
  signal mosi_reg         : std_logic := '0';
  signal mosi_next        : std_logic;
  signal sclk_reg         : std_logic := '0';
  signal sclk_next        : std_logic;
  signal cs_reg           : std_logic := '1';
  signal cs_next          : std_logic;
  signal data_ready_r     : std_logic := '0';
  signal data_ready_next  : std_logic;

begin

  -- Ports driven directly from registered signals
  mosi       <= mosi_reg;
  sclk       <= sclk_reg;
  cs         <= cs_reg;
  dout       <= dout_reg;
  data_ready <= data_ready_r;

  --------------------------------------------------------------------------
  -- Process 1: SYNC
  -- Registers the state and every registered signal. Async reset.
  --------------------------------------------------------------------------
  SYNC : process (clk, rst)
  begin
    if rst = '1' then
      current_state   <= IDLE;
      bit_cnt         <= (others => '0');
      byte_idx        <= (others => '0');
      total_bytes     <= (others => '0');
      is_read         <= '0';
      tx_shift        <= (others => '0');
      rx_shift        <= (others => '0');
      dout_reg        <= (others => '0');
      mosi_reg        <= '0';
      sclk_reg        <= '0';
      cs_reg          <= '1';
      data_ready_r    <= '0';
    elsif rising_edge(clk) then
      current_state   <= next_state;
      bit_cnt         <= bit_cnt_next;
      byte_idx        <= byte_idx_next;
      total_bytes     <= total_bytes_next;
      is_read         <= is_read_next;
      tx_shift        <= tx_shift_next;
      rx_shift        <= rx_shift_next;
      dout_reg        <= dout_next;
      mosi_reg        <= mosi_next;
      sclk_reg        <= sclk_next;
      cs_reg          <= cs_next;
      data_ready_r    <= data_ready_next;
    end if;
  end process SYNC;

  --------------------------------------------------------------------------
  -- Process 2: NEXT_STATE
  -- Pure combinational. Depends only on current_state and datapath regs.
  --------------------------------------------------------------------------
  NEXT_STATE_PROC: process (current_state, en, bit_cnt, byte_idx, total_bytes)
  begin
    next_state <= current_state;   -- default: stay put

    case current_state is

      when IDLE =>
        if en = '1' then
          next_state <= START;
        end if;

      when START =>
        next_state <= BIT_LOW;

      when BIT_LOW =>
        next_state <= BIT_HIGH;

      when BIT_HIGH =>
        if bit_cnt = 7 then
          next_state <= BYTE_END;
        else
          next_state <= BIT_LOW;
        end if;

      when BYTE_END =>
        if byte_idx + 1 >= total_bytes then
          next_state <= FINISH;
        else
          next_state <= BIT_LOW;
        end if;

      when FINISH =>
        next_state <= IDLE;

      when others =>
        next_state <= IDLE;

    end case;
  end process NEXT_STATE_PROC;

  --------------------------------------------------------------------------
  -- Process 3: OUTPUT
  -- Pure combinational. Computes the next value of every registered signal.
  -- Defaults at the top mean "hold current value".
  --------------------------------------------------------------------------
  OUTPUT : process (current_state, en, rw, addr, din, read_count, miso,
                    bit_cnt, byte_idx, total_bytes, is_read,
                    tx_shift, rx_shift,
                    mosi_reg, sclk_reg, cs_reg, dout_reg)
  begin
    -- Defaults: hold current values, no strobe
    mosi_next        <= mosi_reg;
    sclk_next        <= sclk_reg;
    cs_next          <= cs_reg;
    dout_next        <= dout_reg;
    data_ready_next  <= '0';         -- strobe is one cycle wide
    tx_shift_next    <= tx_shift;
    rx_shift_next    <= rx_shift;
    bit_cnt_next     <= bit_cnt;
    byte_idx_next    <= byte_idx;
    total_bytes_next <= total_bytes;
    is_read_next     <= is_read;

    case current_state is

      when IDLE =>
        mosi_next <= '0';
        sclk_next <= '0';
        cs_next   <= '1';
        if en = '1' then
          cs_next       <= '0';
          bit_cnt_next  <= (others => '0');
          byte_idx_next <= (others => '0');
          rx_shift_next <= (others => '0');
          if rw = '1' then
            -- READ: address byte has MSB = 1, then read_count data bytes
            tx_shift_next    <= '1' & addr;
            total_bytes_next <= resize(unsigned(read_count), 8) + 1;
            is_read_next     <= '1';
          else
            -- WRITE: address byte has MSB = 0, then one data byte
            tx_shift_next    <= '0' & addr;
            total_bytes_next <= to_unsigned(2, 8);
            is_read_next     <= '0';
          end if;
        end if;

      when START =>
        cs_next   <= '0';
        sclk_next <= '0';
        mosi_next <= tx_shift(7);

      when BIT_LOW =>
        cs_next   <= '0';
        sclk_next <= '1';            -- rising edge occurs on next clk

      when BIT_HIGH =>
        cs_next   <= '0';
        sclk_next <= '0';            -- falling edge occurs on next clk
        rx_shift_next <= rx_shift(6 downto 0) & miso;
        if bit_cnt = 7 then
          bit_cnt_next <= (others => '0');
        else
          bit_cnt_next  <= bit_cnt + 1;
          tx_shift_next <= tx_shift(6 downto 0) & '0';
          mosi_next     <= tx_shift(6);
        end if;

      when BYTE_END =>
        cs_next   <= '0';
        sclk_next <= '0';
        -- Emit one data_ready per received byte (skip the address byte)
        if is_read = '1' and byte_idx /= 0 then
          dout_next       <= rx_shift;
          data_ready_next <= '1';
        end if;
        if byte_idx + 1 < total_bytes then
          byte_idx_next <= byte_idx + 1;
          rx_shift_next <= (others => '0');
          if is_read = '1' then
            tx_shift_next <= (others => '0');   -- dummy byte
            mosi_next     <= '0';
          else
            tx_shift_next <= din;
            mosi_next     <= din(7);
          end if;
        end if;

      when FINISH =>
        cs_next   <= '1';
        sclk_next <= '0';
        mosi_next <= '0';

      when others =>
        null;

    end case;
  end process OUTPUT;

end architecture behavioral;
