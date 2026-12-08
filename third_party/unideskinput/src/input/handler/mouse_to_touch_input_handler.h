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
  // 供宿主机单元测试直接挂载模拟 icall 缓存槽，无需真实 IL2CPP 运行时。
  MouseToTouchInputHandler(void** get_touch_count_slot,
      void** get_touch_slot,
      std::vector<TouchCallerInfo> callers,
      std::optional<int> finger_id = std::nullopt);
  ~MouseToTouchInputHandler() override;
  void SetKey(KeyCode keycode, bool pressed) override;
  void SetMouseButton(int button, bool pressed) override;
  void SetMousePosition(float x, float y) override;
  void SetMouseMoveDelta(float x, float y) override;
  void SetMouseScrollDelta(float x, float y) override;
  void Tick() override;

  static int GetTouchCount();
  static void GetTouch(int index, UnityEngine::Touch* value);

 private:
  void SetupInternalCallHooks();
  void SetupMethodEntryHooks();
  void CaptureOriginalGetTouchIfResolved();
  int GetOriginalTouchCount() const;
  bool IsAllowedSyntheticCaller(intptr_t addr0, intptr_t addr1) const;

  Il2CppRuntime* il2cpp_ = nullptr;
  static MouseToTouchInputHandler* instance_;
  void** get_touch_count_slot_ = nullptr;
  void** get_touch_slot_ = nullptr;
  void* get_touch_count_original_ = nullptr;
  void* get_touch_original_ = nullptr;
  std::vector<TouchCallerInfo> callers_;
  std::optional<int> finger_id_;
  int touch_count_ = 0;
  int current_frame_ = 0;
  int last_released_frame_ = -1;
  UnityEngine::TouchPhase touch_phase_ = UnityEngine::TouchPhase::Ended;
  float mouse_position_[2]{};
};

}  // namespace unideskinput
