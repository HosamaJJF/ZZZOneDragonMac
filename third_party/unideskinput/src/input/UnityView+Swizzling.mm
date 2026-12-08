#include "input/UnityView+Swizzling.h"

#include <dispatch/dispatch.h>

#import <UIKit/UIKit.h>
#import <objc/message.h>
#import <objc/runtime.h>

#include "input/cursor.h"
#include "input/input_manager.h"
#include "input/source/mouse_position_provider.h"
#include "utils/platform_utils.h"

using namespace unideskinput;

namespace unideskinput {
namespace {

char kTouchButtonsKey = 0;

NSHashTable<UITouch*>* ActiveDirectTouches() {
  static NSHashTable<UITouch*>* table = nil;
  if (table == nil) {
    table = [NSHashTable hashTableWithOptions:
        (NSPointerFunctionsObjectPointerPersonality | NSPointerFunctionsWeakMemory)];
  }
  return table;
}

bool IsIndirectPointerTouch(UITouch* touch) {
  if (touch == nil) {
    return false;
  }
  return touch.type == UITouchTypeIndirectPointer;
}

NSUInteger PruneAndCountLiveDirectTouches(NSHashTable<UITouch*>* table) {
  NSArray<UITouch*>* live = table.allObjects;
  NSUInteger count = 0;
  for (UITouch* touch in live) {
    const UITouchPhase p = touch.phase;
    if (p == UITouchPhaseEnded || p == UITouchPhaseCancelled) {
      [table removeObject:touch];
    } else {
      count++;
    }
  }
  return count;
}

}  // namespace

void ResetDirectTouchTrackingForTest() {
  [ActiveDirectTouches() removeAllObjects];
  InputManager::GetInstance().SetDirectTouchActive(false);
}

void HandleUnityViewTouches(
    UIView* view,
    NSSet<UITouch*>* touches,
    UIEvent* event,
    UITouchPhase fallback_phase,
    void (^forward_original)(NSSet<UITouch*>*)) {
  if (view != nil) {
    PlatformUtils::SetUnityView(view);
  }
  if (touches.count == 0) {
    return;
  }

  auto& mgr = InputManager::GetInstance();
  if (!mgr.IsInitialized()) {
    if (forward_original != nil) {
      forward_original(touches);
    }
    return;
  }

  NSMutableSet<UITouch*>* direct_touches = nil;
  NSMutableSet<UITouch*>* pointer_touches = nil;

  for (UITouch* touch in touches) {
    if (IsIndirectPointerTouch(touch)) {
      if (pointer_touches == nil) {
        pointer_touches = [NSMutableSet setWithCapacity:touches.count];
      }
      [pointer_touches addObject:touch];
    } else {
      if (direct_touches == nil) {
        direct_touches = [NSMutableSet setWithCapacity:touches.count];
      }
      [direct_touches addObject:touch];
    }
  }

  // 1. 直接触控（触屏单指/多点触控、Apple Pencil、MaaTools 注入触控）：
  //    原样透传给 Unity 原生触控管线，确保游戏切换至触屏 UI 时可正常多点触控与点击任意位置。
  if (direct_touches.count > 0) {
    NSHashTable<UITouch*>* active = ActiveDirectTouches();
    const bool phase_ending =
        (fallback_phase == UITouchPhaseEnded || fallback_phase == UITouchPhaseCancelled);
    for (UITouch* touch in direct_touches) {
      const UITouchPhase p = touch.phase;
      if (phase_ending || p == UITouchPhaseEnded || p == UITouchPhaseCancelled) {
        [active removeObject:touch];
      } else {
        [active addObject:touch];
      }
    }
    const NSUInteger live_count = PruneAndCountLiveDirectTouches(active);
    mgr.SetDirectTouchActive(live_count > 0);

    // 单指直接触控且光标未锁定时，同步刷新游戏鼠标坐标（仅坐标、不发重复左键），
    // 防止读取 Input.mousePosition 的脚本拿到旧鼠标位置。
    if (!phase_ending && live_count == 1 &&
        Cursor::GetLockState() != CursorLockMode::Locked) {
      UITouch* sole_touch = direct_touches.anyObject;
      if (sole_touch != nil) {
        float ux = 0.0f;
        float uy = 0.0f;
        if (MousePositionProvider::ConvertViewPointToUnity(
                view, [sole_touch locationInView:view], mgr.GetIl2CppRuntime(), &ux, &uy)) {
          mgr.OnPointerPositionFromView(ux, uy, false);
        }
      }
    }

    if (forward_original != nil) {
      forward_original(direct_touches);
    }
  }

  // 2. 间接指针点击（鼠标 / 触控板在 Mac Catalyst 上生成的 UITouchTypeIndirectPointer）：
  //    抑制 Unity 原生触屏响应（避免 PC 模式下双击或误切 UI），同时转为精确虚拟鼠标位置与按键，
  //    覆盖 GCMouse 未上报的触控板点击与 UIKit 指针事件（对齐 EndPlayDesktop）。
  if (pointer_touches.count > 0) {
    for (UITouch* touch in pointer_touches) {
      const bool ended =
          (fallback_phase == UITouchPhaseEnded || fallback_phase == UITouchPhaseCancelled) ||
          (touch.phase == UITouchPhaseEnded || touch.phase == UITouchPhaseCancelled);
      const bool began =
          !ended && ((fallback_phase == UITouchPhaseBegan) || (touch.phase == UITouchPhaseBegan));

      if (Cursor::GetLockState() != CursorLockMode::Locked) {
        float ux = 0.0f;
        float uy = 0.0f;
        if (MousePositionProvider::ConvertViewPointToUnity(
                view, [touch locationInView:view], mgr.GetIl2CppRuntime(), &ux, &uy)) {
          mgr.OnPointerPositionFromView(ux, uy, !began && !ended);
        }
      }

      if (began) {
        const NSUInteger buttons =
            (event != nil && event.buttonMask != 0) ? event.buttonMask : UIEventButtonMaskPrimary;
        objc_setAssociatedObject(
            touch, &kTouchButtonsKey, @(buttons), OBJC_ASSOCIATION_RETAIN_NONATOMIC);
      }
      if (began || ended) {
        NSNumber* stored = objc_getAssociatedObject(touch, &kTouchButtonsKey);
        const NSUInteger buttons =
            stored != nil ? stored.unsignedIntegerValue : UIEventButtonMaskPrimary;
        for (int button = 0; button < 5; ++button) {
          if ((buttons & (1u << button)) != 0) {
            mgr.OnPointerButtonFromView(button, began);
          }
        }
        if (ended) {
          objc_setAssociatedObject(touch, &kTouchButtonsKey, nil, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
        }
      }
    }
  }
}

}  // namespace unideskinput

@implementation NSObject (UnityViewSwizzling)

- (void)swizzleInstanceMethod:(SEL)origSelector withMethod:(SEL)newSelector {
  Class cls = [self class];
  // If current class doesn't exist selector, then get super
  Method originalMethod = class_getInstanceMethod(cls, origSelector);
  Method swizzledMethod = class_getInstanceMethod(cls, newSelector);
  if (originalMethod == nullptr || swizzledMethod == nullptr) {
    return;
  }

  // Add selector if it doesn't exist, implement append with method
  if (class_addMethod(cls,
          origSelector,
          method_getImplementation(swizzledMethod),
          method_getTypeEncoding(swizzledMethod))) {
    // Replace class instance method, added if selector not exist
    // For class cluster, it always adds new selector here
    class_replaceMethod(cls,
        newSelector,
        method_getImplementation(originalMethod),
        method_getTypeEncoding(originalMethod));
  } else {
    // SwizzleMethod maybe belongs to super
    class_replaceMethod(cls,
        newSelector,
        class_replaceMethod(cls,
            origSelector,
            method_getImplementation(swizzledMethod),
            method_getTypeEncoding(swizzledMethod)),
        method_getTypeEncoding(originalMethod));
  }
}

static NSArray* keyCommandsReplacement;

static NSArray* createKeyCommandsReplacement() {
  NSString* baseLayout = @"1234567890-=qwertyuiop[]asdfghjkl;'\\`zxcvbnm,./!@#$%^&*()_+{}:\"|<>?~ \t\r\b\\";
  NSString* numpadLayout = @"1234567890-=*+/.\r";
  NSString* upperCaseLetters = @"QWERTYUIOPASDFGHJKLZXCVBNM";

  NSMutableArray* commands = [NSMutableArray array];

  void (^addKey)(NSString* keyName, UIKeyModifierFlags modifierFlags) = ^(NSString* keyName, UIKeyModifierFlags modifierFlags) {
    UIKeyCommand* command = [UIKeyCommand keyCommandWithInput:keyName modifierFlags:modifierFlags action:@selector(UnideskInput_UnityView_handleCommand:)];
    [commands addObject:command];
  };

  for (NSInteger i = 0; i < baseLayout.length; ++i) {
    NSString* input = [baseLayout substringWithRange:NSMakeRange(i, 1)];
    addKey(input, kNilOptions);
  }
  for (NSInteger i = 0; i < numpadLayout.length; ++i) {
    NSString* input = [numpadLayout substringWithRange:NSMakeRange(i, 1)];
    addKey(input, UIKeyModifierNumericPad);
  }
  for (NSInteger i = 0; i < upperCaseLetters.length; ++i) {
    NSString* input = [upperCaseLetters substringWithRange:NSMakeRange(i, 1)];
    addKey(input, UIKeyModifierShift);
  }

  // pageUp, pageDown
  addKey(UIKeyInputPageUp, kNilOptions);
  addKey(UIKeyInputPageDown, kNilOptions);

  // up, down, left, right, esc
  addKey(UIKeyInputUpArrow, kNilOptions);
  addKey(UIKeyInputDownArrow, kNilOptions);
  addKey(UIKeyInputLeftArrow, kNilOptions);
  addKey(UIKeyInputRightArrow, kNilOptions);
  addKey(UIKeyInputEscape, kNilOptions);

  // F1-F12
  addKey(UIKeyInputF1, kNilOptions);
  addKey(UIKeyInputF2, kNilOptions);
  addKey(UIKeyInputF3, kNilOptions);
  addKey(UIKeyInputF4, kNilOptions);
  addKey(UIKeyInputF5, kNilOptions);
  addKey(UIKeyInputF6, kNilOptions);
  addKey(UIKeyInputF7, kNilOptions);
  addKey(UIKeyInputF8, kNilOptions);
  addKey(UIKeyInputF9, kNilOptions);
  addKey(UIKeyInputF10, kNilOptions);
  addKey(UIKeyInputF11, kNilOptions);
  addKey(UIKeyInputF12, kNilOptions);

  // caps Lock, shift, control, option, command
  addKey(@"", UIKeyModifierAlphaShift);
  addKey(@"", UIKeyModifierShift);
  addKey(@"", UIKeyModifierControl);
  addKey(@"", UIKeyModifierAlternate);
  addKey(@"", UIKeyModifierCommand);

  return commands;
}

static bool hasFirstResponderInHierarchy(UIView* view) {
  if (view.isFirstResponder) {
    return true;
  }

  for (UIView* subview in view.subviews) {
    if (hasFirstResponderInHierarchy(subview)) {
      return true;
    }
  }

  return false;
}

static bool isTextInputKeyboardVisible() {
  Class keyboard_delegate_class = objc_getClass("KeyboardDelegate");
  if (keyboard_delegate_class == nullptr) {
    return false;
  }

  id keyboard_delegate = ((id (*)(id, SEL))objc_msgSend)(keyboard_delegate_class, sel_registerName("Instance"));
  if (keyboard_delegate == nil) {
    return false;
  }

  NSUInteger status = ((NSUInteger (*)(id, SEL))objc_msgSend)(keyboard_delegate, sel_registerName("status"));
  return status == 0;
}

- (NSArray*)UnideskInput_UnityView_keyCommands {
  if (isTextInputKeyboardVisible() || hasFirstResponderInHierarchy((UIView*)self)) {
    return nil;
  }
  if (keyCommandsReplacement == nil) {
    keyCommandsReplacement = createKeyCommandsReplacement();
  }
  return keyCommandsReplacement;
}

- (void)UnideskInput_UnityView_handleCommand:(id)command {
}

- (void)UnideskInput_UnityView_touchesBegan:(NSSet*)touches withEvent:(UIEvent*)event {
  HandleUnityViewTouches((UIView*)self, touches, event, UITouchPhaseBegan, ^(NSSet<UITouch*>* forward) {
    [self UnideskInput_UnityView_touchesBegan:forward withEvent:event];
  });
}

- (void)UnideskInput_UnityView_touchesEnded:(NSSet*)touches withEvent:(UIEvent*)event {
  HandleUnityViewTouches((UIView*)self, touches, event, UITouchPhaseEnded, ^(NSSet<UITouch*>* forward) {
    [self UnideskInput_UnityView_touchesEnded:forward withEvent:event];
  });
}

- (void)UnideskInput_UnityView_touchesCancelled:(NSSet*)touches withEvent:(UIEvent*)event {
  HandleUnityViewTouches((UIView*)self, touches, event, UITouchPhaseCancelled, ^(NSSet<UITouch*>* forward) {
    [self UnideskInput_UnityView_touchesCancelled:forward withEvent:event];
  });
}

- (void)UnideskInput_UnityView_touchesMoved:(NSSet*)touches withEvent:(UIEvent*)event {
  HandleUnityViewTouches((UIView*)self, touches, event, UITouchPhaseMoved, ^(NSSet<UITouch*>* forward) {
    [self UnideskInput_UnityView_touchesMoved:forward withEvent:event];
  });
}

- (BOOL)UnideskInput_UnityView_prefersPointerLocked {
  if (PlatformUtils::IsMac()) {
    return [self UnideskInput_UnityView_prefersPointerLocked];
  }
  return !Cursor::IsVisible();
}

@end

__attribute__((visibility("hidden")))
@interface UnityViewSwizzleLoader : NSObject
@end

@implementation UnityViewSwizzleLoader

+ (void)load {
  // Wait for UnityView to be loaded
  dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
    Class cls;

    while ((cls = objc_getClass("UnityView")) == nil) {
      [NSThread sleepForTimeInterval:0.1];
    }

    dispatch_async(dispatch_get_main_queue(), ^{
      [self swizzle];
    });
  });
}

