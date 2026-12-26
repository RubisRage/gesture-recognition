library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

package gesture_pkg is
  -- 128-bit internal sample:
  --   bits 127..96 : sequence number (unsigned 32-bit)
  --   bits  95..0 : channels 0..5, each signed int16, low-to-high:
  --                 0=gx [15:0], 1=gy [31:16], 2=gz [47:32],
  --                 3=ax [63:48], 4=ay [79:64], 5=az [95:80]
  subtype sample_t is std_logic_vector(127 downto 0);

  function bin2gray(b : std_logic_vector(31 downto 0)) return std_logic_vector;
  function gray2bin(g : std_logic_vector(31 downto 0)) return std_logic_vector;
  function get_ch(s : sample_t; ch : natural) return std_logic_vector;
  function fir_clamp(d : std_logic_vector(23 downto 0)) return std_logic_vector;
  function apply_wstrb(old_v : std_logic_vector(31 downto 0);
                       new_v : std_logic_vector(31 downto 0);
                       strb  : std_logic_vector(3 downto 0)) return std_logic_vector;
end package;

package body gesture_pkg is
  function bin2gray(b : std_logic_vector(31 downto 0)) return std_logic_vector is
    variable g : std_logic_vector(31 downto 0);
  begin
    g := b xor ('0' & b(31 downto 1));
    return g;
  end function;

  function gray2bin(g : std_logic_vector(31 downto 0)) return std_logic_vector is
    variable b : std_logic_vector(31 downto 0);
  begin
    b(31) := g(31);
    for i in 30 downto 0 loop
      b(i) := b(i+1) xor g(i);
    end loop;
    return b;
  end function;

  function get_ch(s : sample_t; ch : natural) return std_logic_vector is
  begin
    return s(ch*16 + 15 downto ch*16);
  end function;

  function fir_clamp(d : std_logic_vector(23 downto 0)) return std_logic_vector is
    variable s17 : signed(16 downto 0);
    variable s16 : signed(15 downto 0);
  begin
    s17 := signed(d(16 downto 0));
    if s17 > to_signed(32767, 17) then
      s16 := to_signed(32767, 16);
    elsif s17 < to_signed(-32768, 17) then
      s16 := to_signed(-32768, 16);
    else
      s16 := s17(15 downto 0);
    end if;
    return std_logic_vector(s16);
  end function;

  function apply_wstrb(old_v : std_logic_vector(31 downto 0);
                       new_v : std_logic_vector(31 downto 0);
                       strb  : std_logic_vector(3 downto 0)) return std_logic_vector is
    variable r : std_logic_vector(31 downto 0) := old_v;
  begin
    for i in 0 to 3 loop
      if strb(i) = '1' then
        r(i*8 + 7 downto i*8) := new_v(i*8 + 7 downto i*8);
      end if;
    end loop;
    return r;
  end function;
end package body;
