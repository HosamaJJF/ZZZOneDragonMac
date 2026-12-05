#pragma once

#include <cstdint>

namespace unideskinput {

class UnityUtils {
 public:
  static void** FindInternalCallPointer(void* func);
  static void** FindHoyoGameInternalCallPointer(void* func);
  static void* FindSetKeyStateFunction(void* entry);
};

}  // namespace unideskinput
