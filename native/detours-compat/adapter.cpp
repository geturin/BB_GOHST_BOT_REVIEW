#include "detours.h"
#include "../detours4/detours.h"

static_assert(DETOURS_VERSION == 0x4c0c1 && sizeof(void*) == 4,
              "Expected Microsoft Detours 4.0.1 for Win32");

// The old API passes the address by value. Keep the new API's pointer-to-
// pointer alive through commit, when Detours publishes the callable original.
static LONG change(PVOID& address, PVOID replacement, bool attach)
{
    if (!address || !replacement || address == replacement)
        return ERROR_INVALID_PARAMETER;

    LONG status = DetourTransactionBegin();
    if (status != NO_ERROR)
        return status;

    // BB IM owns its existing thread coordination. Don't suspend extra threads
    // here, including when called from a loader callback.
    status = DetourUpdateThread(GetCurrentThread());
    if (status == NO_ERROR)
        status = attach ? DetourAttach(&address, replacement)
                        : DetourDetach(&address, replacement);
    if (status != NO_ERROR) {
        DetourTransactionAbort();
        return status;
    }
    return DetourTransactionCommit();
}

extern "C" PBYTE WINAPI DetourFunction(PBYTE target, PBYTE replacement)
{
    PVOID address = target;
    const LONG status = change(address, replacement, true);
    if (status == NO_ERROR)
        return static_cast<PBYTE>(address);
    SetLastError(status);
    return nullptr;
}

extern "C" BOOL WINAPI DetourRemove(PBYTE original, PBYTE replacement)
{
    PVOID address = original;
    const LONG status = change(address, replacement, false);
    if (status == NO_ERROR)
        return TRUE;
    SetLastError(status);
    return FALSE;
}
