#include "input/source/mouse_scroll_input_source.h"

#include <cmath>

#import <Foundation/Foundation.h>
#import <GameController/GameController.h>
#import <UIKit/UIKit.h>
#import <objc/message.h>

#include "utils/platform_utils.h"
#include "utils/task_utils.h"

typedef void (^ScrollGestureCallback)(float x, float y);

@interface ScrollGestureHandler : NSObject {
  float _scrollY;
  ScrollGestureCallback _callback;
}
- (instancetype)initWithCallback:(ScrollGestureCallback)callback;
- (void)handleDiscreteScrollGesture:(UIPanGestureRecognizer*)gesture;
- (void)handleContinuousScrollGesture:(UIPanGestureRecognizer*)gesture;
@end

@implementation ScrollGestureHandler

- (instancetype)initWithCallback:(ScrollGestureCallback)callback {
  self = [super init];
  if (self) {
    _scrollY = 0.0f;
    _callback = callback;
  }
  return self;
}

- (void)handleDiscreteScrollGesture:(UIPanGestureRecognizer*)gesture {
  if (gesture.state == UIGestureRecognizerStateBegan ||
      gesture.state == UIGestureRecognizerStateChanged) {
    CGPoint translation = [gesture translationInView:gesture.view];

    if (fabs(translation.y) > 0.0001 && fabs(translation.x) < fabs(translation.y)) {
      if (_callback != nil) _callback(0, translation.y);
    }

    [gesture setTranslation:CGPointZero inView:gesture.view];
  }
}

- (void)handleContinuousScrollGesture:(UIPanGestureRecognizer*)gesture {
  if (gesture.state == UIGestureRecognizerStateBegan) {
    _scrollY = 0;
  }
  if (gesture.state == UIGestureRecognizerStateBegan ||
      gesture.state == UIGestureRecognizerStateChanged) {
    CGPoint translation = [gesture translationInView:gesture.view];

    if (fabs(translation.y) > 0.0001 && fabs(translation.x) < fabs(translation.y)) {
      _scrollY += translation.y;

      for (int i = 0; i < 15; i++) {
        if (fabs(_scrollY) < 10) {
          break;
        }
        if (_scrollY > 0) {
          _scrollY -= 10;
          if (_callback != nil) _callback(0, 10);
        } else {
          _scrollY += 10;
          if (_callback != nil) _callback(0, -10);
        }
      }
    }

    [gesture setTranslation:CGPointZero inView:gesture.view];
  }
  if (gesture.state == UIGestureRecognizerStateEnded ||
      gesture.state == UIGestureRecognizerStateFailed ||
      gesture.state == UIGestureRecognizerStateCancelled) {
    _scrollY = 0;
  }
}

@end

