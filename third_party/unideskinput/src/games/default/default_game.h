#pragma once

#include "games/game.h"

namespace unideskinput {

// Fallback for games without a dedicated implementation. It runs the stock
// Il2CppRuntimeBase with both input backends enabled, so a game that follows
// the common Unity layout works without extra code.
class DefaultGame : public Game {
 public:
  DefaultGame();
  ~DefaultGame() = default;
  void InitializeInput() override;
  void InitializePCMode() override;
};

}  // namespace unideskinput
