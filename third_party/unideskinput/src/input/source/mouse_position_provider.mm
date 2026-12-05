#include "input/source/mouse_position_provider.h"

#import <UIKit/UIKit.h>
#import <objc/message.h>

#include "input/cursor.h"
#include "utils/log.h"
#include "utils/platform_utils.h"
#include "utils/task_utils.h"

typedef void (^PointerLocationCallback)(float x, float y);

@interface PointerInteractionDelegate : NSObject <UIPointerInteractionDelegate> {
  PointerLocationCallback _callback;
}
@end

@implementation PointerInteractionDelegate

- (instancetype)initWithCallback:(PointerLocationCallback)callback {
  self = [super init];
  if (self) {
    _callback = callback;
  }
  return self;
}

- (UIPointerRegion*)pointerInteraction:(UIPointerInteraction*)interaction
                      regionForRequest:(UIPointerRegionRequest*)request
                         defaultRegion:(UIPointerRegion*)defaultRegion {
  CGPoint location = request.location;
  if (_callback != nil) {
    _callback(location.x, interaction.view.bounds.size.height - location.y);
  }
  return nil;
}

@end

namespace unideskinput {

namespace {

CGPoint GetAppKitMousePosition() {
  static constexpr int kNSWindowStyleMaskFullScreen = 0x4000;

  static NSObject* nswindow = nil;
  static SEL sel_frame = nullptr;
  static SEL sel_mouse_location = nullptr;
  static SEL sel_style_mask = nullptr;

  UIView* unity_view = PlatformUtils::GetUnityView();
  if (unity_view == nil || unity_view.window == nil) {
    return CGPointZero;
  }

  if (nswindow == nil) {
    NSObject* application = [objc_getClass("NSApplication") valueForKey:@"sharedApplication"];
    NSArray* windows = (NSArray*)[application valueForKey:@"windows"];
    nswindow = windows.firstObject;
    sel_frame = @selector(frame);
    sel_mouse_location = sel_getUid("mouseLocationOutsideOfEventStream");
    sel_style_mask = sel_getUid("styleMask");
  }
  if (nswindow == nil) {
    return CGPointZero;
  }

  CGRect nswindow_frame = ((CGRect (*)(id, SEL))objc_msgSend)(nswindow, sel_frame);
  CGSize nswindow_size = nswindow_frame.size;
  CGSize uiwindow_size = unity_view.window.bounds.size;
  if (nswindow_size.width <= 0 || nswindow_size.height <= 0 ||
      uiwindow_size.width <= 0 || uiwindow_size.height <= 0) {
    return CGPointZero;
  }

  CGPoint mouse_location = ((CGPoint (*)(id, SEL))objc_msgSend)(nswindow, sel_mouse_location);
  CGSize content_size;

  NSUInteger style_mask = ((NSUInteger (*)(id, SEL))objc_msgSend)(nswindow, sel_style_mask);
  if ((style_mask & kNSWindowStyleMaskFullScreen) == 0) {
    content_size.width = nswindow_size.width;
    content_size.height = content_size.width * uiwindow_size.height / uiwindow_size.width;
  } else {
    if (nswindow_size.width / nswindow_size.height < uiwindow_size.width / uiwindow_size.height) {
      // vertically centered
      content_size.width = nswindow_size.width;
      content_size.height = content_size.width * uiwindow_size.height / uiwindow_size.width;
      mouse_location.y -= (nswindow_size.height - content_size.height) / 2;
    } else {
      // horizontally centered
      content_size.height = nswindow_size.height;
      content_size.width = content_size.height * uiwindow_size.width / uiwindow_size.height;
      mouse_location.x -= (nswindow_size.width - content_size.width) / 2;
    }
  }

  CGPoint point;
  point.x = uiwindow_size.width * mouse_location.x / content_size.width;
  point.y = uiwindow_size.height * mouse_location.y / content_size.height;
  return point;
}

}  // namespace

struct MousePositionProvider::State {
  Il2CppRuntime* il2cpp = nullptr;
  PositionListener listener;
  UIPointerInteraction* pointer_interaction = nil;
  PointerInteractionDelegate* pointer_delegate = nil;
  float scale_factor = 1.0f;
  int last_window_width = 0;
};

MousePositionProvider::MousePositionProvider(Il2CppRuntime* il2cpp,
    PositionListener listener)
    : state_(std::make_unique<State>()) {
  state_->il2cpp = il2cpp;
  state_->listener = std::move(listener);
  Initialize();
}

MousePositionProvider::~MousePositionProvider() {
  if (state_->pointer_interaction != nil) {
    [PlatformUtils::GetUnityView() removeInteraction:state_->pointer_interaction];
  }
  state_->pointer_interaction = nil;
  state_->pointer_delegate = nil;
}

void MousePositionProvider::Initialize() {
  auto condition = []() {
    return PlatformUtils::GetUnityView() != nullptr;
  };
  auto callback = [this]() {
    if (PlatformUtils::IsMac()) {
      Update();
    } else {
      AttachPointerInteraction();
      Update();
    }
  };
  TaskUtils::WaitUntil(1.0f, condition, callback);
}

void MousePositionProvider::Update() {
  if (Cursor::GetLockState() != CursorLockMode::None) {
    return;
  }

  if (PlatformUtils::IsMac()) {
    CheckWindowResized();
    CGPoint point = GetAppKitMousePosition();
    NotifyPositionChanged(point.x, point.y);
  } else {
    [state_->pointer_interaction invalidate];
  }
}

void MousePositionProvider::OnResolutionChanged() {
  UpdateScaleFactor();
}

void MousePositionProvider::NotifyPositionChanged(float x, float y) {
  if (state_->listener) {
    state_->listener(x * state_->scale_factor, y * state_->scale_factor);
  }
}

void MousePositionProvider::AttachPointerInteraction() {
  if (state_->pointer_interaction != nil) {
    return;
  }

  UIView* view = PlatformUtils::GetUnityView();
  if (view == nil) {
    LogError("Cannot attach the pointer interaction: UnityView is nil");
    return;
  }

  state_->pointer_delegate = [[PointerInteractionDelegate alloc] initWithCallback:^(float x, float y) {
    this->CheckWindowResized();
    this->NotifyPositionChanged(x, y);
  }];
  state_->pointer_interaction = [[UIPointerInteraction alloc] initWithDelegate:state_->pointer_delegate];
  [view addInteraction:state_->pointer_interaction];
}

void MousePositionProvider::CheckWindowResized() {
  UIView* unity_view = PlatformUtils::GetUnityView();
  if (unity_view == nil) {
    return;
  }

  int window_width = (int)unity_view.window.bounds.size.width;
  if (state_->last_window_width != 0 && state_->last_window_width == window_width) {
    return;
  }

  UpdateScaleFactor();
}

void MousePositionProvider::UpdateScaleFactor() {
  UIView* unity_view = PlatformUtils::GetUnityView();
  if (unity_view == nil) {
    return;
  }

  int window_width = (int)unity_view.window.bounds.size.width;
  if (window_width == 0) {
    return;
  }

  int render_width = state_->il2cpp->UnityEngine_Screen_GetWidth();
  if (render_width == 0) {
    return;
  }

  state_->scale_factor = (float)render_width / window_width;
  state_->last_window_width = window_width;
}

}  // namespace unideskinput
