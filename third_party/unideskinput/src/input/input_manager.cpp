#include "input/input_manager.h"

#include "input/cursor.h"
#include "input/handler/input_system_input_handler.h"
#include "input/handler/legacy_input_handler.h"
#include "settings/plugin_settings.h"
#include "utils/platform_utils.h"
#include "utils/task_utils.h"

namespace unideskinput {

InputManager& InputManager::GetInstance() {
  static InputManager instance;
  return instance;
}

void InputManager::Initialize(Il2CppRuntime* il2cpp,
    const InputConfiguration& configuration) {
  il2cpp_ = il2cpp;
  base_scroll_sensitivity_ = configuration.base_scroll_sensitivity;

  Cursor::Initialize(il2cpp);

  if (configuration.enable_input_system_input) {
    input_handlers_.push_back(
        std::make_unique<InputSystemInputHandler>(il2cpp));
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

void InputManager::Tick() {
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
  if (!is_focused_ || !enable_keyboard_input_ || automation_active_) {
    return;
  }
  for (const auto& handler : input_handlers_) {
    handler->SetKey(keycode, pressed);
  }
}

void InputManager::OnMouseButtonChanged(int button, bool pressed) {
  if (!is_focused_ || !enable_mouse_input_ || automation_active_) {
    return;
  }
  for (const auto& handler : input_handlers_) {
    handler->SetMouseButton(button, pressed);
  }
}

void InputManager::OnMousePositionChanged(float x, float y) {
  if (!is_focused_ || !enable_mouse_input_ || automation_active_) {
    return;
  }
  for (const auto& handler : input_handlers_) {
    handler->SetMousePosition(x, y);
  }
}

void InputManager::OnMouseMoved(float delta_x, float delta_y) {
  if (!is_focused_ || !enable_mouse_input_ || automation_active_) {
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
  if (!is_focused_ || !enable_mouse_input_ || automation_active_) {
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
  if (pressed) {
    injected_mouse_buttons_.insert(button);
  } else {
    injected_mouse_buttons_.erase(button);
  }
  for (const auto& handler : input_handlers_) {
    handler->SetMouseButton(button, pressed);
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

void InputManager::ReleaseAllInjected() {
  const std::vector<int> keys(injected_keys_.begin(), injected_keys_.end());
  injected_keys_.clear();
  for (int code : keys) {
    for (const auto& handler : input_handlers_) {
      handler->SetKey(static_cast<KeyCode>(code), false);
    }
  }

  const std::vector<int> buttons(injected_mouse_buttons_.begin(), injected_mouse_buttons_.end());
  injected_mouse_buttons_.clear();
  for (int btn : buttons) {
    for (const auto& handler : input_handlers_) {
      handler->SetMouseButton(btn, false);
    }
  }
}

}  // namespace unideskinput
