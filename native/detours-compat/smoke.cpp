// Standalone Win32 test using two local arithmetic functions. No game or MOD.
#include "detours.h"
#include <cstdio>

using Arithmetic = int (WINAPI *)(int);
static Arithmetic original;
static volatile int offset = 7;

__declspec(noinline) static int WINAPI add(int x) { return x * 3 + offset; }
__declspec(noinline) static int WINAPI twice(int x) { return 2 * original(x); }

int main()
{
    Arithmetic volatile call = add;
    const PBYTE target = reinterpret_cast<PBYTE>(add);
    const PBYTE replacement = reinterpret_cast<PBYTE>(twice);
    if (call(5) != 22 || DetourFunction(nullptr, replacement) ||
        DetourFunction(target, target) || DetourRemove(nullptr, replacement))
        return 1;
    for (int i = 0; i < 16; ++i) {
        PBYTE saved = DetourFunction(target, replacement);
        if (!saved || saved == target)
            return 2;
        original = reinterpret_cast<Arithmetic>(saved);
        if (original(5) != 22 || call(5) != 44)
            return 3;
        if (!DetourRemove(saved, replacement) || call(5) != 22)
            return 4;
    }
    std::puts("PASS: Win32 Detours adapter, invalid arguments and 16 attach/call/detach cycles.");
    return 0;
}
