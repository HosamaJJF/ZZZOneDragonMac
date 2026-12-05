#pragma once

#include <vector>

#include "games/game.h"
#include "il2cpp/zzz_runtime.h"
#include "input/handler/mouse_to_touch_input_handler.h"

namespace unideskinput {

using il2cpp::zzz::ZZZIl2CppRuntime;

class ZZZGame : public Game {
 public:
  ZZZGame();
  ~ZZZGame() = default;
  static bool MatchesBundleId(const char* bundle_id);
  void InitializeInput() override;
  void InitializePCMode() override;

 private:
  void SetupLayoutPlatformSetting();
  bool PatchLayoutPlatformSetting(void* func);
  void SetupKeyboardBindingSetting();
  void SearchByteSequences();
  std::vector<TouchCallerInfo> GetTouchCallers();

  ZZZIl2CppRuntime* il2cpp_;
  bool byte_sequences_searched_ = false;
  int keyboard_binding_offset_ = -1;
  int input_proxy_offset_ = -1;
};

}  // namespace unideskinput
