#include "input/source/mouse_input_source.h"

#include <mach/mach_time.h>

#import <CoreGraphics/CoreGraphics.h>
#import <Foundation/Foundation.h>
#import <GameController/GameController.h>
#import <objc/message.h>

#include "input/cursor.h"
#include "input/input_manager.h"
#include "input/source/mouse_position_provider.h"
#include "utils/platform_utils.h"

namespace unideskinput {

static constexpr int kMouseMaxPollingRate = 125;
static constexpr double kMouseMinPollingInterval = 1000.0 / kMouseMaxPollingRate;

static double TicksToMilliseconds(uint64_t ticks) {
  static mach_timebase_info_data_t timebase{};
  if (timebase.denom == 0) {
    mach_timebase_info(&timebase);
  }
  return (double)ticks * timebase.numer / timebase.denom / 1000000.0;
}

static void RunOnMain(void (^block)(void)) {
  if ([NSThread isMainThread]) {
    block();
  } else {
    dispatch_async(dispatch_get_main_queue(), block);
  }
}

static bool IsCurrentCursorInGameContent() {
  if (!PlatformUtils::IsMac() || Cursor::GetLockState() == CursorLockMode::Locked) {
    return true;
  }
  id game_win = PlatformUtils::FindGameNSWindow();
  if (game_win == nil) {
    return false;
  }
  SEL sel_loc = sel_registerName("mouseLocationOutsideOfEventStream");
  SEL sel_content_layout = sel_registerName("contentLayoutRect");
  if ([game_win respondsToSelector:sel_loc] &&
      [game_win respondsToSelector:sel_content_layout]) {
    CGPoint loc = ((CGPoint (*)(id, SEL))objc_msgSend)(game_win, sel_loc);
    CGRect content = ((CGRect (*)(id, SEL))objc_msgSend)(game_win, sel_content_layout);
    if (content.size.width > 0 && content.size.height > 0 &&
        !CGRectContainsPoint(content, loc)) {
      return false;
    }
  }
  return true;
}

// 判断 NSEvent 的按下事件是否落在游戏主窗口的内容区（排除标题栏与偏好设置窗口）。
static bool IsMouseDownInGameContent(NSObject* event) {
  id game_win = PlatformUtils::FindGameNSWindow();
  if (game_win == nil) {
    return false;
  }
  SEL sel_window = sel_registerName("window");
  if ([event respondsToSelector:sel_window]) {
    id event_win = ((id (*)(id, SEL))objc_msgSend)(event, sel_window);
    if (event_win != nil && event_win != game_win) {
      return false;
    }
  }
  if (Cursor::GetLockState() == CursorLockMode::Locked) {
    return true;
  }
  SEL sel_loc = sel_registerName("locationInWindow");
  SEL sel_content_layout = sel_registerName("contentLayoutRect");
  if ([event respondsToSelector:sel_loc] &&
      [game_win respondsToSelector:sel_content_layout]) {
    CGPoint loc = ((CGPoint (*)(id, SEL))objc_msgSend)(event, sel_loc);
    CGRect content = ((CGRect (*)(id, SEL))objc_msgSend)(game_win, sel_content_layout);
    if (content.size.width > 0 && content.size.height > 0 &&
        !CGRectContainsPoint(content, loc)) {
      return false;
    }
  }
  return true;
}

// NSEvent types and masks, spelled out because the public target builds against
// the iphoneos SDK, which has no AppKit headers.
static constexpr uint64_t kNSEventTypeLeftMouseDown = 1;
static constexpr uint64_t kNSEventTypeLeftMouseUp = 2;
static constexpr uint64_t kNSEventTypeRightMouseDown = 3;
static constexpr uint64_t kNSEventTypeRightMouseUp = 4;
static constexpr uint64_t kNSEventTypeMouseMoved = 5;
static constexpr uint64_t kNSEventTypeLeftMouseDragged = 6;
static constexpr uint64_t kNSEventTypeRightMouseDragged = 7;
static constexpr uint64_t kNSEventTypeOtherMouseDown = 25;
static constexpr uint64_t kNSEventTypeOtherMouseUp = 26;
static constexpr uint64_t kNSEventTypeOtherMouseDragged = 27;

struct MouseInputSource::State {
  MouseSource source = MouseSource::GCMouse;
  id mouse_connect_observer = nil;
  id event_monitor = nil;
  bool host_pointer_monitor_installed = false;
  float accumulated_x = 0.0f;
  float accumulated_y = 0.0f;
  uint64_t last_move_time = 0;
};

MouseInputSource::MouseInputSource(MouseSource source, Il2CppRuntime* il2cpp)
    : state_(std::make_unique<State>()) {
  mouse_position_provider_ = std::make_unique<MousePositionProvider>(il2cpp,
      [this](float x, float y) {
        NotifyMousePositionChanged(x, y);
      });

  SetSource(source);
}

MouseInputSource::~MouseInputSource() {
  Teardown();
}

void MouseInputSource::SetSource(MouseSource source) {
  Teardown();
  state_->source = source;

  // 在 macOS 上始终安装本应用 NSEvent 监听器，以覆盖 GCMouse 不会上报的
  // 触控板、macOS 27 多点触控光标移动与非硬件鼠标事件（与 EndPlayDesktop 对齐）。
  SetupAppKit();
  if (source == MouseSource::GCMouse) {
    SetupGameController();
  }
}

MouseSource MouseInputSource::GetSource() const {
  return state_->source;
}

void MouseInputSource::OnResolutionChanged() {
  mouse_position_provider_->OnResolutionChanged();
}

void MouseInputSource::Teardown() {
  if (state_->mouse_connect_observer != nil) {
    [[NSNotificationCenter defaultCenter] removeObserver:state_->mouse_connect_observer];
    state_->mouse_connect_observer = nil;
  }

  for (GCMouse* mouse in [GCMouse mice]) {
    mouse.mouseInput.leftButton.pressedChangedHandler = nil;
    mouse.mouseInput.rightButton.pressedChangedHandler = nil;
    mouse.mouseInput.middleButton.pressedChangedHandler = nil;
    for (GCDeviceButtonInput* button in mouse.mouseInput.auxiliaryButtons) {
      button.pressedChangedHandler = nil;
    }
    mouse.mouseInput.mouseMovedHandler = nil;
  }

  if (state_->event_monitor != nil) {
    Class cls = NSClassFromString(@"NSEvent");
    SEL remove_selector = NSSelectorFromString(@"removeMonitor:");
    if (cls != nil && [cls respondsToSelector:remove_selector]) {
      ((void (*)(id, SEL, id))objc_msgSend)(cls, remove_selector, state_->event_monitor);
    }
    state_->event_monitor = nil;
  }
  state_->host_pointer_monitor_installed = false;
  InputManager::GetInstance().SetHostPointerEventMonitorActive(false);
}

void MouseInputSource::SetupGameController() {
  auto attach = [this](GCMouse* mouse) {
    auto handle_button = [this](int idx, BOOL pressed) {
      RunOnMain(^{
        if (pressed != NO && !IsCurrentCursorInGameContent()) {
          return;
        }
        if (Cursor::GetLockState() != CursorLockMode::Locked) {
          mouse_position_provider_->Update();
        }
        NotifyMouseButtonChanged(idx, pressed != NO);
      });
    };

    mouse.mouseInput.leftButton.pressedChangedHandler = ^(GCControllerButtonInput* button, float value, BOOL pressed) {
      handle_button(0, pressed);
    };
    mouse.mouseInput.rightButton.pressedChangedHandler = ^(GCControllerButtonInput* button, float value, BOOL pressed) {
      handle_button(1, pressed);
    };
    mouse.mouseInput.middleButton.pressedChangedHandler = ^(GCControllerButtonInput* button, float value, BOOL pressed) {
      handle_button(2, pressed);
    };

    NSArray<GCDeviceButtonInput*>* auxButtons = mouse.mouseInput.auxiliaryButtons;
    for (int i = 0; i < auxButtons.count; i++) {
      const int idx = 3 + i;
      auxButtons[i].pressedChangedHandler = ^(GCControllerButtonInput* button, float value, BOOL pressed) {
        handle_button(idx, pressed);
      };
    }

    mouse.mouseInput.mouseMovedHandler = ^(GCMouseInput* input, float deltaX, float deltaY) {
      // macOS 上已安装本应用 NSEvent 监听器时，相对位移统一由 NSEvent 驱动，避免双倍累加。
      if (state_->host_pointer_monitor_installed) {
        return;
      }
      RunOnMain(^{
        AccumulateMouseMove(deltaX, deltaY);
      });
    };
  };

  for (GCMouse* mouse in [GCMouse mice]) {
    attach(mouse);
  }

  state_->mouse_connect_observer =
      [[NSNotificationCenter defaultCenter] addObserverForName:GCMouseDidConnectNotification
                                                        object:nil
                                                         queue:[NSOperationQueue mainQueue]
                                                    usingBlock:^(NSNotification* notification) {
                                                      if ([notification.object isKindOfClass:[GCMouse class]]) {
                                                        attach((GCMouse*)notification.object);
                                                      }
                                                    }];
}

void MouseInputSource::SetupAppKit() {
  if (!PlatformUtils::IsMac()) {
    return;
  }

  Class cls = NSClassFromString(@"NSEvent");
  if (cls == nil) {
    return;
  }

  SEL add_selector = NSSelectorFromString(@"addLocalMonitorForEventsMatchingMask:handler:");
  if (![cls respondsToSelector:add_selector]) {
    return;
  }

  uint64_t mask = (1ULL << kNSEventTypeLeftMouseDown) | (1ULL << kNSEventTypeLeftMouseUp) |
      (1ULL << kNSEventTypeRightMouseDown) | (1ULL << kNSEventTypeRightMouseUp) |
      (1ULL << kNSEventTypeOtherMouseDown) | (1ULL << kNSEventTypeOtherMouseUp) |
      (1ULL << kNSEventTypeMouseMoved) | (1ULL << kNSEventTypeLeftMouseDragged) |
      (1ULL << kNSEventTypeRightMouseDragged) | (1ULL << kNSEventTypeOtherMouseDragged);

  SEL sel_type = sel_registerName("type");
  SEL sel_button_number = sel_registerName("buttonNumber");
  SEL sel_delta_x = sel_registerName("deltaX");
  SEL sel_delta_y = sel_registerName("deltaY");

  auto add_monitor = reinterpret_cast<id (*)(id, SEL, uint64_t, id)>(objc_msgSend);
  state_->event_monitor = add_monitor(cls, add_selector, mask, ^NSObject*(NSObject* event) {
    uint64_t type = ((NSUInteger (*)(id, SEL))objc_msgSend)(event, sel_type);

    switch (type) {
      case kNSEventTypeLeftMouseDown:
        if (IsMouseDownInGameContent(event)) {
          if (Cursor::GetLockState() != CursorLockMode::Locked) {
            mouse_position_provider_->Update();
          }
          NotifyMouseButtonChanged(0, true);
        }
        break;
      case kNSEventTypeLeftMouseUp:
        if (Cursor::GetLockState() != CursorLockMode::Locked) {
          mouse_position_provider_->Update();
        }
        NotifyMouseButtonChanged(0, false);
        break;
      case kNSEventTypeRightMouseDown:
        if (IsMouseDownInGameContent(event)) {
          if (Cursor::GetLockState() != CursorLockMode::Locked) {
            mouse_position_provider_->Update();
          }
          NotifyMouseButtonChanged(1, true);
        }
        break;
      case kNSEventTypeRightMouseUp:
        if (Cursor::GetLockState() != CursorLockMode::Locked) {
          mouse_position_provider_->Update();
        }
        NotifyMouseButtonChanged(1, false);
        break;
      case kNSEventTypeOtherMouseDown:
        if (IsMouseDownInGameContent(event)) {
          if (Cursor::GetLockState() != CursorLockMode::Locked) {
            mouse_position_provider_->Update();
          }
          NSInteger button = ((NSInteger (*)(id, SEL))objc_msgSend)(event, sel_button_number);
          NotifyMouseButtonChanged((int)button, true);
        }
        break;
      case kNSEventTypeOtherMouseUp: {
        if (Cursor::GetLockState() != CursorLockMode::Locked) {
          mouse_position_provider_->Update();
        }
        NSInteger button = ((NSInteger (*)(id, SEL))objc_msgSend)(event, sel_button_number);
        NotifyMouseButtonChanged((int)button, false);
        break;
      }
      case kNSEventTypeMouseMoved: {
        if (Cursor::GetLockState() == CursorLockMode::Locked) {
          if (PlatformUtils::IsWindowFocused()) {
            CGFloat delta_x = ((CGFloat (*)(id, SEL))objc_msgSend)(event, sel_delta_x);
            CGFloat delta_y = ((CGFloat (*)(id, SEL))objc_msgSend)(event, sel_delta_y);
            if (delta_x != 0.0 || delta_y != 0.0) {
              AccumulateMouseMove((float)delta_x, -(float)delta_y);
            }
          }
        } else if (PlatformUtils::IsWindowFocused()) {
          state_->accumulated_x = 0.0f;
          state_->accumulated_y = 0.0f;
          // 非锁定时立即刷新绝对鼠标坐标，覆盖任何未触发 hover 的光标/多点触控移动。
          mouse_position_provider_->Update();
        }
        break;
      }
      case kNSEventTypeLeftMouseDragged:
      case kNSEventTypeRightMouseDragged:
      case kNSEventTypeOtherMouseDragged: {
        if (PlatformUtils::IsWindowFocused()) {
          CGFloat delta_x = ((CGFloat (*)(id, SEL))objc_msgSend)(event, sel_delta_x);
          CGFloat delta_y = ((CGFloat (*)(id, SEL))objc_msgSend)(event, sel_delta_y);
          if (Cursor::GetLockState() != CursorLockMode::Locked) {
            mouse_position_provider_->Update();
          }
          if (delta_x != 0.0 || delta_y != 0.0) {
            AccumulateMouseMove((float)delta_x, -(float)delta_y);
          }
        }
        break;
      }
      default:
        break;
    }

    return event;
  });

  state_->host_pointer_monitor_installed = (state_->event_monitor != nil);
  InputManager::GetInstance().SetHostPointerEventMonitorActive(state_->host_pointer_monitor_installed);
}

void MouseInputSource::AccumulateMouseMove(float delta_x, float delta_y) {
  state_->accumulated_x += delta_x;
  state_->accumulated_y += delta_y;

  uint64_t now = mach_absolute_time();
  if (TicksToMilliseconds(now - state_->last_move_time) < kMouseMinPollingInterval) {
    return;
  }

  if (Cursor::GetLockState() != CursorLockMode::Locked) {
    mouse_position_provider_->Update();
  }
  NotifyMouseMoved(state_->accumulated_x, state_->accumulated_y);

  state_->last_move_time = now;
  state_->accumulated_x = 0.0f;
  state_->accumulated_y = 0.0f;
}

}  // namespace unideskinput
