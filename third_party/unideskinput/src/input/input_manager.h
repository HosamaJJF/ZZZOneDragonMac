#pragma once

#include <cstdint>
#include <memory>
#include <set>
#include <vector>

#include "il2cpp/il2cpp_runtime.h"
#include "input/input_configuration.h"
#include "input/source/input_source.h"
#include "input/handler/input_handler.h"
#include "input/source/keyboard_input_source.h"
#include "input/source/mouse_input_source.h"
#include "input/source/mouse_scroll_input_source.h"

namespace unideskinput {

using Il2CppRuntime = il2cpp::core::Il2CppRuntime;
class InputSystemInputHandler;

class InputManager : public InputSourceListener {
 public:
  static InputManager& GetInstance();

  void Initialize(Il2CppRuntime* il2cpp,
      const InputConfiguration& configuration);
  void AddInputHandler(std::unique_ptr<InputHandler> handler);
  void Tick();
  void SetKeyboardInputEnable(bool enable);
  void SetMouseInputEnable(bool enable);
  void SetMouseScrollSource(MouseScrollSource source);
  void SetMouseSource(MouseSource source);
  void SetKeyboardSource(KeyboardSource source);

  // UIKit / 触控板 / 多点触控指针桥接接口（供 UnityView+Swizzling 与 Hover 回调调用）。
  void OnPointerPositionFromView(float x, float y, bool emit_delta_if_no_host_monitor = false);
  void OnPointerButtonFromView(int button, bool pressed);
  void SetDirectTouchActive(bool active);
  bool HasActiveDirectTouch() const;
  void SetHostPointerEventMonitorActive(bool active);
  bool IsHostPointerEventMonitorActive() const { return host_pointer_monitor_active_; }
  void ReleaseAllPhysicalButtons();
  void SetFocusedForTest(bool focused);

  // Automation injection API (runs even when the game window is unfocused).
  void SetAutomationActive(bool active);
  bool IsAutomationActive() const { return automation_active_; }
  bool IsInitialized() const { return il2cpp_ != nullptr; }
  bool IsInputSystemReady() const;
  bool EnsureInputSystemReady();
  bool IsFocused() const { return is_focused_; }
  Il2CppRuntime* GetIl2CppRuntime() const { return il2cpp_; }
  void InjectKey(KeyCode keycode, bool pressed);
  void InjectMousePosition(float x, float y);
  void InjectMouseButton(int button, bool pressed);
  void InjectMouseMoveDelta(float delta_x, float delta_y);
  void InjectMouseScroll(float delta_x, float delta_y);
  void CenterMousePosition();
  void ReleaseAllInjected();

 private:
  InputManager() = default;
  ~InputManager() = default;
  void OnKeyChanged(KeyCode keycode, bool pressed) override;
  void OnMouseButtonChanged(int button, bool pressed) override;
  void OnMousePositionChanged(float x, float y) override;
  void OnMouseMoved(float delta_x, float delta_y) override;
  void OnMouseScroll(float delta_x, float delta_y) override;
  void ApplyPhysicalMouseButton(int button, bool pressed, bool allow_during_direct_touch);
  void PushPhysicalMousePosition(float x, float y);
  void CheckResolutionChanged();
  void NotifyResolutionChanged();
  void OnWindowFocusChanged(bool focused);

  std::vector<std::unique_ptr<InputSource>> input_sources_;
  // Owned by input_sources_; kept typed for the source APIs.
  MouseScrollInputSource* mouse_scroll_input_source_ = nullptr;
  MouseInputSource* mouse_input_source_ = nullptr;
  KeyboardInputSource* keyboard_input_source_ = nullptr;
  std::vector<std::unique_ptr<InputHandler>> input_handlers_;
  // Owned by input_handlers_; non-null when InputSystem input is enabled.
  InputSystemInputHandler* input_system_handler_ = nullptr;
  bool enable_keyboard_input_ = true;
  bool enable_mouse_input_ = true;
  bool is_focused_ = true;
  bool automation_active_ = false;
  bool host_pointer_monitor_active_ = false;
  bool direct_touch_active_ = false;
  uint64_t direct_touch_release_ns_ = 0;
  bool has_physical_mouse_pos_ = false;
  float physical_mouse_x_ = 0.0f;
  float physical_mouse_y_ = 0.0f;
  uint16_t physical_mouse_buttons_mask_ = 0;
  uint16_t injected_mouse_buttons_mask_ = 0;
  bool has_injected_mouse_pos_ = false;
  float injected_mouse_x_ = 0.0f;
  float injected_mouse_y_ = 0.0f;
  std::set<int> injected_keys_;
  std::set<int> injected_mouse_buttons_;
  Il2CppRuntime* il2cpp_ = nullptr;
  int last_render_width_ = 0;
  int last_render_height_ = 0;
  float base_scroll_sensitivity_ = 1.0f;
};

}  // namespace unideskinput
