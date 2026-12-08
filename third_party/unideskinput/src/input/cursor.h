#pragma once

#include <sys/time.h>

#include "il2cpp/il2cpp_runtime.h"

namespace unideskinput {

using Il2CppRuntime = il2cpp::core::Il2CppRuntime;

enum class CursorLockMode {
  None = 0,
  Locked = 1,
  Confined = 2,
};

class Cursor {
 public:
  static void Initialize(Il2CppRuntime* il2cpp);
  static bool IsVisible();
  static void SetVisible(bool value);
  static CursorLockMode GetLockState();
  static void SetLockState(CursorLockMode mode);
  static void ForceShowCursor();
  static void CancelForceShowCursor();
  static void SyncMacCursorLock();

 private:
  static void SetupInternalCallHooks();
  static void SetupMethodEntryHooks();

  static Il2CppRuntime* il2cpp_;
  static bool is_visible_;
  static CursorLockMode lock_state_;
  static bool force_show_cursor_;
};

}  // namespace unideskinput
