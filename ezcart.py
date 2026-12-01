"""EZ-Flash II (Power Star) cart access on top of ezw.Writer: detect, page select, item list.

Sequences come from EZClient (static analysis) and Free EZ Tool's USB capture of it
(data/freezetool_blocks.json). Read-only: no erase/program commands are sent.
"""
import json
import pathlib
from ezw import Writer, EP_REPLY, MIB

BLOCKS = json.load(open(pathlib.Path(__file__).resolve().parent / 'data' / 'freezetool_blocks.json'))['blocks']
PAGE = 32 * MIB
BLOCK = 32 * 1024  # loader list unit


class EZCart:
    def __init__(self, writer=None):
        self.w = writer or Writer()
        self.page = None

    # --- low level ----------------------------------------------------------------
    def _run(self, block):
        out = []
        for p in block:
            self.w.cmd(p, settle=0)
            if p[0] == 0x1A:
                out.append(bytes(self.w.dev.read(EP_REPLY, 64, timeout=1000))[:2])
        return out

    def _reg(self, hw_addr_hi, value):
        """Register write with the unlock sequence; hw_addr_hi = bits 16-23 of the halfword address."""
        for p in ([0x19, 0, 0, 0xFF, 0xFF, 0xD2], [0x19, 0, 0, 0x00, 0xFF, 0x15],
                  [0x19, 0, 0, 0x01, 0xFF, 0xD2], [0x19, 0, 0, 0x02, 0xFF, 0x15],
                  [0x19, 0, 0, hw_addr_hi, value & 0xFF, value >> 8],
                  [0x19, 0, 0, 0xFE, 0xFF, 0x15]):
            self.w.cmd(p, settle=0)

    # --- public -------------------------------------------------------------------
    def open(self):
        """Detect the cart (EZClient's sequence) and leave a session open with page 0 visible.
        Returns True if the cart answered like an EZ-Flash II."""
        w = self.w
        w.cmd(b'\x05'); self._reg(0xC4, 0); self._reg(0xE2, 0x15FF); w.cmd(b'\x06')
        r = self._run(BLOCKS['cb2_detect'])
        present = [x.hex() for x in r[14:18]] == ['1222', '0022', '1222', '0022']
        self._reg(0xE2, 0xD2FF)
        w.cmd(b'\x05'); self._run(BLOCKS['cb3']); w.cmd(b'\x06')
        w.cmd(b'\x05')
        self.select_page(0)
        return present

    def close(self):
        self.w.cmd(b'\x06')

    def __enter__(self):
        self.present = self.open()
        return self

    def __exit__(self, *exc):
        self.close()

    def select_page(self, page):
        """Make 32 MB page `page` (0-3) visible at 0x08000000."""
        self._reg(0xC4, page * (PAGE >> 15))
        self._reg(0xE2, 0x15FF)
        self._run(BLOCKS['cb4_amd_reset'])
        self._reg(0xE2, 0xD2FF)
        self.page = page

    def read(self, off, n):
        """Read n bytes at absolute cart offset off (may cross pages)."""
        out = bytearray()
        while n:
            page, inner = divmod(off, PAGE)
            if page != self.page:
                self.select_page(page)
            chunk = min(n, PAGE - inner, MIB)
            out += self.w.read(inner, chunk)
            off += chunk
            n -= chunk
        return bytes(out)

    def items(self, limit=200):
        """Walk the EZLoader list: (offset, size, title, code, flag) per item."""
        out = []
        off = 0
        for _ in range(limit):
            h = self.read(off, 256)
            if h[0xB2] != 0x96:  # GBA header fixed value
                break
            size = (h[0xB8] | h[0xB9] << 8) * BLOCK
            title = h[0xA0:0xAC].split(b'\0')[0].decode('ascii', 'replace')
            code = h[0xAC:0xB0].decode('ascii', 'replace')
            out.append((off, size, title, code, h[0xBE]))
            if h[0xBE] != 0xCE or size == 0:
                break
            off += size
        return out
