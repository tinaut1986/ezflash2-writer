"""Run pieces of the original EZClient.exe in an x86 emulator (unicorn) against the ezsim writer + cart.

No window, no driver, no Windows XP: the exe's code is mapped as it is, every imported function is a stub
written here (DeviceIoControl goes to ezsim.Writer), and EZClient's own functions are called directly, e.g.
the flash identification (0x423830) or a device class's methods. Usage from Python:

    emu = EZEmu('EZClient.exe', ezsim.Writer(ezsim.Cart(family, image), log))
    emu.call(0x423830, this=dev, args=[handle_ptr])
"""
import struct

import pefile
from unicorn import Uc, UC_ARCH_X86, UC_MODE_32, UC_HOOK_CODE, UC_HOOK_MEM_UNMAPPED, UcError
from unicorn.x86_const import (UC_X86_REG_EAX, UC_X86_REG_ECX, UC_X86_REG_EDX, UC_X86_REG_ESP, UC_X86_REG_EIP,
                               UC_X86_REG_FS_BASE)

STUBS = 0x10000000
HEAP = 0x20000000
STACK = 0x30000000
TEB = 0x31000000
RET_MAGIC = 0x0FFFF000
FAKE_HANDLE = 0x1234

# name: (number of stack arguments, cleaned by callee (stdcall) or caller (cdecl))
KNOWN = {
    'CreateFileA': (7, True), 'DeviceIoControl': (8, True), 'WaitForSingleObject': (2, True),
    'CancelIo': (1, True), 'CloseHandle': (1, True), 'CreateEventA': (4, True), 'Sleep': (1, True),
    'GetTickCount': (0, True), 'GetLastError': (0, True), 'EnterCriticalSection': (1, True),
    'LeaveCriticalSection': (1, True), 'InitializeCriticalSection': (1, True),
    'DeleteCriticalSection': (1, True), 'SetEvent': (1, True), 'ResetEvent': (1, True),
    '??2@YAPAXI@Z': (1, False), '??3@YAXPAX@Z': (1, False), 'malloc': (1, False), 'free': (1, False),
    'memset': (3, False), 'memcpy': (3, False),
    'MFC42.DLL#823': (1, False), 'MFC42.DLL#825': (1, False),      # operator new / delete
    'MFC42.DLL#540': (0, True), 'MFC42.DLL#800': (0, True),        # CString() / ~CString() (thiscall)
}


