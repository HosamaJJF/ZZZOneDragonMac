#include "input/source/mouse_input_source.h"

#include <mach/mach_time.h>

#import <Foundation/Foundation.h>
#import <GameController/GameController.h>
#import <objc/message.h>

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

  if (source == MouseSource::GCMouse) {
    SetupGameController();
  } else {
    SetupAppKit();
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
}

void MouseInputSource::SetupGameController() {
  auto attach = [this](GCMouse* mouse) {
    mouse.mouseInput.leftButton.pressedChangedHandler = ^(GCControllerButtonInput* button, float value, BOOL pressed) {
      NotifyMouseButtonChanged(0, pressed);
    };
    mouse.mouseInput.rightButton.pressedChangedHandler = ^(GCControllerButtonInput* button, float value, BOOL pressed) {
      NotifyMouseButtonChanged(1, pressed);
    };
    mouse.mouseInput.middleButton.pressedChangedHandler = ^(GCControllerButtonInput* button, float value, BOOL pressed) {
      NotifyMouseButtonChanged(2, pressed);
    };

    NSArray<GCDeviceButtonInput*>* auxButtons = mouse.mouseInput.auxiliaryButtons;
    for (int i = 0; i < auxButtons.count; i++) {
      auxButtons[i].pressedChangedHandler = ^(GCControllerButtonInput* button, float value, BOOL pressed) {
        NotifyMouseButtonChanged(3 + i, pressed);
      };
    }

    mouse.mouseInput.mouseMovedHandler = ^(GCMouseInput* input, float deltaX, float deltaY) {
      AccumulateMouseMove(deltaX, deltaY);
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
        NotifyMouseButtonChanged(0, true);
        break;
      case kNSEventTypeLeftMouseUp:
        NotifyMouseButtonChanged(0, false);
        break;
      case kNSEventTypeRightMouseDown:
        NotifyMouseButtonChanged(1, true);
        break;
      case kNSEventTypeRightMouseUp:
        NotifyMouseButtonChanged(1, false);
        break;
      case kNSEventTypeOtherMouseDown: {
        NSInteger button = ((NSInteger (*)(id, SEL))objc_msgSend)(event, sel_button_number);
        NotifyMouseButtonChanged((int)button, true);
        break;
      }
      case kNSEventTypeOtherMouseUp: {
        NSInteger button = ((NSInteger (*)(id, SEL))objc_msgSend)(event, sel_button_number);
        NotifyMouseButtonChanged((int)button, false);
        break;
      }
      default: {
        CGFloat delta_x = ((CGFloat (*)(id, SEL))objc_msgSend)(event, sel_delta_x);
        CGFloat delta_y = ((CGFloat (*)(id, SEL))objc_msgSend)(event, sel_delta_y);
        AccumulateMouseMove((float)delta_x, -(float)delta_y);
        break;
      }
    }

    return event;
  });
}

void MouseInputSource::AccumulateMouseMove(float delta_x, float delta_y) {
  state_->accumulated_x += delta_x;
  state_->accumulated_y += delta_y;

  uint64_t now = mach_absolute_time();
  if (TicksToMilliseconds(now - state_->last_move_time) < kMouseMinPollingInterval) {
    return;
  }

  mouse_position_provider_->Update();
  NotifyMouseMoved(state_->accumulated_x, state_->accumulated_y);

  state_->last_move_time = now;
  state_->accumulated_x = 0.0f;
  state_->accumulated_y = 0.0f;
}

}  // namespace unideskinput
