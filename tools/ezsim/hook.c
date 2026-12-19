/* Stand-in zlib.dll for EZClient: forwards every zlib export to zlib_real.dll (zlib.def) and, when loaded,
   patches EZClient's import table so that opening the writer (\\.\Ezw-0, \\.\ez321000) gives a fake handle
   and every DeviceIoControl on it goes over TCP to the Python simulator (ezsim.py, 127.0.0.1:47321).
   Request: u32 code, u32 inlen, u32 outlen, in bytes, out bytes. Reply: u32 ok, u32 nret, nret bytes. */
#include <winsock2.h>
#include <windows.h>
#include <string.h>
#include "fwd.h"
#pragma comment(lib, "ws2_32.lib")

static HANDLE fake = NULL;
static SOCKET sock = INVALID_SOCKET;
static CRITICAL_SECTION lock;

static int sendall(const char *p, int n) { while (n > 0) { int r = send(sock, p, n, 0); if (r <= 0) return 0; p += r; n -= r; } return 1; }
static int recvall(char *p, int n) { while (n > 0) { int r = recv(sock, p, n, 0); if (r <= 0) return 0; p += r; n -= r; } return 1; }

static int connect_sim(void) {
    struct sockaddr_in a;
    WSADATA w;
    if (sock != INVALID_SOCKET) return 1;
    WSAStartup(MAKEWORD(2, 2), &w);
    sock = socket(AF_INET, SOCK_STREAM, 0);
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET; a.sin_port = htons(47321); a.sin_addr.s_addr = htonl(0x7F000001);
    if (connect(sock, (struct sockaddr *)&a, sizeof a) != 0) { closesocket(sock); sock = INVALID_SOCKET; return 0; }
    return 1;
}

static void note(const char *kind, const char *text) {
    DWORD hdr[3];
    int n = (int)strlen(text);
    EnterCriticalSection(&lock);
    if (connect_sim()) {
        hdr[0] = 0xFFFFFFFF; hdr[1] = n; hdr[2] = 0;
        sendall((char *)hdr, 12); sendall(text, n);
        recvall((char *)hdr, 8);
    }
    LeaveCriticalSection(&lock);
    (void)kind;
}

static HANDLE WINAPI my_CreateFileA(LPCSTR name, DWORD acc, DWORD share, LPSECURITY_ATTRIBUTES sa, DWORD disp, DWORD flags, HANDLE tmpl) {
    if (name && (lstrcmpiA(name, "\\\\.\\Ezw-0") == 0 || lstrcmpiA(name, "\\\\.\\ez321000") == 0)) {
        note("open", name);
        if (lstrcmpiA(name, "\\\\.\\Ezw-0") != 0) { SetLastError(ERROR_FILE_NOT_FOUND); return INVALID_HANDLE_VALUE; }
        if (!fake) fake = CreateEventA(NULL, TRUE, FALSE, NULL);
        return fake;
    }
    return CreateFileA(name, acc, share, sa, disp, flags, tmpl);
}

static BOOL WINAPI my_DeviceIoControl(HANDLE h, DWORD code, LPVOID in, DWORD inlen, LPVOID out, DWORD outlen, LPDWORD ret, LPOVERLAPPED ov) {
    DWORD hdr[3], rep[2];
    BOOL ok = FALSE;
    if (h != fake || !fake) return DeviceIoControl(h, code, in, inlen, out, outlen, ret, ov);
    EnterCriticalSection(&lock);
    if (connect_sim()) {
        hdr[0] = code; hdr[1] = inlen; hdr[2] = outlen;
        if (sendall((char *)hdr, 12) && (!inlen || sendall((char *)in, inlen)) && (!outlen || sendall((char *)out, outlen))
            && recvall((char *)rep, 8)) {
            if (rep[1] > outlen) rep[1] = outlen;
            if (rep[1]) recvall((char *)out, rep[1]);
            if (ret) *ret = rep[1];
            ok = rep[0] != 0;
        }
    }
    LeaveCriticalSection(&lock);
    if (ov && ov->hEvent) SetEvent(ov->hEvent);
    if (!ok) SetLastError(ERROR_GEN_FAILURE);
    return ok;
}

static BOOL WINAPI my_CloseHandle(HANDLE h) { return h == fake ? TRUE : CloseHandle(h); }
static BOOL WINAPI my_CancelIo(HANDLE h) { return h == fake ? TRUE : CancelIo(h); }

static void patch(HMODULE mod, const char *dll, const char *fn, void *to) {
    BYTE *base = (BYTE *)mod;
    IMAGE_NT_HEADERS *nt = (IMAGE_NT_HEADERS *)(base + ((IMAGE_DOS_HEADER *)base)->e_lfanew);
    IMAGE_IMPORT_DESCRIPTOR *d = (IMAGE_IMPORT_DESCRIPTOR *)(base + nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT].VirtualAddress);
    FARPROC real = GetProcAddress(GetModuleHandleA(dll), fn);
    for (; d->Name; d++) {
        IMAGE_THUNK_DATA *t = (IMAGE_THUNK_DATA *)(base + d->FirstThunk);
        if (lstrcmpiA((char *)(base + d->Name), dll) != 0) continue;
        for (; t->u1.Function; t++) {
            if ((FARPROC)t->u1.Function == real) {
                DWORD old;
                VirtualProtect(&t->u1.Function, sizeof(void *), PAGE_READWRITE, &old);
                t->u1.Function = (DWORD_PTR)to;
                VirtualProtect(&t->u1.Function, sizeof(void *), old, &old);
            }
        }
    }
}

BOOL WINAPI DllMain(HINSTANCE inst, DWORD why, LPVOID r) {
    if (why == DLL_PROCESS_ATTACH) {
        HMODULE exe = GetModuleHandleA(NULL);
        InitializeCriticalSection(&lock);
        patch(exe, "KERNEL32.dll", "CreateFileA", my_CreateFileA);
        patch(exe, "KERNEL32.dll", "DeviceIoControl", my_DeviceIoControl);
        patch(exe, "KERNEL32.dll", "CloseHandle", my_CloseHandle);
        patch(exe, "KERNEL32.dll", "CancelIo", my_CancelIo);
    }
    (void)inst; (void)r;
    return TRUE;
}
