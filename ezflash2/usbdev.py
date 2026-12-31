"""EZ-Writer (EZ-Flash II USB writer) access library. See docs/protocol.md.

Only read operations and EZ-Flash register writes live here. Flash program/erase (command 0x02)
is deliberately not implemented yet.
"""
import errno
import time
import usb.core
import usb.util
import usb.backend.libusb1
import libusb_package

ROM = 0x08000000
MIB = 1 << 20
PAGE_BYTES = 32 * MIB

EP_CMD, EP_DATA_IN, EP_DATA_OUT, EP_REPLY = 0x04, 0x82, 0x02, 0x84


COLD = (0x0547, 0x2131)
WARM = (0x0548, 0x1005)

_backend = None


def backend():
    global _backend
    if _backend is None:
        _backend = usb.backend.libusb1.get_backend(find_library=libusb_package.find_library)
    return _backend


def find(ids):
    return usb.core.find(idVendor=ids[0], idProduct=ids[1], backend=backend())


def usable(dev):
    """True if libusb can talk to it (WinUSB bound); False when Windows has no driver for it."""
    try:
        dev.ctrl_transfer(0x80, 0x00, 0, 0, 2, timeout=500)  # GET_STATUS
        return True
    except NotImplementedError:  # LIBUSB_ERROR_NOT_SUPPORTED: no WinUSB/libusb driver bound
        return False
    except usb.core.USBError:    # busy / access denied: a driver is there, someone holds the device
        return True


_warm_product = None    # product string of the firmware running now; read once per warm-up


def state():
    """'warm', 'cold', 'warm-nodriver', 'cold-nodriver' or 'absent'."""
    global _warm_product
    for name, ids in (('warm', WARM), ('cold', COLD)):
        dev = find(ids)
        if dev is not None:
            ok = usable(dev)
            if name == 'warm' and ok and not _warm_product:
                _warm_product = product_name(dev)
            elif name != 'warm':
                _warm_product = None
            usb.util.dispose_resources(dev)
            return name if ok else name + '-nodriver'
    _warm_product = None
    return 'absent'


def warm_product():
    """What the firmware loaded in the writer calls itself (OPEN_PRODUCT for ours, 'EZ-Writer fujitsu' for
    EZClient's), or '' when not known."""
    return _warm_product or ''


def ensure_warm(firmware_recs, timeout=6.0):
    """Bring the writer to the warm state, uploading the firmware if it is cold. Returns the state."""
    from .firmware import upload
    st = state()
    if st == 'cold':
        if not firmware_recs:
            return 'cold-nofirmware'
        upload(find(COLD), firmware_recs)
        end = time.time() + timeout
        while time.time() < end:
            time.sleep(0.2)
            st = state()
            if st.startswith('warm'):
                break
    return st


OPEN_PRODUCT = 'EZ-Writer open firmware'   # product string of firmware/ezwriter.c
PACKET = 64
MAX_PACKETS = 0xFFFF                      # counted reads (0x31 / 0x33) take a 16-bit packet count


def product_name(dev):
    try:
        return usb.util.get_string(dev, dev.iProduct) or ''
    except (usb.core.USBError, ValueError, NotImplementedError):
        return ''