namespace unideskinput {

// NSEvent type and mask for the wheel, spelled out because the public target
// builds against the iphoneos SDK, which has no AppKit headers.
static constexpr uint64_t kNSEventTypeScrollWheel = 22;

struct MouseScrollInputSource::State {
  MouseScrollSource mode = MouseScrollSource::PanGesture;
  id mouse_connect_observer = nil;
  id event_monitor = nil;
  ScrollGestureHandler* gesture_handler = nil;
  UIPanGestureRecognizer* discrete_gesture = nil;
  UIPanGestureRecognizer* continuous_gesture = nil;
};

MouseScrollInputSource::MouseScrollInputSource(MouseScrollSource source)
    : state_(std::make_unique<State>()) {
  SetSource(source);
}

MouseScrollInputSource::~MouseScrollInputSource() {
  Teardown();
}

void MouseScrollInputSource::SetSource(MouseScrollSource source) {
  Teardown();
  state_->mode = source;

  if (source == MouseScrollSource::GCMouse) {
    SetupGameController();
  } else if (source == MouseScrollSource::AppKit) {
    SetupAppKit();
  } else {
    SetupPanGesture();
  }
}

MouseScrollSource MouseScrollInputSource::GetSource() const {
  return state_->mode;
}

void MouseScrollInputSource::Teardown() {
  if (state_->mouse_connect_observer != nil) {
    [[NSNotificationCenter defaultCenter] removeObserver:state_->mouse_connect_observer];
    state_->mouse_connect_observer = nil;
  }

  // Dropping the handler from every connected mouse also covers a mouse that
  // was connected before the source switched away from GCMouse.
  for (GCMouse* mouse in [GCMouse mice]) {
    mouse.mouseInput.scroll.valueChangedHandler = nil;
  }

  UIView* view = PlatformUtils::GetUnityView();
  if (state_->discrete_gesture != nil) {
    [view removeGestureRecognizer:state_->discrete_gesture];
    state_->discrete_gesture = nil;
  }
  if (state_->continuous_gesture != nil) {
    [view removeGestureRecognizer:state_->continuous_gesture];
    state_->continuous_gesture = nil;
  }

  state_->gesture_handler = nil;

  if (state_->event_monitor != nil) {
    Class cls = NSClassFromString(@"NSEvent");
    SEL remove_selector = NSSelectorFromString(@"removeMonitor:");
    if (cls != nil && [cls respondsToSelector:remove_selector]) {
      ((void (*)(id, SEL, id))objc_msgSend)(cls, remove_selector, state_->event_monitor);
    }
    state_->event_monitor = nil;
  }
}

void MouseScrollInputSource::SetupGameController() {
  auto attach = [this](GCMouse* mouse) {
    mouse.mouseInput.scroll.valueChangedHandler = ^(GCControllerDirectionPad* dpad, float x, float y) {
      NotifyMouseScroll(x, y);
    };
  };

  for (GCMouse* mouse in [GCMouse mice]) {
    attach(mouse);
  }

  // Kept so it can be removed when the source switches or the owner goes away.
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

void MouseScrollInputSource::SetupAppKit() {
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

  SEL sel_delta_x = sel_registerName("scrollingDeltaX");
  SEL sel_delta_y = sel_registerName("scrollingDeltaY");
  SEL sel_precise = sel_registerName("hasPreciseScrollingDeltas");

  auto add_monitor = reinterpret_cast<id (*)(id, SEL, uint64_t, id)>(objc_msgSend);
  state_->event_monitor = add_monitor(cls, add_selector, 1ULL << kNSEventTypeScrollWheel, ^NSObject*(NSObject* event) {
    CGFloat delta_x = ((CGFloat (*)(id, SEL))objc_msgSend)(event, sel_delta_x);
    CGFloat delta_y = ((CGFloat (*)(id, SEL))objc_msgSend)(event, sel_delta_y);
    if (((BOOL (*)(id, SEL))objc_msgSend)(event, sel_precise)) {
      delta_x *= 0.1;
      delta_y *= 0.1;
    }
    NotifyMouseScroll((float)delta_x, (float)delta_y);
    return event;
  });
}

void MouseScrollInputSource::SetupPanGesture() {
  if (PlatformUtils::GetUnityView() == nil) {
    auto condition = []() {
      return PlatformUtils::GetUnityView() != nullptr;
    };
    auto callback = [this]() {
      SetupPanGesture();
    };
    TaskUtils::WaitUntil(1.0f, condition, callback);
    return;
  }

  AttachPanGesture();
}

// Disclaimer: This solution is originally found in Cloud Endfield (WeLink cloud games)
void MouseScrollInputSource::AttachPanGesture() {
  UIView* view = PlatformUtils::GetUnityView();
  if (view == nil || state_->mode != MouseScrollSource::PanGesture ||
      state_->gesture_handler != nil) {
    return;
  }

  state_->gesture_handler = [[ScrollGestureHandler alloc] initWithCallback:^(float deltaX, float deltaY) {
    NotifyMouseScroll(deltaX, deltaY);
  }];

  // Scroll gesture for mouse
  UIPanGestureRecognizer* discrete_gesture =
      [[UIPanGestureRecognizer alloc] initWithTarget:state_->gesture_handler
                                              action:@selector(handleDiscreteScrollGesture:)];
  discrete_gesture.allowedScrollTypesMask = UIScrollTypeMaskDiscrete;
  discrete_gesture.allowedTouchTypes = @[];
  discrete_gesture.cancelsTouchesInView = NO;
  discrete_gesture.delaysTouchesBegan = NO;
  discrete_gesture.delaysTouchesEnded = NO;
  [view addGestureRecognizer:discrete_gesture];
  state_->discrete_gesture = discrete_gesture;

  // Scroll gesture for trackpad
  UIPanGestureRecognizer* continuous_gesture =
      [[UIPanGestureRecognizer alloc] initWithTarget:state_->gesture_handler
                                              action:@selector(handleContinuousScrollGesture:)];
  continuous_gesture.allowedScrollTypesMask = UIScrollTypeMaskContinuous;
  continuous_gesture.allowedTouchTypes = @[];
  continuous_gesture.cancelsTouchesInView = NO;
  continuous_gesture.delaysTouchesBegan = NO;
  continuous_gesture.delaysTouchesEnded = NO;
  [view addGestureRecognizer:continuous_gesture];
  state_->continuous_gesture = continuous_gesture;
}

}  // namespace unideskinput
