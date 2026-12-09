#pragma once

#include "il2cpp/il2cpp_runtime.h"
#include "input/handler/input_handler.h"

namespace unideskinput {

using Il2CppRuntime = il2cpp::core::Il2CppRuntime;
namespace UnityEngine = il2cpp::core::UnityEngine;

class InputSystemInputHandler : public InputHandler {
 public:
  InputSystemInputHandler(Il2CppRuntime* il2cpp);
  ~InputSystemInputHandler() = default;
  void SetKey(KeyCode keycode, bool pressed) override;
  void SetMouseButton(int button, bool pressed) override;
  void SetMousePosition(float x, float y) override;
  void SetMouseMoveDelta(float x, float y) override;
  void SetMouseScrollDelta(float x, float y) override;
  void FlushMousePosition() override;
  void Tick() override;

  // 若初始化抢跑于 Unity InputSystem.s_Manager 创建之前，支持幂等补建 Mouse/Keyboard 设备。
  bool EnsureDevices();
  bool AreDevicesReady() const { return mouse_ != nullptr && keyboard_ != nullptr; }
  bool HasMouseDevice() const { return mouse_ != nullptr; }
  bool HasKeyboardDevice() const { return keyboard_ != nullptr; }

  static constexpr int kRetryIntervalTicks = 12;

 private:
  void QueueKeyboardEvent();
  void QueueMouseEvent();

  Il2CppRuntime* il2cpp_;
  void* mouse_ = nullptr;
  void* keyboard_ = nullptr;
  UnityEngine::MouseState mouse_state_{};
  UnityEngine::KeyboardState keyboard_state_{};
  bool mouse_position_inited_ = false;
  bool devices_ready_logged_ = false;
  int retry_tick_count_ = 0;
};

}  // namespace unideskinput
