"""The cart's real-time clock: a Seiko S-3511 (or compatible) on the GBA cart GPIO port, the same one games such
as Pokemon Ruby/Sapphire/Emerald use. The EZ-Flash II has one (its EZLoader had a "Time Setting" screen), and
so do original carts with a clock.

GPIO port (GBA addresses; halfword addresses from the writer in brackets):
  0x080000C4 [0x62]  data:      bit0 SCK, bit1 SIO, bit2 CS
  0x080000C6 [0x63]  direction: 1 = output (5: SIO read, 7: all written)
  0x080000C8 [0x64]  control:   1 = the port can be read back
Protocol (GBATEK "GBA Cart Real-Time Clock"): CS high for a transfer; a command byte 0110 ccc r (sent most
significant bit first), then data bytes, least significant bit first; a bit is set on SIO with SCK low and taken
on the rising edge of SCK. Date and time are BCD: year, month, day, weekday, hour, minute, second.

From the writer every bus cycle is one USB command (0x19 write / 0x1A read), so a full read takes a fraction of
a second. Only the commands below are used."""
import datetime

from .addgame import AddGameError
from .i18n import tr

DATA, DIR, CTRL = 0x62, 0x63, 0x64

CMD_RESET = 0x60
CMD_WRITE_STATUS = 0x62
CMD_READ_STATUS = 0x63
CMD_WRITE_DATETIME = 0x64
CMD_READ_DATETIME = 0x65

STATUS_POWER_LOST = 0x80        # set when the clock lost power (the "internal battery has run dry" case)
STATUS_24H = 0x40


class RTCError(AddGameError):
    pass


class RTC:
    """Bit-banged S-3511 through `bus`, an object with write16(hw, value) and read16(hw) (cart.EZCart)."""

    def __init__(self, bus):
        self.bus = bus

    def _w(self, value):
        self.bus._write16(DATA, value)

    def _begin(self):
        self.bus._write16(CTRL, 1)
        self.bus._write16(DIR, 7)
        self._w(1)                  # CS low, SCK high
        self._w(5)                  # CS high: a transfer starts

    def _end(self):
        self._w(1)                  # CS low
        self.bus._write16(DIR, 0)
        self.bus._write16(CTRL, 0)

    def _send(self, byte, msb_first):
        for i in range(8):
            bit = (byte >> (7 - i) if msb_first else byte >> i) & 1
            self._w(4 | bit << 1)           # SCK low, data
            self._w(5 | bit << 1)           # SCK high: taken

    def _recv(self):
        value = 0
        for i in range(8):
            self._w(4)                      # SCK low
            self._w(5)                      # SCK high
            value |= ((self.bus._read16(DATA) >> 1) & 1) << i
        return value

    def _transfer(self, cmd, out=b'', n_in=0):
        self._begin()
        try:
            self._send(cmd, msb_first=True)
            for b in out:
                self._send(b, msb_first=False)
            got = b''
            if n_in:
                self.bus._write16(DIR, 5)   # SIO becomes an input
                got = bytes(self._recv() for _ in range(n_in))
            return got
        finally:
            self._end()

    # --- public ----------------------------------------------------------------------------------
    def status(self):
        return self._transfer(CMD_READ_STATUS, n_in=1)[0]

    def read(self):
        """(datetime or None, raw 7 bytes). None when the bytes are not a valid date (no clock, or it lost
        power)."""
        raw = self._transfer(CMD_READ_DATETIME, n_in=7)
        return decode(raw), raw

    def set(self, when):
        """Reset the clock (which clears the power-lost flag that games such as Pokemon report as a dead
        battery), set 24-hour mode, then the date and time (a datetime between 2000 and 2099)."""
        self._transfer(CMD_RESET)
        self._transfer(CMD_WRITE_STATUS, out=bytes([STATUS_24H]))
        self._transfer(CMD_WRITE_DATETIME, out=encode(when))


def bcd(n):
    return (n // 10) << 4 | n % 10


def unbcd(b):
    hi, lo = b >> 4, b & 0xF
    if hi > 9 or lo > 9:
        raise ValueError(b)
    return hi * 10 + lo


def encode(when):
    if not 2000 <= when.year <= 2099:
        raise RTCError(tr('El reloj solo admite los años 2000 a 2099.'))
    return bytes([bcd(when.year - 2000), bcd(when.month), bcd(when.day), bcd(when.weekday() + 1) & 0x07,
                  bcd(when.hour), bcd(when.minute), bcd(when.second)])


def decode(raw):
    try:
        y, mo, d = unbcd(raw[0]), unbcd(raw[1] & 0x1F), unbcd(raw[2] & 0x3F)
        h, mi, s = unbcd(raw[4] & 0x3F), unbcd(raw[5] & 0x7F), unbcd(raw[6] & 0x7F)
        return datetime.datetime(2000 + y, mo, d, h, mi, s)
    except ValueError:
        return None
