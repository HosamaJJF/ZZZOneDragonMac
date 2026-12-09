#include "input/handler/input_system_input_handler.h"

#include "il2cpp/il2cpp_runtime.h"
#include "utils/log.h"

namespace unideskinput {

static int TranslateUnityKeyCodeToInputSystemKey(KeyCode keyCode) {
  int code = 0;

  if (keyCode == KeyCode::Space)
    code = 1;
  else if (keyCode == KeyCode::Return)
    code = 2;
  else if (keyCode == KeyCode::Tab)
    code = 3;
  else if (keyCode == KeyCode::BackQuote)
    code = 4;
  else if (keyCode == KeyCode::Quote)
    code = 5;
  else if (keyCode == KeyCode::Semicolon)
    code = 6;
  else if (keyCode == KeyCode::Comma)
    code = 7;
  else if (keyCode == KeyCode::Period)
    code = 8;
  else if (keyCode == KeyCode::Slash)
    code = 9;
  else if (keyCode == KeyCode::Backslash)
    code = 10;
  else if (keyCode == KeyCode::LeftBracket)
    code = 11;
  else if (keyCode == KeyCode::RightBracket)
    code = 12;
  else if (keyCode == KeyCode::Minus)
    code = 13;
  else if (keyCode == KeyCode::Equals)
    code = 14;
  else if (keyCode == KeyCode::A)
    code = 15;
  else if (keyCode == KeyCode::B)
    code = 16;
  else if (keyCode == KeyCode::C)
    code = 17;
  else if (keyCode == KeyCode::D)
    code = 18;
  else if (keyCode == KeyCode::E)
    code = 19;
  else if (keyCode == KeyCode::F)
    code = 20;
  else if (keyCode == KeyCode::G)
    code = 21;
  else if (keyCode == KeyCode::H)
    code = 22;
  else if (keyCode == KeyCode::I)
    code = 23;
  else if (keyCode == KeyCode::J)
    code = 24;
  else if (keyCode == KeyCode::K)
    code = 25;
  else if (keyCode == KeyCode::L)
    code = 26;
  else if (keyCode == KeyCode::M)
    code = 27;
  else if (keyCode == KeyCode::N)
    code = 28;
  else if (keyCode == KeyCode::O)
    code = 29;
  else if (keyCode == KeyCode::P)
    code = 30;
  else if (keyCode == KeyCode::Q)
    code = 31;
  else if (keyCode == KeyCode::R)
    code = 32;
  else if (keyCode == KeyCode::S)
    code = 33;
  else if (keyCode == KeyCode::T)
    code = 34;
  else if (keyCode == KeyCode::U)
    code = 35;
  else if (keyCode == KeyCode::V)
    code = 36;
  else if (keyCode == KeyCode::W)
    code = 37;
  else if (keyCode == KeyCode::X)
    code = 38;
  else if (keyCode == KeyCode::Y)
    code = 39;
  else if (keyCode == KeyCode::Z)
    code = 40;
  else if (keyCode == KeyCode::Alpha1)
    code = 41;
  else if (keyCode == KeyCode::Alpha2)
    code = 42;
  else if (keyCode == KeyCode::Alpha3)
    code = 43;
  else if (keyCode == KeyCode::Alpha4)
    code = 44;
  else if (keyCode == KeyCode::Alpha5)
    code = 45;
  else if (keyCode == KeyCode::Alpha6)
    code = 46;
  else if (keyCode == KeyCode::Alpha7)
    code = 47;
  else if (keyCode == KeyCode::Alpha8)
    code = 48;
  else if (keyCode == KeyCode::Alpha9)
    code = 49;
  else if (keyCode == KeyCode::Alpha0)
    code = 50;
  else if (keyCode == KeyCode::LeftShift)
    code = 51;
  else if (keyCode == KeyCode::RightShift)
    code = 52;
  else if (keyCode == KeyCode::LeftAlt)
    code = 53;
  else if (keyCode == KeyCode::RightAlt)
    code = 54;
  else if (keyCode == KeyCode::LeftControl)
    code = 55;
  else if (keyCode == KeyCode::RightControl)
    code = 56;
  else if (keyCode == KeyCode::LeftCommand)
    code = 57;
  else if (keyCode == KeyCode::RightCommand)
    code = 58;
  else if (keyCode == KeyCode::Escape)
    code = 60;
  else if (keyCode == KeyCode::LeftArrow)
    code = 61;
  else if (keyCode == KeyCode::RightArrow)
    code = 62;
  else if (keyCode == KeyCode::UpArrow)
    code = 63;
  else if (keyCode == KeyCode::DownArrow)
    code = 64;
  else if (keyCode == KeyCode::Backspace)
    code = 65;
  else if (keyCode == KeyCode::PageDown)
    code = 66;
  else if (keyCode == KeyCode::PageUp)
    code = 67;
  else if (keyCode == KeyCode::Home)
    code = 68;
  else if (keyCode == KeyCode::End)
    code = 69;
  else if (keyCode == KeyCode::Insert)
    code = 70;
  else if (keyCode == KeyCode::Delete)
    code = 71;
  else if (keyCode == KeyCode::CapsLock)
    code = 72;
  else if (keyCode == KeyCode::Numlock)
    code = 73;
  else if (keyCode == KeyCode::F1)
    code = 94;
  else if (keyCode == KeyCode::F2)
    code = 95;
  else if (keyCode == KeyCode::F3)
    code = 96;
  else if (keyCode == KeyCode::F4)
    code = 97;
  else if (keyCode == KeyCode::F5)
    code = 98;
  else if (keyCode == KeyCode::F6)
    code = 99;
  else if (keyCode == KeyCode::F7)
    code = 100;
  else if (keyCode == KeyCode::F8)
    code = 101;
  else if (keyCode == KeyCode::F9)
    code = 102;
  else if (keyCode == KeyCode::F10)
    code = 103;
  else if (keyCode == KeyCode::F11)
    code = 104;
  else if (keyCode == KeyCode::F12)
    code = 105;

  return code;
}

InputSystemInputHandler::InputSystemInputHandler(Il2CppRuntime* il2cpp)
    : il2cpp_(il2cpp) {
  EnsureDevices();
}

bool InputSystemInputHandler::EnsureDevices() {
  retry_tick_count_ = 0;
  if (il2cpp_ == nullptr) {
    return false;
  }

  bool newly_added_mouse = false;
  bool newly_added_keyboard = false;

  if (mouse_ == nullptr) {
    mouse_ = il2cpp_->UnityEngine_InputSystem_AddDevice("Mouse");
    newly_added_mouse = (mouse_ != nullptr);
    if (mouse_ == nullptr) {
      // InputSystem.s_Manager 尚未初始化时避免再多触发一次 Keyboard 报错日志。
      return false;
    }
  }

  if (keyboard_ == nullptr) {
    keyboard_ = il2cpp_->UnityEngine_InputSystem_AddDevice("Keyboard");
    newly_added_keyboard = (keyboard_ != nullptr);
  }

  if (AreDevicesReady() && !devices_ready_logged_) {
    devices_ready_logged_ = true;
    LogInfo("InputSystemInputHandler: Mouse and Keyboard devices attached");
  }

  if (newly_added_mouse &&
      (mouse_position_inited_ || mouse_state_.buttons != 0)) {
    QueueMouseEvent();
  }
  if (newly_added_keyboard) {
    for (uint8_t byte : keyboard_state_.keys) {
      if (byte != 0) {
        QueueKeyboardEvent();
        break;
      }
    }
  }

  return AreDevicesReady();
}

void InputSystemInputHandler::Tick() {
  if (AreDevicesReady()) {
    return;
  }
  ++retry_tick_count_;
  if (retry_tick_count_ >= kRetryIntervalTicks) {
    EnsureDevices();
  }
}

void InputSystemInputHandler::SetKey(KeyCode keycode, bool pressed) {
  int key = TranslateUnityKeyCodeToInputSystemKey(keycode);
  if (key < 0 || key >= UnityEngine::KeyboardState::kMaxKeyCount) {
    return;
  }
  keyboard_state_.SetKey(key, pressed);
  QueueKeyboardEvent();
}

void InputSystemInputHandler::SetMouseButton(int button, bool pressed) {
  if (button < 0 || button >= UnityEngine::MouseState::kMaxMouseButtonCount) {
    return;
  }
  mouse_state_.SetButton(button, pressed);
  QueueMouseEvent();
}

void InputSystemInputHandler::SetMousePosition(float x, float y) {
  mouse_state_.positon[0] = x;
  mouse_state_.positon[1] = y;

  if (!mouse_position_inited_) {
    mouse_position_inited_ = true;
    QueueMouseEvent();
  }
}

void InputSystemInputHandler::SetMouseMoveDelta(float x, float y) {
  if (mouse_ == nullptr) {
    return;
  }
  mouse_state_.delta[0] += x;
  mouse_state_.delta[1] += y;
  QueueMouseEvent();
}

void InputSystemInputHandler::SetMouseScrollDelta(float x, float y) {
  if (mouse_ == nullptr) {
    return;
  }
  mouse_state_.scroll[0] += x;
  mouse_state_.scroll[1] += y;
  QueueMouseEvent();
}

void InputSystemInputHandler::FlushMousePosition() {
  mouse_position_inited_ = true;
  QueueMouseEvent();
}

void InputSystemInputHandler::QueueKeyboardEvent() {
  if (keyboard_ == nullptr) {
    return;
  }

  UnityEngine::InputEventPtr event_ptr;
  il2cpp_->UnityEngine_StateEvent_From(keyboard_, &event_ptr);
  if (event_ptr.m_EventPtr == nullptr) {
    LogError("InputSystemInputHandler: failed to create a StateEvent for keyboard");
    return;
  }

  UnityEngine::StateEvent* state_event =
      reinterpret_cast<UnityEngine::StateEvent*>(event_ptr.m_EventPtr);

  // 'K' 'E' 'Y' 'S'
  if (state_event->stateFormat != 0x4B455953) {
    LogInfo("InputSystemInputHandler: keyboard state format mismatch");
  }

  UnityEngine::KeyboardState* state_data =
      reinterpret_cast<UnityEngine::KeyboardState*>(state_event->stateData);

  *state_data = keyboard_state_;

  il2cpp_->UnityEngine_InputSystem_QueueEvent(event_ptr);
}

void InputSystemInputHandler::QueueMouseEvent() {
  if (mouse_ == nullptr) {
    return;
  }

  UnityEngine::InputEventPtr event_ptr;
  il2cpp_->UnityEngine_StateEvent_From(mouse_, &event_ptr);
  if (event_ptr.m_EventPtr == nullptr) {
    LogError("InputSystemInputHandler: failed to create a StateEvent for mouse");
    return;
  }

  UnityEngine::StateEvent* state_event =
      reinterpret_cast<UnityEngine::StateEvent*>(event_ptr.m_EventPtr);

  // 'M' 'O' 'U' 'S'
  if (state_event->stateFormat != 0x4D4F5553) {
    LogInfo("InputSystemInputHandler: mouse state format mismatch");
  }

  UnityEngine::MouseState* state_data =
      reinterpret_cast<UnityEngine::MouseState*>(state_event->stateData);

  *state_data = mouse_state_;

  il2cpp_->UnityEngine_InputSystem_QueueEvent(event_ptr);

  mouse_state_.delta[0] = mouse_state_.delta[1] = 0;
  mouse_state_.scroll[0] = mouse_state_.scroll[1] = 0;
}

}  // namespace unideskinput
