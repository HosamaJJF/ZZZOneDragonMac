#include "input/input_manager.h"

#include <chrono>
#include <cmath>

#include "input/cursor.h"
#include "input/handler/input_system_input_handler.h"
#include "input/handler/legacy_input_handler.h"
#include "settings/plugin_settings.h"
#include "utils/platform_utils.h"
#include "utils/task_utils.h"

namespace unideskinput {

namespace {

uint64_t SteadyNowNs() {
  return static_cast<uint64_t>(
      std::chrono::duration_cast<std::chrono::nanoseconds>(
          std::chrono::steady_clock::now().time_since_epoch())
          .count());
}

// 直接触控抬手后的极短去抖窗口（50ms），避免触屏驱动延迟合成的鼠标左键按下造成双击。
constexpr uint64_t kDirectTouchDebounceNs = 50ULL * 1000ULL * 1000ULL;

}  // namespace

InputManager& InputManager::GetInstance() {
  static InputManager instance;
  return instance;
}

void InputManager::Initialize(Il2CppRuntime* il2cpp,
    const InputConfiguration& configuration) {
  il2cpp_ = il2cpp;
  base_scroll_sensitivity_ = configuration.base_scroll_sensitivity;

  Cursor::Initialize(il2cpp);

  input_system_handler_ = nullptr;
  if (configuration.enable_input_system_input) {
    auto handler = std::make_unique<InputSystemInputHandler>(il2cpp);
    input_system_handler_ = handler.get();
    input_handlers_.push_back(std::move(handler));
  }

  if (configuration.enable_legacy_input) {
    input_handlers_.push_back(std::make_unique<LegacyInputHandler>(il2cpp,
        configuration.enable_legacy_keyboard, configuration.mouse_x_axis_name,
        configuration.mouse_y_axis_name));
  }

  const PluginSettings& settings = PluginSettingsStore::GetInstance().Get();

  auto mouse_scroll_input_source = std::make_unique<MouseScrollInputSource>(
      settings.mouse_scroll_source);
  mouse_scroll_input_source_ = mouse_scroll_input_source.get();
  input_sources_.push_back(std::move(mouse_scroll_input_source));

  auto mouse_input_source = std::make_unique<MouseInputSource>(
      settings.mouse_source, il2cpp);
  mouse_input_source_ = mouse_input_source.get();
  input_sources_.push_back(std::move(mouse_input_source));

  auto keyboard_input_source = std::make_unique<KeyboardInputSource>(
      settings.keyboard_source);
  keyboard_input_source_ = keyboard_input_source.get();
  input_sources_.push_back(std::move(keyboard_input_source));
  for (const auto& source : input_sources_) {
    source->SetListener(this);
  }

  if (configuration.resolution_may_change) {
    TaskUtils::RunRepeatedTask("check_resolution", 1.0f, [this]() {
      CheckResolutionChanged();
    });
  }

  PlatformUtils::AddWindowFocusMonitor([this](bool focused) {
    OnWindowFocusChanged(focused);
  });

  is_focused_ = PlatformUtils::IsWindowFocused();
  if (!is_focused_) {
    Cursor::ForceShowCursor();
  }
}

void InputManager::AddInputHandler(std::unique_ptr<InputHandler> handler) {
  if (handler != nullptr) {
    input_handlers_.push_back(std::move(handler));
  }
}

bool InputManager::IsInputSystemReady() const {
  if (input_system_handler_ == nullptr) {
    return true;
  }
  return input_system_handler_->AreDevicesReady();
}

bool InputManager::EnsureInputSystemReady() {
  if (input_system_handler_ == nullptr) {
    return true;
  }
  return input_system_handler_->EnsureDevices();
}

void InputManager::Tick() {
  if (PlatformUtils::IsMac()) {
    const bool focused = PlatformUtils::IsWindowFocused();
    if (focused != is_focused_) {
      OnWindowFocusChanged(focused);
    }
    Cursor::SyncMacCursorLock();
  }
  for (auto& handler : input_handlers_) {
    handler->Tick();
  }
}

void InputManager::SetKeyboardInputEnable(bool enable) {
  enable_keyboard_input_ = enable;
}

void InputManager::SetMouseInputEnable(bool enable) {
  enable_mouse_input_ = enable;
}

void InputManager::SetMouseScrollSource(MouseScrollSource source) {
  if (mouse_scroll_input_source_ != nullptr) {
    mouse_scroll_input_source_->SetSource(source);
  }
}

void InputManager::SetMouseSource(MouseSource source) {
  if (mouse_input_source_ != nullptr) {
    mouse_input_source_->SetSource(source);
  }
}

void InputManager::SetKeyboardSource(KeyboardSource source) {
  if (keyboard_input_source_ != nullptr) {
    keyboard_input_source_->SetSource(source);
  }
}

void InputManager::OnWindowFocusChanged(bool focused) {
  is_focused_ = focused;
  if (focused) {
    Cursor::CancelForceShowCursor();
  } else {
    direct_touch_active_ = false;
    direct_touch_release_ns_ = 0;
    ReleaseAllPhysicalButtons();
    Cursor::ForceShowCursor();
  }
}

void InputManager::CheckResolutionChanged() {
  int render_width = il2cpp_->UnityEngine_Screen_GetWidth();
  int render_height = il2cpp_->UnityEngine_Screen_GetHeight();

  if (render_width != last_render_width_ || render_height != last_render_height_) {
    NotifyResolutionChanged();
  }

  last_render_width_ = render_width;
  last_render_height_ = render_height;
}

void InputManager::NotifyResolutionChanged() {
  for (const auto& source : input_sources_) {
    source->OnResolutionChanged();
  }
}

void InputManager::OnKeyChanged(KeyCode keycode, bool pressed) {
  if (!is_focused_ || !enable_keyboard_input_) {
    return;
  }
  for (const auto& handler : input_handlers_) {
    handler->SetKey(keycode, pressed);
  }
}

void InputManager::SetDirectTouchActive(bool active) {
  if (direct_touch_active_ && !active) {
    direct_touch_release_ns_ = SteadyNowNs();
  }
  direct_touch_active_ = active;
}

bool InputManager::HasActiveDirectTouch() const {
  if (direct_touch_active_) {
    return true;
  }
  if (direct_touch_release_ns_ == 0) {
    return false;
  }
  const uint64_t now = SteadyNowNs();
  return now >= direct_touch_release_ns_ &&
      (now - direct_touch_release_ns_) < kDirectTouchDebounceNs;
}

void InputManager::SetHostPointerEventMonitorActive(bool active) {
  host_pointer_monitor_active_ = active;
}

void InputManager::ReleaseAllPhysicalButtons() {
  for (int btn = 0; btn < 8; ++btn) {
    const uint16_t mask = static_cast<uint16_t>(1u << btn);
    if ((physical_mouse_buttons_mask_ & mask) != 0) {
      ApplyPhysicalMouseButton(btn, false, true);
    }
  }
}

void InputManager::SetFocusedForTest(bool focused) {
  OnWindowFocusChanged(focused);
}

void InputManager::ApplyPhysicalMouseButton(
    int button, bool pressed, bool allow_during_direct_touch) {
  if (button < 0 || button >= 8) {
    return;
  }
  const uint16_t mask = static_cast<uint16_t>(1u << button);
  const bool was_physical = (physical_mouse_buttons_mask_ & mask) != 0;
  // 来自 UnityView 自身命中的 UITouch（allow_during_direct_touch == true）允许在
  // 窗口首击激活瞬间先于焦点通知到达，避免吞掉第一下点击；GCMouse/NSEvent 仍要求聚焦。
  if (pressed && (!enable_mouse_input_ || (!allow_during_direct_touch && !is_focused_))) {
    return;
  }
  if (pressed && !allow_during_direct_touch && button == 0 && !was_physical &&
      HasActiveDirectTouch()) {
    return;
  }
  if (was_physical == pressed) {
    return;
  }
  const bool was_effective =
      ((physical_mouse_buttons_mask_ | injected_mouse_buttons_mask_) & mask) != 0;
  if (pressed) {
    physical_mouse_buttons_mask_ |= mask;
  } else {
    physical_mouse_buttons_mask_ &= static_cast<uint16_t>(~mask);
  }
  const bool now_effective =
      ((physical_mouse_buttons_mask_ | injected_mouse_buttons_mask_) & mask) != 0;
  if (was_effective != now_effective) {
    for (const auto& handler : input_handlers_) {
      handler->SetMouseButton(button, now_effective);
    }
  }
}

void InputManager::PushPhysicalMousePosition(float x, float y) {
  const bool changed = !has_physical_mouse_pos_ ||
      std::fabs(x - physical_mouse_x_) > 0.01f ||
      std::fabs(y - physical_mouse_y_) > 0.01f;
  physical_mouse_x_ = x;
  physical_mouse_y_ = y;
  has_physical_mouse_pos_ = true;
  if (!changed) {
    return;
  }
  for (const auto& handler : input_handlers_) {
    handler->SetMousePosition(x, y);
    handler->FlushMousePosition();
  }
}

void InputManager::OnPointerPositionFromView(
    float x, float y, bool emit_delta_if_no_host_monitor) {
  if (!enable_mouse_input_) {
    return;
  }
  const float prev_x = physical_mouse_x_;
  const float prev_y = physical_mouse_y_;
  const bool had_prev = has_physical_mouse_pos_;
  PushPhysicalMousePosition(x, y);
  if (emit_delta_if_no_host_monitor && had_prev) {
    const float dx = x - prev_x;
    const float dy = y - prev_y;
    if ((dx != 0.0f || dy != 0.0f) && !host_pointer_monitor_active_) {
      for (const auto& handler : input_handlers_) {
        handler->SetMouseMoveDelta(dx, dy);
      }
    }
  }
}

void InputManager::OnPointerButtonFromView(int button, bool pressed) {
  ApplyPhysicalMouseButton(button, pressed, true);
}

void InputManager::OnMouseButtonChanged(int button, bool pressed) {
  ApplyPhysicalMouseButton(button, pressed, false);
}

void InputManager::OnMousePositionChanged(float x, float y) {
  if (!is_focused_ || !enable_mouse_input_) {
    return;
  }
  PushPhysicalMousePosition(x, y);
}

void InputManager::OnMouseMoved(float delta_x, float delta_y) {
  if (!is_focused_ || !enable_mouse_input_) {
    return;
  }
  const PluginSettings& settings = PluginSettingsStore::GetInstance().Get();
  float scale_x = settings.camera_horizontal_sensitivity;
  float scale_y = settings.camera_vertical_sensitivity;
  if (settings.camera_vertical_inverted) {
    scale_y = -scale_y;
  }
  for (const auto& handler : input_handlers_) {
    handler->SetMouseMoveDelta(delta_x * scale_x, delta_y * scale_y);
  }
}

void InputManager::OnMouseScroll(float delta_x, float delta_y) {
  if (!is_focused_ || !enable_mouse_input_) {
    return;
  }
  const PluginSettings& settings = PluginSettingsStore::GetInstance().Get();
  float user_sensitivity = Cursor::IsVisible() ? settings.scroll_sensitivity_mouse_visible : settings.scroll_sensitivity_mouse_hidden;
  float sensitivity = base_scroll_sensitivity_ * user_sensitivity;
  for (const auto& handler : input_handlers_) {
    handler->SetMouseScrollDelta(delta_x * sensitivity, delta_y * sensitivity);
  }
}

void InputManager::SetAutomationActive(bool active) {
  if (automation_active_ == active) {
    return;
  }
  automation_active_ = active;
  if (!active) {
    ReleaseAllInjected();
  }
}

void InputManager::InjectKey(KeyCode keycode, bool pressed) {
  if (pressed) {
    injected_keys_.insert(static_cast<int>(keycode));
  } else {
    injected_keys_.erase(static_cast<int>(keycode));
  }
  for (const auto& handler : input_handlers_) {
    handler->SetKey(keycode, pressed);
  }
}

void InputManager::InjectMousePosition(float x, float y) {
  const float dx = has_injected_mouse_pos_ ? (x - injected_mouse_x_) : 0.0f;
  const float dy = has_injected_mouse_pos_ ? (y - injected_mouse_y_) : 0.0f;
  injected_mouse_x_ = x;
  injected_mouse_y_ = y;
  has_injected_mouse_pos_ = true;
  has_physical_mouse_pos_ = false;

  const bool left_held = injected_mouse_buttons_.count(0) > 0;
  for (const auto& handler : input_handlers_) {
    handler->SetMousePosition(x, y);
    if (left_held && (dx != 0.0f || dy != 0.0f)) {
      handler->SetMouseMoveDelta(dx, dy);
    } else {
      handler->FlushMousePosition();
    }
  }
}

void InputManager::InjectMouseButton(int button, bool pressed) {
  if (button < 0 || button >= 8) {
    return;
  }
  const uint16_t mask = static_cast<uint16_t>(1u << button);
  const bool was_effective =
      ((physical_mouse_buttons_mask_ | injected_mouse_buttons_mask_) & mask) != 0;
  if (pressed) {
    injected_mouse_buttons_.insert(button);
    injected_mouse_buttons_mask_ |= mask;
  } else {
    injected_mouse_buttons_.erase(button);
    injected_mouse_buttons_mask_ &= static_cast<uint16_t>(~mask);
  }
  const bool now_effective =
      ((physical_mouse_buttons_mask_ | injected_mouse_buttons_mask_) & mask) != 0;
  if (was_effective != now_effective) {
    for (const auto& handler : input_handlers_) {
      handler->SetMouseButton(button, now_effective);
    }
  }
}

void InputManager::InjectMouseMoveDelta(float delta_x, float delta_y) {
  for (const auto& handler : input_handlers_) {
    handler->SetMouseMoveDelta(delta_x, delta_y);
  }
}

void InputManager::InjectMouseScroll(float delta_x, float delta_y) {
  for (const auto& handler : input_handlers_) {
    handler->SetMouseScrollDelta(delta_x, delta_y);
  }
}

void InputManager::CenterMousePosition() {
  if (il2cpp_ == nullptr) {
    return;
  }
  const int render_width = il2cpp_->UnityEngine_Screen_GetWidth();
  const int render_height = il2cpp_->UnityEngine_Screen_GetHeight();
  if (render_width <= 0 || render_height <= 0) {
    return;
  }
  const float cx = static_cast<float>(render_width) * 0.5f;
  const float cy = static_cast<float>(render_height) * 0.5f;
  has_physical_mouse_pos_ = false;
  has_injected_mouse_pos_ = false;
  for (const auto& handler : input_handlers_) {
    handler->SetMousePosition(cx, cy);
    handler->FlushMousePosition();
  }
}

void InputManager::ReleaseAllInjected() {
  const std::vector<int> keys(injected_keys_.begin(), injected_keys_.end());
  injected_keys_.clear();
  for (int code : keys) {
    for (const auto& handler : input_handlers_) {
      handler->SetKey(static_cast<KeyCode>(code), false);
    }
  }

  const std::vector<int> buttons(injected_mouse_buttons_.begin(), injected_mouse_buttons_.end());
  for (int btn : buttons) {
    InjectMouseButton(btn, false);
  }
  injected_mouse_buttons_.clear();
  injected_mouse_buttons_mask_ = 0;
}

}  // namespace unideskinput