+ (void)swizzle {
  Class unity_view_cls = objc_getClass("UnityView");
  if (unity_view_cls == Nil) {
    return;
  }

  // Disable legacy keyboard handler and the alert sound of unhandled keys.
  [unity_view_cls swizzleInstanceMethod:sel_getUid("keyCommands") withMethod:@selector(UnideskInput_UnityView_keyCommands)];

  // Split touch inputs: pass direct/multi-touch through to Unity and convert indirect pointer touches to mouse input.
  [unity_view_cls swizzleInstanceMethod:@selector(touchesBegan:withEvent:) withMethod:@selector(UnideskInput_UnityView_touchesBegan:withEvent:)];
  [unity_view_cls swizzleInstanceMethod:@selector(touchesEnded:withEvent:) withMethod:@selector(UnideskInput_UnityView_touchesEnded:withEvent:)];
  [unity_view_cls swizzleInstanceMethod:@selector(touchesCancelled:withEvent:) withMethod:@selector(UnideskInput_UnityView_touchesCancelled:withEvent:)];
  [unity_view_cls swizzleInstanceMethod:@selector(touchesMoved:withEvent:) withMethod:@selector(UnideskInput_UnityView_touchesMoved:withEvent:)];

  // Supports iOS/iPadOS pointer lock only; on macOS/Mac Catalyst cursor lock is managed via CoreGraphics.
  if (!PlatformUtils::IsMac()) {
    Class vc_cls = objc_getClass("UnityViewControllerBase");
    if (vc_cls != Nil) {
      [vc_cls swizzleInstanceMethod:@selector(prefersPointerLocked) withMethod:@selector(UnideskInput_UnityView_prefersPointerLocked)];
    }
  }
}

@end
