# ezsim: the original EZClient against a simulated writer and cart

- `hook.c` builds a stand-in `zlib.dll` (32-bit, `build.bat`, VS 2019 Build Tools): it forwards the zlib exports
  to `zlib_real.dll` and redirects EZClient's `\\.\Ezw-0` driver calls (DeviceIoControl) to `ezsim.py` over TCP 47321.
- Setup: copy the EZClient 3.26 folder (from the user's own EZClient zip; not in this repo), rename its
  `zlib.dll` to `zlib_real.dll`, put the built `zlib.dll` there.
- Run `py ezsim.py <family> [cart image] [log]`, then start `EZClient.exe` from that folder. No driver is installed.
- See `docs/ezclient-models.md`.
