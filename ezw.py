"""EZ-Writer (EZ-Flash II USB writer) access library. See docs/protocol.md.

Only read operations and EZ-Flash register writes live here. Flash program/erase (command 0x02)
is deliberately not implemented yet.
"""
import time
import usb.core
import usb.backend.libusb1
import libusb_package

ROM = 0x08000000
MIB = 1 << 20
PAGE_BYTES = 32 * MIB

EP_CMD, EP_DATA_IN, EP_DATA_OUT, EP_REPLY = 0x04, 0x82, 0x02, 0x84


class Writer:
    def __init__(self):
        be = usb.backend.libusb1.get_backend(find_library=libusb_package.find_library)
        self.dev = usb.core.find(idVendor=0x0548, idProduct=0x1005, backend=be)
        if self.dev is None:
            raise RuntimeError('0548:1005 not found: run tools/load_fw.py first')
        self.dev.set_configuration()

    # --- sessions -------------------------------------------------------------
    def __enter__(self):
        self.cmd(b'\x05')  # open session: firmware stops idling the bus
        return self

    def __exit__(self, *exc):
        self.cmd(b'\x06')

    def cmd(self, pkt, settle=0.005):
        self.dev.write(EP_CMD, bytes(pkt), timeout=1000)
        if settle:
            time.sleep(settle)

    # --- bus primitives (byte offsets from 0x08000000) ------------------------
    @staticmethod
    def _a(off):
        a = off // 2  # halfword address
        return [a & 0xFF, (a >> 8) & 0xFF, (a >> 16) & 0xFF]

    def read(self, off, n):
        """Sequential ROM read of n bytes (n multiple of 64) at byte offset off."""
        self.cmd([0x01] + self._a(off))
        return bytes(self.dev.read(EP_DATA_IN, n, timeout=60000))

    def write16(self, off, value):
        """One bus write cycle (command 0x19)."""
        self.cmd([0x19] + self._a(off) + [value & 0xFF, (value >> 8) & 0xFF], settle=0)

    # --- EZ-Flash II registers -------------------------------------------------
    def set_reg(self, gba_addr, value):
        """EZ-Flash register write wrapped in the unlock sequence used by EZClient."""
        for a, v in ((0x09FE0000, 0xD2FF), (0x08000000, 0x15FF), (0x08020000, 0xD2FF),
                     (0x08040000, 0x15FF), (gba_addr, value), (0x09FC0000, 0x15FF)):
            self.write16(a - ROM, v)

    def flash_read_mode(self):
        """Intel 'read array' (0xFF) then AMD reset (0xF0) at halfwords 0-3 (EZClient vtable +0x1C)."""
        for v in (0xFF, 0xF0):
            for h in range(4):
                self.write16(h * 2, v)

    def select_page(self, page):
        """Show 32 MB page `page` (0-3) at 0x08000000, as EZClient's backup path does."""
        self.set_reg(0x09880000, (page * PAGE_BYTES >> 15) & 0x1FC00)
        self.set_reg(0x09C40000, 0x15FF)
        self.flash_read_mode()
        self.set_reg(0x09C40000, 0xD2FF)
