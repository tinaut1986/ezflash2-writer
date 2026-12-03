# Third-party notices

EZ-Flash II Writer is MIT licensed (see `LICENSE`). The packages built from it also contain, or the app uses,
the following works under their own licences. None of their code is modified.

| Work | Licence | Where | Source |
|---|---|---|---|
| Qt for Python (PySide6, shiboken6) and Qt 6 | LGPL-3.0 | All packages, as separate libraries that can be replaced | https://doc.qt.io/qtforpython/ , https://code.qt.io/ |
| libusb (through libusb-package) | LGPL-2.1 | All packages, as a separate library | https://github.com/libusb/libusb |
| pyusb | BSD-3-Clause | All packages | https://github.com/pyusb/pyusb |
| certifi (Mozilla CA bundle) | MPL-2.0 | All packages | https://github.com/certifi/python-certifi |
| Python | PSF License | All packages | https://www.python.org/ |
| wdi-simple (libwdi, commit 30df0c0) | LGPL-3.0 | Windows installer only, a separate program in `driver\`. Built from libwdi's source with only its build settings changed (WinUSB only, no ARM64 helper): `packaging/driver/build_wdi_simple.ps1` | https://github.com/pbatard/libwdi |
| WinUSB co-installers (WdfCoInstaller01011.dll, winusbcoinstaller2.dll) | Microsoft WDK 8.0 redistributable components | Inside wdi-simple, which writes them next to the driver it prepares | https://go.microsoft.com/fwlink/p/?LinkID=253170 |
| DejaVu fonts (rasterised into the GBA loader's menu) | Bitstream Vera / Arev font licence | `loader/source/font_data.c`, `ezflash2/own_loader.gba` | https://dejavu-fonts.github.io/ |

Game names, details and pictures shown by the app come from libretro-database and libretro-thumbnails. They
are downloaded at run time when the user turns the option on; none of it is part of the packages.

Free EZ Tool (J. Panczyk, GPLv2, https://freezetool.sourceforge.net/) was used to confirm the writer's USB
protocol; none of its code or data is in this project.

EZClient's own firmware and drivers are not distributed: the app extracts the firmware from the user's copy.
Game Boy Advance is a trademark of Nintendo. This project is not affiliated with Nintendo or EZ-Flash.
