#include "utils/unity_utils.h"

#include <cstdint>

#include "games/game.h"
#include "games/game_registry.h"
#include "utils/aarch64.h"
#include "utils/log.h"

namespace unideskinput {

using namespace aarch64;

void** UnityUtils::FindInternalCallPointer(void* func) {
  const Game* game = GameRegistry::GetCurrentGame();
  if (game != nullptr && game->IsHoyoGame()) {
    return FindHoyoGameInternalCallPointer(func);
  }

  uint32_t* p = reinterpret_cast<uint32_t*>(func);

  // Skip indirect calls
  while (IsB(*p)) {
    p = GetBranchTarget(p);
  }

  p = FindAdrlString(p, "UnityEngine");
  if (p == nullptr) {
    return nullptr;
  }

  if (IsAdrpLdr(p - 3)) {
    return reinterpret_cast<void**>(GetAdrpLdrTarget(p - 3));
  }

  // Newer Unity version? Confirmed in 2022.3.62
  if (IsAdrpLdr(p - 6)) {
    return reinterpret_cast<void**>(GetAdrpLdrTarget(p - 6));
  }

  return nullptr;
}

void** UnityUtils::FindHoyoGameInternalCallPointer(void* func) {
  uint32_t* p = reinterpret_cast<uint32_t*>(func);

  // Find first ADRL instruction
  while (!IsRet(*p) && !IsAdrl(p)) {
    p++;
  }

  if (!IsAdrl(p)) {
    return nullptr;
  }

  intptr_t base = reinterpret_cast<intptr_t>(GetAdrlTarget(p));
  p += 2;

  if (!IsLdr(*p)) {
    return nullptr;
  }

  intptr_t offset = GetLdrImmediate(*p);

  return reinterpret_cast<void**>(base + offset);
}

void* UnityUtils::FindSetKeyStateFunction(void* entry) {
  constexpr int X19 = 19;
  constexpr int X20 = 20;
  constexpr int SP = 31;

  uint32_t* p = reinterpret_cast<uint32_t*>(entry);

  // Find "MOV W1, #1; BL UnitySetKeyboardKeyState"
  bool found = false;
  while (!IsRet(*p)) {
    if (*p == 0x52800021 && IsBl(*(p + 1))) {
      p = GetBranchTarget(p + 1);
      found = true;
      break;
    }
    p++;
  }
  if (!found) {
    return nullptr;
  }

  // Skip indirect calls
  while (IsB(*p)) {
    p = GetBranchTarget(p);
  }

  // Find previous function: UnitySetKeyState
  for (int i = 0; i < 100; i++) {
    p--;

    if (IsStpPreIndex(*p, X20, X19, SP)) {
      return reinterpret_cast<void*>(p);
    }
  }

  return nullptr;
}

}  // namespace unideskinput
