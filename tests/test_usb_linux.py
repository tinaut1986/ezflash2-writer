"""The writer on Linux (issue 15), on a made-up USB backend with the kernel's rules: selecting a configuration is
refused (EBUSY) while anyone has the interface claimed, and opening the device without the udev rule gives EACCES.
The rest is the real pyusb."""
import errno
import os
import time
from types import SimpleNamespace as NS

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
import usb.backend
import usb.core

from ezflash2 import cart, usbdev


class LinuxBackend(usb.backend.IBackend):
    def __init__(self):
        self.ids, self.config, self.allowed = usbdev.WARM, 1, True
        self.claimed, self.opened, self.handles = set(), 0, 0
        self.replies = []       # what each read gives, in order; then a timeout
        self.sent = []

    def enumerate_devices(self):
        return iter([1])

    def get_device_descriptor(self, dev):
        return NS(bLength=18, bDescriptorType=1, bcdUSB=0x110, bDeviceClass=0, bDeviceSubClass=0, bDeviceProtocol=0,
                  bMaxPacketSize0=64, idVendor=self.ids[0], idProduct=self.ids[1], bcdDevice=1, iManufacturer=0,
                  iProduct=0, iSerialNumber=0, bNumConfigurations=1, address=1, bus=1, port_number=1,
                  port_numbers=(1,), speed=2)

    def get_configuration_descriptor(self, dev, config):
        if config:
            raise IndexError(config)
        return NS(bLength=9, bDescriptorType=2, wTotalLength=0, bNumInterfaces=1, bConfigurationValue=1,
                  iConfiguration=0, bmAttributes=0x80, bMaxPower=50, extra_descriptors=[])

    def get_interface_descriptor(self, dev, intf, alt, config):
        if intf or alt:
            raise IndexError(intf)
        return NS(bLength=9, bDescriptorType=4, bInterfaceNumber=0, bAlternateSetting=0, bNumEndpoints=4,
                  bInterfaceClass=255, bInterfaceSubClass=0, bInterfaceProtocol=0, iInterface=0, extra_descriptors=[])

    def get_endpoint_descriptor(self, dev, ep, intf, alt, config):
        return NS(bLength=7, bDescriptorType=5, bEndpointAddress=(0x82, 0x02, 0x84, 0x04)[ep], bmAttributes=2,
                  wMaxPacketSize=64, bInterval=0, bRefresh=0, bSynchAddress=0, extra_descriptors=[])

    def open_device(self, dev):
        if not self.allowed:
            raise usb.core.USBError('Access denied (insufficient permissions)', -3, errno.EACCES)
        self.opened += 1
        self.handles += 1
        return self.handles

    def close_device(self, handle):
        self.opened -= 1
        self.claimed.discard(handle)

    def set_configuration(self, handle, value):
        if self.claimed:
            raise usb.core.USBError('Resource busy', -6, errno.EBUSY)
        self.config = value

    def get_configuration(self, handle):
        return self.config

    def claim_interface(self, handle, intf):
        if self.claimed - {handle}:
            raise usb.core.USBError('Resource busy', -6, errno.EBUSY)
        self.claimed.add(handle)

    def release_interface(self, handle, intf):
        self.claimed.discard(handle)

    def bulk_write(self, handle, ep, intf, data, timeout):
        self.sent.append(bytes(data))
        return len(data)

    def bulk_read(self, handle, ep, intf, buff, timeout):
        if not self.replies:
            raise usb.core.USBTimeoutError('Operation timed out', -7, errno.ETIMEDOUT)
        data = self.replies.pop(0)
        buff[:len(data)] = type(buff)('B', data)
        return len(data)

    def ctrl_transfer(self, handle, *args):
        return 0


@pytest.fixture
def linux(monkeypatch):
    b = LinuxBackend()
    monkeypatch.setattr(usbdev, 'backend', lambda: b)
    monkeypatch.setattr(usbdev, 'product_name', lambda dev: usbdev.OPEN_PRODUCT)
    return b


def test_failed_detection_lets_go_of_the_writer(linux, monkeypatch):
    def broken(h, again):
        raise IndexError('index out of range')
    monkeypatch.setattr(cart, 'describe_header', broken)
    linux.replies = [bytes(256)] * 2
    with pytest.raises(IndexError):
        with cart.EZCart():
            pass
    assert not linux.claimed and not linux.opened
    usbdev.Writer().release()       # and the next job can use it


def test_writer_is_configured_only_when_it_is_not(linux):
    w = usbdev.Writer()
    w.cmd(b'\x05')
    assert linux.claimed
    usbdev.Writer().release()       # was "Resource busy" while the first one is open
    w.release()
    linux.config = 0
    usbdev.Writer().release()
    assert linux.config == 1


def test_short_read_is_asked_for_again(linux):
    good = bytes(range(256))
    w = usbdev.Writer()
    linux.replies = [b'', good]     # an empty packet first; _drain takes the late data
    with pytest.raises(usb.core.USBError) as e:
        w.read(0, 256)              # nothing left for the second try: a USB error, not short data
    assert isinstance(e.value, usb.core.USBTimeoutError)
    w.release()

    class Drained(usbdev.Writer):
        def _drain(self):
            pass
    w = Drained()
    linux.replies = [good[:64], good]
    assert w.read(0, 256) == good
    assert w.short_reads == [(0, 64, 256)]
    linux.replies = [good[:64], good[:64]]
    with pytest.raises(usb.core.USBError) as e:
        w.read(0, 256)
    assert e.value.errno == errno.EIO


def test_error_kinds():
    from ezflash2.gui import usb_error_kind
    denied = usb.core.USBError('Access denied (insufficient permissions)', -3, errno.EACCES)
    assert usb_error_kind(denied, 'linux') == 'denied'
    assert usb_error_kind(denied, 'win32') == 'busy'
    assert usb_error_kind(usb.core.USBError('Resource busy', -6, errno.EBUSY), 'linux') == 'busy'
    assert usb_error_kind(usb.core.USBError('Pipe error', -9, errno.EPIPE), 'linux') == 'usb'


def test_no_permission_is_told_once(linux, monkeypatch, tmp_path):
    """The real window and worker, with a cold writer nobody may open: one message, not one per poll."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox
    from ezflash2 import firmware, gui
    app = QApplication.instance() or QApplication([])
    ini = QSettings(str(tmp_path / 'settings.ini'), QSettings.IniFormat)
    for k, v in (('language', 'en'), ('check_updates', False), ('snap_dir', str(tmp_path))):
        ini.setValue(k, v)
    monkeypatch.setattr(gui.paths, 'settings', lambda: ini)
    linux.ids, linux.allowed = usbdev.COLD, False
    shown, tries = [], []
    monkeypatch.setattr(QMessageBox, 'exec', lambda box: shown.append(box.text()))
    monkeypatch.setattr(QMessageBox, 'warning', lambda *a: shown.append(a[-1]))
    kind = gui.usb_error_kind
    monkeypatch.setattr(gui, 'usb_error_kind', lambda e: kind(e, 'linux'))
    monkeypatch.setattr(firmware, 'load', lambda which: tries.append(1) or [(0, b'\0')])
    w = gui.MainWindow()
    try:
        w.poll.setInterval(20)
        end = time.monotonic() + 3.5        # tries at 0 s and 2 s; the next one waits 4 s more
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.005)
        assert w.state == 'denied'
        assert len(tries) == 2
        assert len(shown) == 1 and '60-ezflash2-writer.rules' in shown[0]
    finally:
        w.poll.stop()
        w.close()
