#pragma once
#include <windows.h>

// Win32 signatures used by BB IM. Implementation in adapter.cpp.
extern "C" PBYTE WINAPI DetourFunction(PBYTE target, PBYTE replacement);
extern "C" BOOL WINAPI DetourRemove(PBYTE original, PBYTE replacement);
