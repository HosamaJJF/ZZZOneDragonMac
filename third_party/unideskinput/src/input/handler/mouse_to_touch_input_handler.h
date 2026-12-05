#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>
#include <vector>

#include "il2cpp/il2cpp_runtime.h"
#include "input/handler/input_handler.h"

namespace unideskinput {

using Il2CppRuntime = il2cpp::core::Il2CppRuntime;
namespace UnityEngine = il2cpp::core::UnityEngine;

struct TouchCallerInfo {
  intptr_t addr;
  size_t size;
  int depth;
};

class MouseToTouchInputHandler : public InputHandler {
 public:
  MouseToTouchInputHandler(Il2CppRuntime* il2cpp,
      std::vector<TouchCallerInfo> callers,
      std::optional<int> finger_id = std::nullopt);
  ~MouseToTouchInputHandler() = default;
  void SetKey(KeyCode keycode, bool pressed);
  void SetMouseButton(int button, bool pressed);
  void SetMousePosition(float x, float y);
  void SetMouseMoveDelta(float x, float y);
  void SetMouseScrollDelta(float x, float y);
  void Tick();

 private:
  void SetupInternalCallHooks();
  void SetupMethodEntryHooks();

  static int GetTouchCount();
  static void GetTouch(int index, UnityEngine::Touch* value);

  Il2CppRuntime* il2cpp_ = nullptr;
  static MouseToTouchInputHandler* instance_;
  std::vector<TouchCallerInfo> callers_;
  std::optional<int> finger_id_;
  int touch_count_ = 0;
  int current_frame_ = 0;
  int last_released_frame_ = -1;
  UnityEngine::TouchPhase touch_phase_ = UnityEngine::TouchPhase::Ended;
  float mouse_position_[2]{};
};

}  // namespace unideskinput
