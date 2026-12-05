#pragma once

#include <cstdint>

namespace unideskinput {

class AssembleUtils {
 public:
  static void* FindFirstADRLTarget(void* func);
  static void* FindFirstADRTarget(void* func);
  static void* FindFirstBLTarget(void* func);
  static void* FindFirstBTarget(void* func);
  static void* FindSwitchCase(void* func, int index);
  static void* FindFirstBL(void* func, void* target, int limit);
  static bool IsBL(void* func, void* target);
  static void* SkipIndirectCalls(void* func);
  static void Redirect(void* func, void* hook_func);
};

}  // namespace unideskinput
