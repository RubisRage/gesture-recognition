## PYNQ-Z2 live-variant physical constraints.
## SPI IMU on PMOD B and status LEDs; replay variants contain no live ports
## and do not include this file.  Port names match the generated top-level
## wrapper for the live block designs.

## SPI IMU (LSM6DS3 on PMOD B, SPI mode 0 pinout of the PYNQ-Z2 board)
set_property -dict {PACKAGE_PIN W14 IOSTANDARD LVCMOS33} [get_ports {cs}]
set_property -dict {PACKAGE_PIN Y14 IOSTANDARD LVCMOS33} [get_ports {miso}]
set_property -dict {PACKAGE_PIN T11 IOSTANDARD LVCMOS33} [get_ports {mosi}]
set_property -dict {PACKAGE_PIN T10 IOSTANDARD LVCMOS33} [get_ports {sclk}]

## Status LEDs
set_property -dict {PACKAGE_PIN R14 IOSTANDARD LVCMOS33} [get_ports {cfg_done}]
set_property -dict {PACKAGE_PIN P14 IOSTANDARD LVCMOS33} [get_ports {timeout_error}]
set_property -dict {PACKAGE_PIN N16 IOSTANDARD LVCMOS33} [get_ports {busy}]