class EZEmu:
    def __init__(self, exe, writer, log=print):
        self.writer = writer
        self.log = log
        pe = pefile.PE(exe)
        self.base = pe.OPTIONAL_HEADER.ImageBase
        img = pe.get_memory_mapped_image()
        size = (pe.OPTIONAL_HEADER.SizeOfImage + 0xFFF) & ~0xFFF
        self.uc = uc = Uc(UC_ARCH_X86, UC_MODE_32)
        uc.mem_map(self.base, size)
        uc.mem_write(self.base, img[:size])
        uc.mem_map(0, 0x1000)                       # fs:[0] (SEH chain) with a zero FS base
        uc.mem_map(STUBS, 0x10000)
        uc.mem_map(HEAP, 0x1000000)
        uc.mem_map(STACK, 0x100000)
        uc.mem_map(TEB, 0x1000)
        uc.mem_map(RET_MAGIC, 0x1000)
        self.heap = HEAP + 0x1000
        self.stubs = {}
        n = 0
        for e in pe.DIRECTORY_ENTRY_IMPORT:
            for i in e.imports:
                name = i.name.decode() if i.name else f'{e.dll.decode()}#{i.ordinal}'
                addr = STUBS + 0x10 * n
                n += 1
                self.stubs[addr] = name
                uc.mem_write(addr, b'\xc3')
                uc.mem_write(i.address, struct.pack('<I', addr))
        uc.hook_add(UC_HOOK_CODE, self._on_stub, begin=STUBS, end=STUBS + 0xFFFF)
        uc.hook_add(UC_HOOK_MEM_UNMAPPED, self._on_bad)
        self.ticks = 0

    # --- memory helpers ---
    def alloc(self, n):
        a = self.heap
        self.heap = (self.heap + n + 15) & ~15
        self.uc.mem_write(a, b'\0' * n)
        return a

    def u32(self, a):
        return struct.unpack('<I', self.uc.mem_read(a, 4))[0]

    def w32(self, a, v):
        self.uc.mem_write(a, struct.pack('<I', v & 0xFFFFFFFF))

    # --- imports ---
    def _on_bad(self, uc, access, addr, size, value, data):
        self.log(f'EMU: bad memory access at {addr:08X} (eip {uc.reg_read(UC_X86_REG_EIP):08X})')
        return False

    def _on_stub(self, uc, addr, size, data):
        name = self.stubs.get(addr)
        if name is None:
            return
        esp = uc.reg_read(UC_X86_REG_ESP)
        ret = self.u32(esp)
        nargs, callee = KNOWN.get(name, (None, None))
        if nargs is None:
            self.log(f'EMU: unmodelled import {name} called from {ret:08X}')
            uc.emu_stop()
            self.failed = f'import {name}'
            return
        args = [self.u32(esp + 4 + 4 * k) for k in range(nargs)]
        r = getattr(self, 'imp_' + name.strip('?@').replace('@', '_').replace('.', '_').replace('#', '_'),
                    lambda *a: 0)(*args)
        uc.reg_write(UC_X86_REG_EAX, (r or 0) & 0xFFFFFFFF)
        uc.reg_write(UC_X86_REG_ESP, esp + 4 + (4 * nargs if callee else 0))
        uc.reg_write(UC_X86_REG_EIP, ret)

    def imp_CreateFileA(self, name, *a):
        s = bytes(self.uc.mem_read(name, 64)).split(b'\0')[0].decode(errors='replace')
        self.log(f'EMU: CreateFileA {s}')
        return FAKE_HANDLE if s.lower() == '\\\\.\\ezw-0' else 0xFFFFFFFF

    def imp_DeviceIoControl(self, h, code, inp, inlen, out, outlen, retp, ov):
        from ezsim import BULK_READ, BULK_WRITE
        pipe = self.u32(inp) if inlen >= 4 else None
        if code == BULK_WRITE:
            self.writer.bulk_write(pipe, bytes(self.uc.mem_read(out, outlen)))
            n = outlen
        elif code == BULK_READ:
            data = self.writer.bulk_read(pipe, outlen)
            self.uc.mem_write(out, data)
            n = len(data)
        else:
            self.log(f'EMU: IOCTL {code:X}')
            n = 0
        if retp:
            self.w32(retp, n)
        return 1

    def imp_GetTickCount(self):
        self.ticks += 16
        return self.ticks

    def imp_CreateEventA(self, *a):
        return 0x5678

    def imp_MFC42_DLL_540(self):        # CString::CString(): this -> empty string
        this = self.uc.reg_read(UC_X86_REG_ECX)
        empty = self.alloc(16)
        self.w32(empty, 1)                                  # refs, length, alloc, then the text
        self.w32(this, empty + 12)
        return this

    def imp_MFC42_DLL_823(self, n):     # operator new
        return self.alloc(n)

    def imp_malloc(self, n):
        return self.alloc(n)

    def imp_memset(self, d, c, n):
        self.uc.mem_write(d, bytes([c & 0xFF]) * n)
        return d

    def imp_memcpy(self, d, s, n):
        self.uc.mem_write(d, bytes(self.uc.mem_read(s, n)))
        return d

    # --- calls ---
    def call(self, fn, this=0, args=(), limit=50_000_000):
        """thiscall/stdcall into EZClient: returns eax."""
        uc = self.uc
        sp = STACK + 0xF0000
        for a in reversed(list(args)):
            sp -= 4
            self.w32(sp, a)
        sp -= 4
        self.w32(sp, RET_MAGIC)
        uc.reg_write(UC_X86_REG_ESP, sp)
        uc.reg_write(UC_X86_REG_ECX, this)
        uc.reg_write(UC_X86_REG_EDX, 0)
        self.failed = None
        try:
            uc.emu_start(fn, RET_MAGIC, count=limit)
        except UcError as e:
            self.failed = f'{e} at {uc.reg_read(UC_X86_REG_EIP):08X}'
            self.log(f'EMU: {self.failed}')
        return uc.reg_read(UC_X86_REG_EAX)
