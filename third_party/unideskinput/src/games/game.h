#pragma once

#include <memory>
#include <string>

#include "il2cpp/il2cpp_runtime.h"
#include "settings/plugin_settings.h"

namespace unideskinput {

using Il2CppRuntime = il2cpp::core::Il2CppRuntime;

class Game {
 public:
  Game();

  virtual ~Game() = default;

  void Initialize();

  Il2CppRuntime* GetIl2CppRuntime() const;
  bool IsHoyoGame() const;
  float GetStartupDelay() const;
  const std::string& GetUnityLibraryPath();

 protected:
  virtual void InitializeInput() = 0;
  virtual void InitializePCMode() = 0;
  // Settings the game suggests when the user has not changed them yet.
  virtual PluginSettings GetDefaultSettings() const;

  // Call these before creating the IL2CPP runtime; the library path is
  // resolved on first use.
  void SetIsHoyoGame(bool is_hoyo_game);
  void SetStartupDelay(float seconds);

  void SetIl2CppRuntime(std::unique_ptr<Il2CppRuntime> il2cpp);

  template <typename T>
  T* GetIl2CppRuntime() const {
    return static_cast<T*>(il2cpp_.get());
  }

 private:
  std::unique_ptr<Il2CppRuntime> il2cpp_;
  bool is_hoyo_game_ = false;
  float startup_delay_ = 1.0f;
  bool unity_library_path_resolved_ = false;
  std::string unity_library_path_;
};

}  // namespace unideskinput
