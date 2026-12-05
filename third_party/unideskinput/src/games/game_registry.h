#pragma once

#include <memory>

namespace unideskinput {

class Game;

class GameRegistry {
 public:
  static Game* GetCurrentGame();
  static std::unique_ptr<Game> CreateCurrentGame();
};

}  // namespace unideskinput