class Writer:
    def __init__(self):
        self.dev = find(WARM)
        if self.dev is None:
            raise RuntimeError('0548:1005 not found: the writer needs its firmware first')
        self.short_reads = []       # (offset, bytes that came, bytes asked for), for the log
        try:
            self._configure()
            self.product = product_name(self.dev)
        except Exception:
            self.release()          # or this process would keep the writer for itself
            raise
        # our firmware: counted reads across 128 KiB windows, erase in the firmware, status command
        self.open_fw = self.product == OPEN_PRODUCT

    def _configure(self):
        """Select the writer's only configuration, unless it is already selected. Linux really sends the
        request each time: it refuses it (EBUSY) while anyone has the interface claimed, and it restarts the
        host's data toggles, which the writer's firmware does not do with its own."""
        try:
            if self.dev.get_active_configuration().bConfigurationValue == 1:
                return
        except usb.core.USBError as e:
            if e.errno == errno.EACCES:
                raise
        self.dev.set_configuration()

    def release(self):
        usb.util.dispose_resources(self.dev)

    # --- sessions -------------------------------------------------------------
    def __enter__(self):
        self.cmd(b'\x05')  # open session: firmware stops idling the bus
        return self

    def __exit__(self, *exc):
        self.cmd(b'\x06')

    def cmd(self, pkt, settle=0.005):
        self.dev.write(EP_CMD, bytes(pkt), timeout=1000)
        # EZClient waited 5 ms after each command; the open firmware keeps commands and data in order
        # and waits for the flash itself, so no pause is needed
        if settle and not self.open_fw:
            time.sleep(settle)

    # --- bus primitives (byte offsets from 0x08000000) ------------------------
    @staticmethod
    def _a(off):
        a = off // 2  # halfword address
        return [a & 0xFF, (a >> 8) & 0xFF, (a >> 16) & 0xFF]

    def read(self, off, n):
        """Sequential ROM read of n bytes (n multiple of 64) at byte offset off."""
        if self.open_fw and n % PACKET == 0:
            # the 01 stream never stops by itself: with the open firmware its leftover packets make the
            # next read come back short (seen on hardware: 256, 64, 256, 64 bytes); the counted read ends
            return self.read_counted(off, n)
        self.cmd([0x01] + self._a(off))
        return bytes(self.dev.read(EP_DATA_IN, n, timeout=60000))

    # --- open firmware only --------------------------------------------------------
    def read_counted(self, off, n):
        """ROM read of n bytes (multiple of 64) with command 0x31: one command per 4 MiB, double
        buffered, and the firmware re-sends the address at every 128 KiB boundary.

        A piece that comes back short is asked for once more; short again is a USB error, never data."""
        out = bytearray()
        while n:
            packets = min(n // PACKET, MAX_PACKETS)
            for last in (False, True):
                self.cmd([0x31] + self._a(off) + [packets & 0xFF, packets >> 8], settle=0)
                got = bytes(self.dev.read(EP_DATA_IN, packets * PACKET, timeout=60000))
                if len(got) == packets * PACKET:
                    break
                self.short_reads.append((off, len(got), packets * PACKET))
                if last:
                    raise usb.core.USBError(f'short read at {off:#x}: {len(got)} of {packets * PACKET} bytes',
                                            None, errno.EIO)
                self._drain()
            out += got
            off += packets * PACKET
            n -= packets * PACKET
        return bytes(out)

    def _drain(self):
        """Throw away what a read that ended early left on its way, so the next one does not start with it."""
        end = time.monotonic() + 10
        while time.monotonic() < end:
            try:
                self.dev.read(EP_DATA_IN, 1024 * PACKET, timeout=100)
            except usb.core.USBTimeoutError:
                return

    def read_sram_counted(self, addr, n):
        """SRAM read of n bytes (multiple of 64) at 16-bit SRAM address addr, command 0x33."""
        packets = n // PACKET
        self.cmd([0x33, addr & 0xFF, (addr >> 8) & 0xFF, packets & 0xFF, packets >> 8], settle=0)
        return bytes(self.dev.read(EP_DATA_IN, n, timeout=20000))

    def status(self):
        """Command 0x30: dict with version, flash timeouts, busy flags and the last erase result."""
        self.cmd([0x30], settle=0)
        r = bytes(self.dev.read(EP_REPLY, 64, timeout=1000))
        if r[:4] != b'EZOF':
            raise IOError(f'unexpected status reply {r[:12].hex()}')
        return {'version': f'{r[4]}.{r[5]}', 'flash_timeouts': r[6], 'erasing': bool(r[7] & 1),
                'programming': bool(r[7] & 2), 'streaming': bool(r[7] & 4), 'sessions': r[8],
                'erase_status': r[9], 'erase_done': r[10], 'erase_failed': r[11],
                'flash_fail': r[12]}

    def erase(self, block, count=1, timeout_per_block=15.0):
        """Command 0x32: erase `count` 128 KiB blocks from `block`; the firmware waits for the flash and
        replies when done. Returns (ok, blocks_done, failed_block)."""
        self.cmd([0x32, block & 0xFF, count & 0xFF], settle=0)
        r = bytes(self.dev.read(EP_REPLY, 64, timeout=int(1000 * (2 + timeout_per_block * count))))
        if r[:2] != b'ER':
            raise IOError(f'unexpected erase reply {r[:8].hex()}')
        return r[2] == 0, r[3], r[4]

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
