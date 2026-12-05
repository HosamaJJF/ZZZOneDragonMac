#include "games/game.h"

#include "settings/plugin_settings_ui.h"
#include "utils/log.h"
#include "utils/platform_utils.h"

namespace unideskinput {

Game::Game() = default;

PluginSettings Game::GetDefaultSettings() const {
  return PluginSettings();
}

void Game::Initialize() {
  PluginSettingsStore::GetInstance().Load(GetDefaultSettings());
  InitializeInput();
  InitializePCMode();
  PluginSettingsUi::Initialize();
}

void Game::SetIl2CppRuntime(std::unique_ptr<Il2CppRuntime> il2cpp) {
  il2cpp_ = std::move(il2cpp);
}

Il2CppRuntime* Game::GetIl2CppRuntime() const {
  return il2cpp_.get();
}

bool Game::IsHoyoGame() const {
  return is_hoyo_game_;
}

float Game::GetStartupDelay() const {
  return startup_delay_;
}

const std::string& Game::GetUnityLibraryPath() {
  if (!unity_library_path_resolved_) {
    unity_library_path_resolved_ = true;
    unity_library_path_ = PlatformUtils::GetUnityLibraryPath();
    if (unity_library_path_.empty()) {
      LogError("Unity library path is empty");
    }
  }
  return unity_library_path_;
}

void Game::SetIsHoyoGame(bool is_hoyo_game) {
  is_hoyo_game_ = is_hoyo_game;
}

void Game::SetStartupDelay(float seconds) {
  startup_delay_ = seconds;
}

}  // namespace unideskinput
