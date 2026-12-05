#include "input/handler/legacy_input_handler.h"

#include "utils/log.h"
#include "utils/platform_utils.h"
#include "utils/unity_utils.h"

namespace unideskinput {

using GetAxisFunc = float (*)(void* axis_name);
using SetKeyStateFunc = void (*)(KeyCode keycode, bool pressed);

LegacyInputHandler* LegacyInputHandler::instance_ = nullptr;
void* LegacyInputHandler::get_axis_original_ = nullptr;
void* LegacyInputHandler::get_axis_raw_original_ = nullptr;

LegacyInputHandler::LegacyInputHandler(Il2CppRuntime* il2cpp,
    bool enable_keyboard, std::string mouse_x_axis_name,
    std::string mouse_y_axis_name)
    : il2cpp_(il2cpp) {
  instance_ = this;
  enable_keyboard_ = enable_keyboard;
  mouse_x_axis_name_ = mouse_x_axis_name;
  mouse_y_axis_name_ = mouse_y_axis_name;
  scroll_wheel_axis_name_ = "Mouse ScrollWheel";

  void* handle_command_method = PlatformUtils::GetObjectiveCMethodPointer("UnityView", "handleCommand:");
  if (handle_command_method != nullptr) {
    // We don't use UnitySetKeyboardKeyState here, because it would also create
    // a keyboard instance in the new input system, and that instance does not
    // handle F1-F12 keys. We use UnitySetKeyState instead and make sure
    // UnitySetKeyboardKeyState is never called.
    unity_set_key_state_ = UnityUtils::FindSetKeyStateFunction(handle_command_method);
    if (unity_set_key_state_ == nullptr) {
      LogError("Cannot find c function UnitySetKeyState");
    }
  } else {
    LogError("Cannot find Objective-C method: -[UnityView handleCommand:]");
  }

  void* get_axis_method = il2cpp_->GetMethodPointer_UnityEngine_Input_GetAxis();
  if (get_axis_method != nullptr) {
    void** pointer = UnityUtils::FindInternalCallPointer(get_axis_method);
    if (pointer != nullptr) {
      // The internal call pointer is populated lazily on the first
      // invocation, so call GetAxis once before reading and replacing it.
      auto func = reinterpret_cast<void (*)(void*)>(get_axis_method);
      void* arg0 = il2cpp_->Il2CppString_New("");
      func(arg0);

      // Save the original function pointer
      get_axis_original_ = *pointer;

      // Replace it with our hook function
      *pointer = reinterpret_cast<void*>(&LegacyInputHandler::GetAxis);
    } else {
      LogError("Input.GetAxis: cannot find internal call pointer");
    }
  } else {
    LogError("Input.GetAxis method not found");
  }

  void* get_axis_raw_method = il2cpp_->GetMethodPointer_UnityEngine_Input_GetAxisRaw();
  if (get_axis_raw_method != nullptr) {
    void** pointer = UnityUtils::FindInternalCallPointer(get_axis_raw_method);
    if (pointer != nullptr) {
      // The internal call pointer is populated lazily on the first
      // invocation, so call GetAxisRaw once before reading and replacing it.
      auto func = reinterpret_cast<void (*)(void*)>(get_axis_raw_method);
      void* arg0 = il2cpp_->Il2CppString_New("");
      func(arg0);

      // Save the original function pointer
      get_axis_raw_original_ = *pointer;

      // Replace it with our hook function
      *pointer = reinterpret_cast<void*>(&LegacyInputHandler::GetAxisRaw);
    } else {
      LogError("Input.GetAxisRaw: cannot find internal call pointer");
    }
  } else {
    LogError("Input.GetAxisRaw method not found");
  }

  void* get_mouse_present_method = il2cpp_->GetMethodPointer_UnityEngine_Input_GetMousePresent();
  if (get_mouse_present_method != nullptr) {
    void** pointer = UnityUtils::FindInternalCallPointer(get_mouse_present_method);
    if (pointer != nullptr) {
      *pointer = reinterpret_cast<void*>(&LegacyInputHandler::GetMousePresent);
    } else {
      LogError("Input.get_mousePresent: cannot find internal call pointer");
    }
  } else {
    LogError("Input.get_mousePresent method not found");
  }

  void* get_mouse_position_method = il2cpp_->GetMethodPointer_UnityEngine_Input_GetMousePosition();
  if (get_mouse_position_method != nullptr) {
    void** pointer = UnityUtils::FindInternalCallPointer(get_mouse_position_method);
    if (pointer != nullptr) {
      *pointer = reinterpret_cast<void*>(&LegacyInputHandler::GetMousePosition);
    } else {
      LogError("Input.get_mousePosition: cannot find internal call pointer");
    }
  } else {
    LogError("Input.get_mousePosition method not found");
  }

  void* get_mouse_scroll_delta_method = il2cpp_->GetMethodPointer_UnityEngine_Input_GetMouseScrollDelta();
  if (get_mouse_scroll_delta_method != nullptr) {
    void** pointer = UnityUtils::FindInternalCallPointer(get_mouse_scroll_delta_method);
    if (pointer != nullptr) {
      *pointer = reinterpret_cast<void*>(&LegacyInputHandler::GetMouseScrollDelta);
    } else {
      LogError("Input.get_mouseScrollDelta: cannot find internal call pointer");
    }
  } else {
    LogError("Input.get_mouseScrollDelta method not found");
  }
}

static bool StringEquals(const char16_t* chars, int length,
    const std::string& str) {
  if (chars == nullptr || length != str.length()) {
    return false;
  }

  for (int i = 0; i < length; i++) {
    if (chars[i] != str[i]) {
      return false;
    }
  }

  return true;
}

float LegacyInputHandler::GetAxis(void* axis_name) {
  if (instance_ != nullptr && axis_name != nullptr) {
    const int length = instance_->il2cpp_->Il2CppString_GetLength(axis_name);
    const char16_t* chars = instance_->il2cpp_->Il2CppString_GetChars(axis_name);
    if (StringEquals(chars, length, instance_->mouse_x_axis_name_)) {
      return instance_->mouse_move_delta_[0];
    }
    if (StringEquals(chars, length, instance_->mouse_y_axis_name_)) {
      return instance_->mouse_move_delta_[1];
    }
    if (StringEquals(chars, length, instance_->scroll_wheel_axis_name_)) {
      return instance_->mouse_scroll_delta_[1];
    }
  }

  auto original = reinterpret_cast<GetAxisFunc>(get_axis_original_);
  return original != nullptr ? original(axis_name) : 0;
}

float LegacyInputHandler::GetAxisRaw(void* axis_name) {
  if (instance_ != nullptr && axis_name != nullptr) {
    const int length = instance_->il2cpp_->Il2CppString_GetLength(axis_name);
    const char16_t* chars = instance_->il2cpp_->Il2CppString_GetChars(axis_name);
    if (StringEquals(chars, length, instance_->mouse_x_axis_name_)) {
      return instance_->mouse_move_delta_[0];
    }
    if (StringEquals(chars, length, instance_->mouse_y_axis_name_)) {
      return instance_->mouse_move_delta_[1];
    }
    if (StringEquals(chars, length, instance_->scroll_wheel_axis_name_)) {
      return instance_->mouse_scroll_delta_[1];
    }
  }

  auto original = reinterpret_cast<GetAxisFunc>(get_axis_raw_original_);
  return original != nullptr ? original(axis_name) : 0;
}

bool LegacyInputHandler::GetMousePresent() {
  return true;
}

void LegacyInputHandler::GetMousePosition(UnityEngine::Vector3* value) {
  if (instance_ != nullptr) {
    value->x = instance_->mouse_position_[0];
    value->y = instance_->mouse_position_[1];
    value->z = 0;
  }
}

void LegacyInputHandler::GetMouseScrollDelta(UnityEngine::Vector2* value) {
  if (instance_ != nullptr) {
    value->x = instance_->mouse_scroll_delta_[0];
    value->y = instance_->mouse_scroll_delta_[1];
  }
}

void LegacyInputHandler::SetKey(KeyCode keycode, bool pressed) {
  if (!enable_keyboard_) {
    return;
  }
  auto func = reinterpret_cast<SetKeyStateFunc>(unity_set_key_state_);
  if (func != nullptr) {
    func(keycode, pressed);
  }
}

void LegacyInputHandler::SetMouseButton(int button, bool pressed) {
  if (button < 0 || button >= 7) {
    return;
  }

  auto func = reinterpret_cast<SetKeyStateFunc>(unity_set_key_state_);
  if (func != nullptr) {
    KeyCode keycode = static_cast<KeyCode>(static_cast<int>(KeyCode::Mouse0) + button);
    func(keycode, pressed);
  }
}

void LegacyInputHandler::SetMousePosition(float x, float y) {
  mouse_position_[0] = x;
  mouse_position_[1] = y;
}

void LegacyInputHandler::SetMouseMoveDelta(float x, float y) {
  mouse_move_delta_[0] = x;
  mouse_move_delta_[1] = y;
  last_moved_frame_ = current_frame_;
}

void LegacyInputHandler::SetMouseScrollDelta(float x, float y) {
  mouse_scroll_delta_[0] = x;
  mouse_scroll_delta_[1] = y;
  last_scrolled_frame_ = current_frame_;
}

void LegacyInputHandler::Tick() {
  current_frame_++;
  // Keep each delta readable for one more frame so the game samples it before
  // it drops back to zero. The -1 sentinel marks the reset as done so it only
  // fires once per batch.
  if (last_moved_frame_ != -1 &&
      current_frame_ - last_moved_frame_ > 1) {
    mouse_move_delta_[0] = 0;
    mouse_move_delta_[1] = 0;
    last_moved_frame_ = -1;
  }
  if (last_scrolled_frame_ != -1 &&
      current_frame_ - last_scrolled_frame_ > 1) {
    mouse_scroll_delta_[0] = 0;
    mouse_scroll_delta_[1] = 0;
    last_scrolled_frame_ = -1;
  }
}

}  // namespace unideskinput
