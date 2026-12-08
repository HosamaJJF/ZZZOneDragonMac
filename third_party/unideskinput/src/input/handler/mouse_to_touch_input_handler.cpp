#include "input/handler/mouse_to_touch_input_handler.h"

#include <dlfcn.h>
#include <mach-o/dyld.h>

#include <cstring>
#include <utility>

#include "il2cpp/il2cpp_runtime.h"
#include "input/cursor.h"
#include "utils/assemble_utils.h"
#include "utils/log.h"
#include "utils/unity_utils.h"

namespace unideskinput {

namespace {

using GetTouchCountFunc = int (*)();
using GetTouchFunc = void (*)(int index, UnityEngine::Touch* value);
using ResolveIcallFunc = void* (*)(const char* name);

void* ResolveUnityIcall(const char* signature) {
  if (signature == nullptr) {
    return nullptr;
  }
  auto resolve = reinterpret_cast<ResolveIcallFunc>(
      dlsym(RTLD_DEFAULT, "il2cpp_resolve_icall"));
  if (resolve == nullptr) {
    const uint32_t count = _dyld_image_count();
    for (uint32_t i = 0; i < count; ++i) {
      const char* name = _dyld_get_image_name(i);
      if (name != nullptr &&
          std::strstr(name, "/UnityFramework.framework/UnityFramework") != nullptr) {
        void* handle = dlopen(name, RTLD_LAZY | RTLD_NOLOAD);
        if (handle != nullptr) {
          resolve = reinterpret_cast<ResolveIcallFunc>(
              dlsym(handle, "il2cpp_resolve_icall"));
          dlclose(handle);
        }
        break;
      }
    }
  }
  return resolve != nullptr ? resolve(signature) : nullptr;
}

}  // namespace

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

MouseToTouchInputHandler::MouseToTouchInputHandler(
    void** get_touch_count_slot,
    void** get_touch_slot,
    std::vector<TouchCallerInfo> callers,
    std::optional<int> finger_id)
    : get_touch_count_slot_(get_touch_count_slot),
      get_touch_slot_(get_touch_slot),
      callers_(std::move(callers)),
      finger_id_(finger_id) {
  instance_ = this;
  if (get_touch_count_slot_ != nullptr) {
    get_touch_count_original_ = *get_touch_count_slot_;
    *get_touch_count_slot_ =
        reinterpret_cast<void*>(&MouseToTouchInputHandler::GetTouchCount);
  }
  if (get_touch_slot_ != nullptr) {
    get_touch_original_ = *get_touch_slot_;
    if (get_touch_original_ != nullptr) {
      *get_touch_slot_ =
          reinterpret_cast<void*>(&MouseToTouchInputHandler::GetTouch);
    }
  }
}

MouseToTouchInputHandler::~MouseToTouchInputHandler() {
  if (get_touch_count_slot_ != nullptr &&
      *get_touch_count_slot_ == reinterpret_cast<void*>(&MouseToTouchInputHandler::GetTouchCount)) {
    *get_touch_count_slot_ = get_touch_count_original_;
  }
  if (get_touch_slot_ != nullptr &&
      *get_touch_slot_ == reinterpret_cast<void*>(&MouseToTouchInputHandler::GetTouch)) {
    *get_touch_slot_ = get_touch_original_;
  }
  if (instance_ == this) {
    instance_ = nullptr;
  }
}

void MouseToTouchInputHandler::SetupInternalCallHooks() {
  void* get_touch_count_method =
      il2cpp_->GetMethodPointer_UnityEngine_Input_GetTouchCount();
  if (get_touch_count_method != nullptr) {
    void** pointer =
        UnityUtils::FindInternalCallPointer(get_touch_count_method);
    if (pointer != nullptr) {
      get_touch_count_slot_ = pointer;
      if (*pointer == nullptr) {
        // 触发 Unity 对无参 Input.get_touchCount() 的安全懒解析以保存原始 icall。
        auto func = reinterpret_cast<GetTouchCountFunc>(get_touch_count_method);
        (void)func();
      }
      get_touch_count_original_ = *pointer;
      if (get_touch_count_original_ == nullptr) {
        get_touch_count_original_ =
            ResolveUnityIcall("UnityEngine.Input::get_touchCount()");
      }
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
      get_touch_slot_ = pointer;
      get_touch_original_ = *pointer;
      if (get_touch_original_ == nullptr) {
        get_touch_original_ = ResolveUnityIcall(
            "UnityEngine.Input::GetTouch_Injected(System.Int32,UnityEngine.Touch&)");
      }
      if (get_touch_original_ != nullptr) {
        *pointer = reinterpret_cast<void*>(&MouseToTouchInputHandler::GetTouch);
      }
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

void MouseToTouchInputHandler::CaptureOriginalGetTouchIfResolved() {
  if (get_touch_original_ != nullptr || get_touch_slot_ == nullptr) {
    return;
  }
  void* current = *get_touch_slot_;
  if (current != nullptr &&
      current != reinterpret_cast<void*>(&MouseToTouchInputHandler::GetTouch)) {
    get_touch_original_ = current;
  }
}

int MouseToTouchInputHandler::GetOriginalTouchCount() const {
  if (get_touch_count_original_ == nullptr) {
    return 0;
  }
  auto orig = reinterpret_cast<GetTouchCountFunc>(get_touch_count_original_);
  return orig();
}

bool MouseToTouchInputHandler::IsAllowedSyntheticCaller(
    intptr_t addr0, intptr_t addr1) const {
  for (const auto& caller : callers_) {
    if (caller.depth == 0 && addr0 >= caller.addr &&
        addr0 < caller.addr + static_cast<intptr_t>(caller.size)) {
      return true;
    }
    if (caller.depth == 1 && addr1 >= caller.addr &&
        addr1 < caller.addr + static_cast<intptr_t>(caller.size)) {
      return true;
    }
  }
  return false;
}

int MouseToTouchInputHandler::GetTouchCount() {
  if (instance_ == nullptr) {
    return 0;
  }

  instance_->CaptureOriginalGetTouchIfResolved();

  // 若存在 Unity 原生真实触摸（单指或多点触控），全量透传给所有调用方，
  // 确保游戏内切换至触屏 UI 时可正常多点触控并点击屏幕任意位置。
  const int real_count = instance_->GetOriginalTouchCount();
  if (real_count > 0) {
    if (instance_->get_touch_slot_ != nullptr) {
      if (instance_->get_touch_original_ == nullptr) {
        // 原始 GetTouch 尚未被 Unity 懒解析：临时置空槽位，让 Unity 自身安全解析并执行。
        *instance_->get_touch_slot_ = nullptr;
      } else {
        *instance_->get_touch_slot_ =
            reinterpret_cast<void*>(&MouseToTouchInputHandler::GetTouch);
      }
    }
    return real_count;
  }

  intptr_t addr0 = reinterpret_cast<intptr_t>(__builtin_return_address(0));
  intptr_t addr1 = reinterpret_cast<intptr_t>(__builtin_return_address(1));

  if (instance_->touch_count_ > 0 &&
      instance_->IsAllowedSyntheticCaller(addr0, addr1)) {
    if (instance_->get_touch_slot_ != nullptr) {
      *instance_->get_touch_slot_ =
          reinterpret_cast<void*>(&MouseToTouchInputHandler::GetTouch);
    }
    return instance_->touch_count_;
  }
  return 0;
}

void MouseToTouchInputHandler::GetTouch(int index, UnityEngine::Touch* value) {
  if (instance_ == nullptr || value == nullptr) {
    return;
  }

  instance_->CaptureOriginalGetTouchIfResolved();

  const int real_count = instance_->GetOriginalTouchCount();
  if (real_count > 0 && instance_->get_touch_original_ != nullptr) {
    auto orig = reinterpret_cast<GetTouchFunc>(instance_->get_touch_original_);
    orig(index, value);
    return;
  }

  if (index != 0) {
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
  CaptureOriginalGetTouchIfResolved();
  current_frame_++;
  // Keep the touch visible for one more frame after the release so the game
  // reads the Ended phase before the count drops back to zero. The -1 sentinel
  // marks the reset as done so it only fires once per release.
  if (last_released_frame_ != -1 &&
      current_frame_ - last_released_frame_ > 1) {
    touch_count_ = 0;
    last_released_frame_ = -1;
    if (get_touch_original_ == nullptr && get_touch_slot_ != nullptr &&
        *get_touch_slot_ == reinterpret_cast<void*>(&MouseToTouchInputHandler::GetTouch)) {
      *get_touch_slot_ = nullptr;
    }
  }
}

}  // namespace unideskinput
