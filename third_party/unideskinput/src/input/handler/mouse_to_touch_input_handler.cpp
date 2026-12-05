#include "input/handler/mouse_to_touch_input_handler.h"

#include <utility>

#include "il2cpp/il2cpp_runtime.h"
#include "input/cursor.h"
#include "utils/assemble_utils.h"
#include "utils/log.h"
#include "utils/unity_utils.h"

namespace unideskinput {

MouseToTouchInputHandler* MouseToTouchInputHandler::instance_ = nullptr;

MouseToTouchInputHandler::MouseToTouchInputHandler(
    Il2CppRuntime* il2cpp, std::vector<TouchCallerInfo> callers,
    std::optional<int> finger_id)
    : il2cpp_(il2cpp),
      callers_(std::move(callers)),
      finger_id_(finger_id) {
  instance_ = this;

  if (il2cpp_->CanResolveInternalCalls()) {
    SetupInternalCallHooks();
  } else {
    SetupMethodEntryHooks();
  }
}

void MouseToTouchInputHandler::SetupInternalCallHooks() {
  void* get_touch_count_method =
      il2cpp_->GetMethodPointer_UnityEngine_Input_GetTouchCount();
  if (get_touch_count_method != nullptr) {
    void** pointer =
        UnityUtils::FindInternalCallPointer(get_touch_count_method);
    if (pointer != nullptr) {
      *pointer =
          reinterpret_cast<void*>(&MouseToTouchInputHandler::GetTouchCount);
    } else {
      LogError("Input.get_touchCount: cannot find internal call pointer");
    }
  } else {
    LogError("Input.get_touchCount method not found");
  }

  void* get_touch_method = il2cpp_->GetMethodPointer_UnityEngine_Input_GetTouch();
  if (get_touch_method != nullptr) {
    void** pointer =
        UnityUtils::FindInternalCallPointer(get_touch_method);
    if (pointer != nullptr) {
      *pointer = reinterpret_cast<void*>(&MouseToTouchInputHandler::GetTouch);
    } else {
      LogError("Input.GetTouch: cannot find internal call pointer");
    }
  } else {
    LogError("Input.GetTouch method not found");
  }
}

void MouseToTouchInputHandler::SetupMethodEntryHooks() {
  void* get_touch_count_method =
      il2cpp_->GetMethodPointer_UnityEngine_Input_GetTouchCount();
  if (get_touch_count_method != nullptr) {
    AssembleUtils::Redirect(get_touch_count_method,
        reinterpret_cast<void*>(&MouseToTouchInputHandler::GetTouchCount));
  } else {
    LogError("Input.get_touchCount method not found");
  }

  void* get_touch_method =
      il2cpp_->GetMethodPointer_UnityEngine_Input_GetTouch();
  if (get_touch_method != nullptr) {
    void* func = AssembleUtils::SkipIndirectCalls(get_touch_method);
    func = AssembleUtils::FindFirstBTarget(func);
    if (func != nullptr) {
      AssembleUtils::Redirect(
          func, reinterpret_cast<void*>(&MouseToTouchInputHandler::GetTouch));
    } else {
      LogError("Input.GetTouch: cannot find method entry");
    }
  } else {
    LogError("Input.GetTouch method not found");
  }
}

int MouseToTouchInputHandler::GetTouchCount() {
  if (instance_ == nullptr) {
    return 0;
  }

  intptr_t addr0 = reinterpret_cast<intptr_t>(__builtin_return_address(0));
  intptr_t addr1 = reinterpret_cast<intptr_t>(__builtin_return_address(1));

  for (const auto& caller : instance_->callers_) {
    if (caller.depth == 0 && addr0 >= caller.addr &&
        addr0 < caller.addr + static_cast<intptr_t>(caller.size)) {
      return instance_->touch_count_;
    }
    if (caller.depth == 1 && addr1 >= caller.addr &&
        addr1 < caller.addr + static_cast<intptr_t>(caller.size)) {
      return instance_->touch_count_;
    }
  }
  return 0;
}

void MouseToTouchInputHandler::GetTouch(int index, UnityEngine::Touch* value) {
  if (index != 0 || instance_ == nullptr) {
    return;
  }

  if (instance_->touch_count_ > 0) {
    if (instance_->finger_id_.has_value()) {
      value->m_FingerId = *instance_->finger_id_;
    }
    value->m_Phase = instance_->touch_phase_;
    value->m_Position.x = instance_->mouse_position_[0];
    value->m_Position.y = instance_->mouse_position_[1];
  }
}

void MouseToTouchInputHandler::SetKey(KeyCode keycode, bool pressed) {
  // no-op
}

void MouseToTouchInputHandler::SetMouseButton(int button, bool pressed) {
  if (button != 0) {
    return;
  }
  if (Cursor::GetLockState() == CursorLockMode::Locked) {
    return;
  }
  if (pressed) {
    touch_count_ = 1;
    touch_phase_ = UnityEngine::TouchPhase::Began;
    last_released_frame_ = -1;
  } else {
    touch_phase_ = UnityEngine::TouchPhase::Ended;
    last_released_frame_ = current_frame_;
  }
}

void MouseToTouchInputHandler::SetMousePosition(float x, float y) {
  mouse_position_[0] = x;
  mouse_position_[1] = y;
}

void MouseToTouchInputHandler::SetMouseMoveDelta(float x, float y) {
  if (touch_phase_ == UnityEngine::TouchPhase::Began) {
    touch_phase_ = UnityEngine::TouchPhase::Moved;
  }
}

void MouseToTouchInputHandler::SetMouseScrollDelta(float x, float y) {
  // no-op
}

void MouseToTouchInputHandler::Tick() {
  current_frame_++;
  // Keep the touch visible for one more frame after the release so the game
  // reads the Ended phase before the count drops back to zero. The -1 sentinel
  // marks the reset as done so it only fires once per release.
  if (last_released_frame_ != -1 &&
      current_frame_ - last_released_frame_ > 1) {
    touch_count_ = 0;
    last_released_frame_ = -1;
  }
}

}  // namespace unideskinput
