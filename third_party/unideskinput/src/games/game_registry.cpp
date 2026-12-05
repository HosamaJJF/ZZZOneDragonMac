#include "games/game_registry.h"

#include "games/default/default_game.h"
#include "games/game.h"
#include "games/zzz/zzz_game.h"
#include "utils/platform_utils.h"

namespace unideskinput {

namespace {

Game* current_game_ = nullptr;

}  // namespace

Game* GameRegistry::GetCurrentGame() {
  return current_game_;
}

std::unique_ptr<Game> GameRegistry::CreateCurrentGame() {
  const std::string bundle_id = PlatformUtils::GetBundleIdentifier();
  const char* id = bundle_id.c_str();

  std::unique_ptr<Game> game;
  if (ZZZGame::MatchesBundleId(id)) {
    game = std::make_unique<ZZZGame>();
  } else {
    game = std::make_unique<DefaultGame>();
  }

  current_game_ = game.get();
  return game;
}

}  // namespace unideskinput
