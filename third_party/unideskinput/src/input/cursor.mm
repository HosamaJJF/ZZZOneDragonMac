#include "input/cursor.h"

#include <dlfcn.h>

#include <cstdint>

#import <CoreGraphics/CoreGraphics.h>
#import <Foundation/Foundation.h>
#import <UIKit/UIKit.h>
#import <objc/message.h>

#include "il2cpp/il2cpp_runtime.h"
#include "input/input_manager.h"
#include "utils/assemble_utils.h"
#include "utils/log.h"
#include "utils/platform_utils.h"
#include "utils/unity_utils.h"

namespace unideskinput {

namespace {

using CGDirectDisplayIDType = uint32_t;
using CGWarpMouseCursorPositionFn = CGError (*)(CGPoint);
using CGAssociateMouseAndMouseCursorPositionFn = CGError (*)(int);
using CGDisplayShowCursorFn = CGError (*)(CGDirectDisplayIDType);
using CGDisplayHideCursorFn = CGError (*)(CGDirectDisplayIDType);
using CGMainDisplayIDFn = CGDirectDisplayIDType (*)();

CGDirectDisplayIDType MainDisplayID() {
  static auto func = reinterpret_cast<CGMainDisplayIDFn>(
      dlsym(RTLD_DEFAULT, "CGMainDisplayID"));
  return func != nullptr ? func() : 0;
}

void WarpMouseCursor(CGPoint point) {
  static auto func = reinterpret_cast<CGWarpMouseCursorPositionFn>(
      dlsym(RTLD_DEFAULT, "CGWarpMouseCursorPosition"));
  if (func != nullptr) {
    func(point);
  }
}

void AssociateMouseAndMouseCursorPosition(bool connect) {
  static auto func =
      reinterpret_cast<CGAssociateMouseAndMouseCursorPositionFn>(
          dlsym(RTLD_DEFAULT,
              "CGAssociateMouseAndMouseCursorPosition"));
  if (func != nullptr) {
    func(connect ? 1 : 0);
  }
}

void ShowSystemCursor() {
  static auto func = reinterpret_cast<CGDisplayShowCursorFn>(
      dlsym(RTLD_DEFAULT, "CGDisplayShowCursor"));
  if (func != nullptr) {
    func(MainDisplayID());
  }
}

void HideSystemCursor() {
  static auto func = reinterpret_cast<CGDisplayHideCursorFn>(
      dlsym(RTLD_DEFAULT, "CGDisplayHideCursor"));
  if (func != nullptr) {
    func(MainDisplayID());
  }
}

void WarpCursorIfOutsideWindow() {
  id window = PlatformUtils::FindGameNSWindow();
  if (window == nil) {
    return;
  }
  CGRect window_frame = ((CGRect (*)(id, SEL))objc_msgSend)(window, @selector(frame));
  CGRect window_bounds = CGRectMake(0, 0, window_frame.size.width, window_frame.size.height);

  CGPoint mouse_location = ((CGPoint (*)(id, SEL))objc_msgSend)(window, sel_getUid("mouseLocationOutsideOfEventStream"));

  if (!CGRectContainsPoint(window_bounds, mouse_location)) {
    NSArray* screens = (NSArray*)[objc_getClass("NSScreen") valueForKey:@"screens"];
    id screen = screens.firstObject;
    if (screen == nil) {
      return;
    }
    CGRect screen_frame = ((CGRect (*)(id, SEL))objc_msgSend)(screen, @selector(frame));

    CGPoint point = CGPointMake(window_frame.origin.x + window_frame.size.width / 2, screen_frame.size.height - (window_frame.origin.y + window_frame.size.height / 2));
    WarpMouseCursor(point);
  }
}

UIViewController* GetUnityViewController() {
  return PlatformUtils::GetUnityView().window.rootViewController;
}

bool applied_cursor_locked_ = false;
bool applied_cursor_visible_ = true;

void ApplyCursorLockState(CursorLockMode lock_state, bool allow_lock) {
  if (PlatformUtils::IsMac()) {
    // 仅在前台游戏窗口活跃且游戏显式请求 Locked 时解除系统光标关联；
    // Confined 与失焦状态绝不调用 CGAssociateMouseAndMouseCursorPosition(false)，
    // 避免屏蔽 macOS 光标与多点触控移动。
    const bool should_lock =
        allow_lock && (lock_state == CursorLockMode::Locked) &&
        PlatformUtils::IsWindowFocused();
    if (should_lock == applied_cursor_locked_) {
      return;
    }
    applied_cursor_locked_ = should_lock;
    if (should_lock) {
      WarpCursorIfOutsideWindow();
    }
    AssociateMouseAndMouseCursorPosition(!should_lock);
  } else {
    // iOS does not support this operation: the mode is only recorded, and the
    // cursor stays Locked as long as it is hidden.
  }
}

// macOS keeps a show/hide counter, so the system API is only called when the
// visibility actually changes.
void ApplyCursorVisibility(bool visible) {
  if (visible == applied_cursor_visible_) {
    return;
  }
  applied_cursor_visible_ = visible;

  if (PlatformUtils::IsMac()) {
    if (visible) {
      ShowSystemCursor();
    } else {
      HideSystemCursor();
    }
  } else {
    [GetUnityViewController() setNeedsUpdateOfPrefersPointerLocked];
  }
}

}  // namespace

Il2CppRuntime* Cursor::il2cpp_ = nullptr;
bool Cursor::is_visible_ = true;
CursorLockMode Cursor::lock_state_ = CursorLockMode::None;
bool Cursor::force_show_cursor_ = false;

void Cursor::Initialize(Il2CppRuntime* il2cpp) {
  il2cpp_ = il2cpp;
  if (il2cpp_->CanResolveInternalCalls()) {
    SetupInternalCallHooks();
  } else {
    SetupMethodEntryHooks();
  }

  if (PlatformUtils::IsMac()) {
    [[NSNotificationCenter defaultCenter] addObserverForName:@"NSWindowDidBecomeKeyNotification"
                                                      object:nil
                                                       queue:[NSOperationQueue mainQueue]
                                                  usingBlock:^(NSNotification*) {
                                                    if (Cursor::GetLockState() == CursorLockMode::Locked) {
                                                      WarpCursorIfOutsideWindow();
                                                    }
                                                  }];
  }
}

void Cursor::SetupInternalCallHooks() {
  void* get_visible_method = il2cpp_->GetMethodPointer_UnityEngine_Cursor_GetVisible();
  if (get_visible_method != nullptr) {
    void** pointer = UnityUtils::FindInternalCallPointer(get_visible_method);
    if (pointer != nullptr) {
      *pointer = reinterpret_cast<void*>(&Cursor::IsVisible);
    } else {
      LogError("Cursor.get_visible: cannot find internal call pointer");
    }
  } else {
    LogError("Cursor.get_visible method not found");
  }

  void* set_visible_method = il2cpp_->GetMethodPointer_UnityEngine_Cursor_SetVisible();
  if (set_visible_method != nullptr) {
    void** pointer = UnityUtils::FindInternalCallPointer(set_visible_method);
    if (pointer != nullptr) {
      *pointer = reinterpret_cast<void*>(&Cursor::SetVisible);
    } else {
      LogError("Cursor.set_visible: cannot find internal call pointer");
    }
  } else {
    LogError("Cursor.set_visible method not found");
  }

  void* get_lockstate_method = il2cpp_->GetMethodPointer_UnityEngine_Cursor_GetLockState();
  if (get_lockstate_method != nullptr) {
    void** pointer = UnityUtils::FindInternalCallPointer(get_lockstate_method);
    if (pointer != nullptr) {
      *pointer = reinterpret_cast<void*>(&Cursor::GetLockState);
    } else {
      LogError("Cursor.get_lockState: cannot find internal call pointer");
    }
  } else {
    LogError("Cursor.get_lockState method not found");
  }

  void* set_lockstate_method = il2cpp_->GetMethodPointer_UnityEngine_Cursor_SetLockState();
  if (set_lockstate_method != nullptr) {
    void** pointer = UnityUtils::FindInternalCallPointer(set_lockstate_method);
    if (pointer != nullptr) {
      *pointer = reinterpret_cast<void*>(&Cursor::SetLockState);
    } else {
      LogError("Cursor.set_lockState: cannot find internal call pointer");
    }
  } else {
    LogError("Cursor.set_lockState method not found");
  }
}

void Cursor::SetupMethodEntryHooks() {
  void* get_visible_method = il2cpp_->GetMethodPointer_UnityEngine_Cursor_GetVisible();
  if (get_visible_method != nullptr) {
    AssembleUtils::Redirect(get_visible_method, reinterpret_cast<void*>(&Cursor::IsVisible));
  } else {
    LogError("Cursor.get_visible method not found");
  }

  void* set_visible_method = il2cpp_->GetMethodPointer_UnityEngine_Cursor_SetVisible();
  if (set_visible_method != nullptr) {
    AssembleUtils::Redirect(set_visible_method, reinterpret_cast<void*>(&Cursor::SetVisible));
  } else {
    LogError("Cursor.set_visible method not found");
  }

  void* get_lockstate_method = il2cpp_->GetMethodPointer_UnityEngine_Cursor_GetLockState();
  if (get_lockstate_method != nullptr) {
    AssembleUtils::Redirect(get_lockstate_method, reinterpret_cast<void*>(&Cursor::GetLockState));
  } else {
    LogError("Cursor.get_lockState method not found");
  }

  void* set_lockstate_method = il2cpp_->GetMethodPointer_UnityEngine_Cursor_SetLockState();
  if (set_lockstate_method != nullptr) {
    AssembleUtils::Redirect(set_lockstate_method, reinterpret_cast<void*>(&Cursor::SetLockState));
  } else {
    LogError("Cursor.set_lockState method not found");
  }
}

bool Cursor::IsVisible() {
  return is_visible_;
}

void Cursor::SetVisible(bool value) {
  is_visible_ = value;
  if (force_show_cursor_ || (PlatformUtils::IsMac() && !PlatformUtils::IsWindowFocused())) {
    ApplyCursorVisibility(true);
    return;
  }
  ApplyCursorVisibility(value);
}

CursorLockMode Cursor::GetLockState() {
  return lock_state_;
}

void Cursor::SetLockState(CursorLockMode mode) {
  const CursorLockMode prev_mode = lock_state_;
  lock_state_ = mode;
  // 还原 Windows/Unity 原生 Cursor.lockState 语义：进出 Locked 状态时将虚拟鼠标
  // 逻辑坐标归中到渲染窗口中心，避免解锁瞬间仍滞留在进场前点击的 UI 按钮位置。
  const bool crossed_locked_boundary =
      (prev_mode == CursorLockMode::Locked) != (mode == CursorLockMode::Locked);
  if (crossed_locked_boundary) {
    InputManager::GetInstance().CenterMousePosition();
  }
  if (force_show_cursor_) {
    ApplyCursorLockState(CursorLockMode::None, false);
    return;
  }
  ApplyCursorLockState(lock_state_, true);
}

void Cursor::ForceShowCursor() {
  force_show_cursor_ = true;
  ApplyCursorLockState(CursorLockMode::None, false);
  ApplyCursorVisibility(true);
}

void Cursor::CancelForceShowCursor() {
  if (!force_show_cursor_) {
    return;
  }
  force_show_cursor_ = false;
  ApplyCursorLockState(lock_state_, true);
  ApplyCursorVisibility(PlatformUtils::IsMac() && !PlatformUtils::IsWindowFocused() ? true : is_visible_);
}

void Cursor::SyncMacCursorLock() {
  if (!PlatformUtils::IsMac()) {
    return;
  }
  if (force_show_cursor_ || !PlatformUtils::IsWindowFocused()) {
    ApplyCursorLockState(CursorLockMode::None, false);
    ApplyCursorVisibility(true);
    return;
  }
  ApplyCursorLockState(lock_state_, true);
  ApplyCursorVisibility(is_visible_);
}

}  // namespace unideskinput
