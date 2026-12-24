#include "PIDefines.h"
#include "PIFilter.h"
#include <string.h>
#include <stdio.h>
#include <wchar.h>
#include <windows.h>

static FilterRecord *gFR = NULL;
static HINSTANCE g_hinst = NULL;

static int16 DoStart(void)
{
    int16 width  = (int16)(gFR->filterRect.right - gFR->filterRect.left);
    int16 height = (int16)(gFR->filterRect.bottom - gFR->filterRect.top);
    int16 planes = gFR->planes;
    int y, x, ch;

    gFR->inLoPlane = 0; gFR->inHiPlane = planes - 1;
    gFR->outLoPlane = 0; gFR->outHiPlane = planes - 1;
    gFR->inRect = gFR->filterRect;
    gFR->outRect = gFR->filterRect;

    if (gFR->advanceState() != noErr) return -1;

    for (y = 0; y < height; y++) {
        unsigned char *inp  = (unsigned char *)gFR->inData  + (long)y * gFR->inRowBytes;
        unsigned char *outp = (unsigned char *)gFR->outData + (long)y * gFR->outRowBytes;
        for (x = 0; x < width; x++) {
            for (ch = 0; ch < planes; ch++) {
                outp[ch] = (ch < 3) ? (unsigned char)(255 - inp[ch]) : inp[ch];
            }
            inp += planes; outp += planes;
        }
    }

    memset(&gFR->outRect, 0, sizeof(Rect));
    memset(&gFR->inRect, 0, sizeof(Rect));
    return noErr;
}

DLLExport MACPASCAL void PluginMain(const int16 selector, void *filterRecord, int32 *data, int16 *result)
{
    (void)data;
    if (selector == filterSelectorStart) {
        gFR = (FilterRecord *)filterRecord;
        *result = DoStart();
    }
}

/* Gate B1 第二条目（PiPL 16002）的入口：转灰度（跟第一条的反色明显不同，证两条各自真能点）。 */
static int16 DoStartGray(void)
{
    int16 width  = (int16)(gFR->filterRect.right - gFR->filterRect.left);
    int16 height = (int16)(gFR->filterRect.bottom - gFR->filterRect.top);
    int16 planes = gFR->planes;
    int y, x, ch;

    gFR->inLoPlane = 0; gFR->inHiPlane = planes - 1;
    gFR->outLoPlane = 0; gFR->outHiPlane = planes - 1;
    gFR->inRect = gFR->filterRect;
    gFR->outRect = gFR->filterRect;

    if (gFR->advanceState() != noErr) return -1;

    for (y = 0; y < height; y++) {
        unsigned char *inp  = (unsigned char *)gFR->inData  + (long)y * gFR->inRowBytes;
        unsigned char *outp = (unsigned char *)gFR->outData + (long)y * gFR->outRowBytes;
        for (x = 0; x < width; x++) {
            if (planes >= 3) {
                unsigned char g = (unsigned char)((299 * inp[0] + 587 * inp[1] + 114 * inp[2]) / 1000);
                outp[0] = g; outp[1] = g; outp[2] = g;
                for (ch = 3; ch < planes; ch++) outp[ch] = inp[ch];
            } else {
                for (ch = 0; ch < planes; ch++) outp[ch] = inp[ch];
            }
            inp += planes; outp += planes;
        }
    }

    memset(&gFR->outRect, 0, sizeof(Rect));
    memset(&gFR->inRect, 0, sizeof(Rect));
    return noErr;
}

DLLExport MACPASCAL void PluginMain2(const int16 selector, void *filterRecord, int32 *data, int16 *result)
{
    (void)data;
    if (selector == filterSelectorStart) {
        gFR = (FilterRecord *)filterRecord;
        *result = DoStartGray();
    }
}

/* ---- 随 Affinity 启动（M3.6b） ----
   Affinity 启动时会把 Photoshop 插件（本 .8bf）LoadLibrary 起来。
   DllMain 起一个线程读同目录的 affinity-autostart.txt（UTF-8，一行 = 管理器 exe 的完整路径），
   有就 CreateProcess 把管理器拉起来。没有这个文件 = 开关没开，什么都不做。 */
static void WriteLoadLog(const wchar_t *msg)
{
    wchar_t tmp[MAX_PATH];
    if (!GetTempPathW(MAX_PATH, tmp)) return;
    wchar_t path[MAX_PATH];
    swprintf_s(path, MAX_PATH, L"%saffinity-bridge-load.log", tmp);
    HANDLE h = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) return;
    DWORD w = 0;
    WriteFile(h, msg, (DWORD)(wcslen(msg) * sizeof(wchar_t)), &w, NULL);
    WriteFile(h, L"\r\n", 4, &w, NULL);
    CloseHandle(h);
}

static void TrimCrLf(wchar_t *s)
{
    int n = (int)wcslen(s);
    while (n > 0 && (s[n-1] == L'\r' || s[n-1] == L'\n' || s[n-1] == L' ' || s[n-1] == L'\t')) s[--n] = 0;
}

static DWORD WINAPI AutostartThread(LPVOID param)
{
    (void)param;
    WriteLoadLog(L"dll-attach: loaded by host");
    wchar_t dll[MAX_PATH];
    DWORD n = GetModuleFileNameW(g_hinst, dll, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) return 0;
    wchar_t *slash = wcsrchr(dll, L'\\');
    if (!slash) return 0;
    *slash = 0;
    wchar_t cfg[MAX_PATH];
    swprintf_s(cfg, MAX_PATH, L"%s\\affinity-autostart.txt", dll);
    HANDLE h = CreateFileW(cfg, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) { WriteLoadLog(L"no autostart config"); return 0; }
    char buf[4096];
    DWORD rd = 0;
    ReadFile(h, buf, sizeof(buf) - 1, &rd, NULL);
    CloseHandle(h);
    buf[rd] = 0;
    if (rd >= 3 && (unsigned char)buf[0] == 0xEF && (unsigned char)buf[1] == 0xBB && (unsigned char)buf[2] == 0xBF) {
        memmove(buf, buf + 3, (size_t)rd - 2);
    }
    wchar_t exe[2048];
    if (!MultiByteToWideChar(CP_UTF8, 0, buf, -1, exe, 2048)) return 0;
    TrimCrLf(exe);
    if (!exe[0]) return 0;
    STARTUPINFOW si; ZeroMemory(&si, sizeof(si)); si.cb = sizeof(si);
    PROCESS_INFORMATION pi; ZeroMemory(&pi, sizeof(pi));
    if (CreateProcessW(exe, NULL, NULL, NULL, FALSE, 0, NULL, NULL, &si, &pi)) {
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        WriteLoadLog(L"spawned autostart exe");
    } else {
        WriteLoadLog(L"CreateProcess failed");
    }
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE hinst, DWORD reason, LPVOID reserved)
{
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        g_hinst = hinst;
        DisableThreadLibraryCalls(hinst);
        HANDLE t = CreateThread(NULL, 0, AutostartThread, NULL, 0, NULL);
        if (t) CloseHandle(t);
    }
    return TRUE;
}
