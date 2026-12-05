#include "games/default/default_game.h"

#include "input/input_manager.h"

namespace unideskinput {

DefaultGame::DefaultGame() {
  SetIl2CppRuntime(
      std::make_unique<il2cpp::core::Il2CppRuntimeBase>(GetUnityLibraryPath()));
}

void DefaultGame::InitializeInput() {
  InputConfiguration configuration;
  configuration.enable_input_system_input = true;
  configuration.enable_legacy_input = true;
  configuration.resolution_may_change = true;
  InputManager::GetInstance().Initialize(GetIl2CppRuntime(), configuration);
}

void DefaultGame::InitializePCMode() {
  // Nothing to patch: no game-specific pc mode setup is known yet.
}

}  // namespace unideskinput
