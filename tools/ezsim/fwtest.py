import sys, time
sys.path.insert(0, '.')
import ezsim
from ezfw import FirmwareWriter
img = bytes(range(256)) * 0x1000
cart = ezsim.Cart(ezsim.FAMILIES['amd'], img)
t = time.time()
fw = FirmwareWriter(cart, print, sys.argv[1])
print('boot', time.time() - t, 'pc %04X' % fw.cpu.pc, 'IE %02X EIE %02X' % (fw.cpu.sfr[0xA8], fw.cpu.sfr[0xE8]),
      'OUT07IEN %02X IN07IEN %02X' % (fw.cpu.x[0x7FAD], fw.cpu.x[0x7FAC]), 'armed', fw.out_armed)
fw.bus.trace = True
fw.bulk_write(3, bytes([0x05]) + bytes(63))
fw.bulk_write(3, bytes([0x1A, 0x10, 0, 0]) + bytes(60))
print('reply', fw.bulk_read(10, 64)[:4].hex())
fw.bulk_write(3, bytes([0x01, 0, 0, 0]) + bytes(60))
print('rom', fw.bulk_read(8, 64)[:16].hex())
print('time', time.time() - t)
