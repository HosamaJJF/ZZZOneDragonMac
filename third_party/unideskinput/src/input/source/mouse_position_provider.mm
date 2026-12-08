#include "input/source/mouse_position_provider.h"

#include <algorithm>
#include <cmath>

#import <UIKit/UIKit.h>
#import <objc/message.h>

#include "input/cursor.h"
#include "utils/log.h"
#include "utils/platform_utils.h"
#include "utils/task_utils.h"

typedef void (^PointerLocationCallback)(float x, float y);
typedef void (^HoverGestureCallback)(UIView* view, CGPoint location);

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

@interface HoverGestureTarget : NSObject {
  HoverGestureCallback _callback;
}
- (instancetype)initWithCallback:(HoverGestureCallback)callback;
- (void)handleHover:(UIHoverGestureRecognizer*)gesture;
@end

@implementation HoverGestureTarget

- (instancetype)initWithCallback:(HoverGestureCallback)callback {
  self = [super init];
  if (self) {
    _callback = callback;
  }
  return self;
}

- (void)handleHover:(UIHoverGestureRecognizer*)gesture {
  if (_callback == nil || gesture.view == nil) {
    return;
  }
  if (gesture.state == UIGestureRecognizerStateBegan ||
      gesture.state == UIGestureRecognizerStateChanged) {
    _callback(gesture.view, [gesture locationInView:gesture.view]);
  }
}

@end

namespace unideskinput {

namespace {

bool GetAppKitMouseUnityPosition(Il2CppRuntime* il2cpp, float* out_x, float* out_y) {
  static constexpr int kNSWindowStyleMaskFullScreen = 0x4000;

  if (il2cpp == nullptr || out_x == nullptr || out_y == nullptr) {
    return false;
  }

  UIView* unity_view = PlatformUtils::GetUnityView();
  if (unity_view == nil || unity_view.window == nil) {
    return false;
  }

  id nswindow = PlatformUtils::FindGameNSWindow();
  if (nswindow == nil) {
    return false;
  }

  const int render_width = il2cpp->UnityEngine_Screen_GetWidth();
  const int render_height = il2cpp->UnityEngine_Screen_GetHeight();
  if (render_width <= 0 || render_height <= 0) {
    return false;
  }

  CGRect nswindow_frame = ((CGRect (*)(id, SEL))objc_msgSend)(nswindow, @selector(frame));
  CGSize nswindow_size = nswindow_frame.size;
  CGSize uiwindow_size = unity_view.bounds.size;
  if (uiwindow_size.width <= 0 || uiwindow_size.height <= 0) {
    uiwindow_size = unity_view.window.bounds.size;
  }
  if (nswindow_size.width <= 0 || nswindow_size.height <= 0 ||
      uiwindow_size.width <= 0 || uiwindow_size.height <= 0) {
    return false;
  }

  CGPoint mouse_location = ((CGPoint (*)(id, SEL))objc_msgSend)(
      nswindow, sel_getUid("mouseLocationOutsideOfEventStream"));

  CGSize content_size = nswindow_size;
  CGPoint content_origin = CGPointZero;

  NSUInteger style_mask =
      ((NSUInteger (*)(id, SEL))objc_msgSend)(nswindow, sel_getUid("styleMask"));
  if ((style_mask & kNSWindowStyleMaskFullScreen) == 0) {
    SEL sel_content_layout = sel_registerName("contentLayoutRect");
    if ([nswindow respondsToSelector:sel_content_layout]) {
      CGRect content_rect = ((CGRect (*)(id, SEL))objc_msgSend)(nswindow, sel_content_layout);
      if (content_rect.size.width > 0 && content_rect.size.height > 0) {
        content_origin = content_rect.origin;
        content_size = content_rect.size;
      }
    } else {
      content_size.width = nswindow_size.width;
      content_size.height = content_size.width * uiwindow_size.height / uiwindow_size.width;
    }
  } else {
    if (nswindow_size.width / nswindow_size.height < uiwindow_size.width / uiwindow_size.height) {
      content_size.width = nswindow_size.width;
      content_size.height = content_size.width * uiwindow_size.height / uiwindow_size.width;
      content_origin.y = (nswindow_size.height - content_size.height) / 2.0;
    } else {
      content_size.height = nswindow_size.height;
      content_size.width = content_size.height * uiwindow_size.width / uiwindow_size.height;
      content_origin.x = (nswindow_size.width - content_size.width) / 2.0;
    }
  }

  if (content_size.width <= 0 || content_size.height <= 0) {
    return false;
  }

  // 若非全屏窗口被拉成非游戏宽高比，按居中黑边收敛到实际渲染区。
  const double content_aspect = content_size.width / content_size.height;
  const double view_aspect = uiwindow_size.width / uiwindow_size.height;
  if (std::fabs(content_aspect - view_aspect) > 0.01) {
    if (content_aspect < view_aspect) {
      const CGFloat fitted_h = content_size.width * uiwindow_size.height / uiwindow_size.width;
      content_origin.y += (content_size.height - fitted_h) / 2.0;
      content_size.height = fitted_h;
    } else {
      const CGFloat fitted_w = content_size.height * uiwindow_size.width / uiwindow_size.height;
      content_origin.x += (content_size.width - fitted_w) / 2.0;
      content_size.width = fitted_w;
    }
  }

  const double nx = (mouse_location.x - content_origin.x) / content_size.width;
  const double ny = (mouse_location.y - content_origin.y) / content_size.height;
  if (!std::isfinite(nx) || !std::isfinite(ny)) {
    return false;
  }

  *out_x = std::clamp(static_cast<float>(nx * render_width), 0.0f, static_cast<float>(render_width - 1));
  *out_y = std::clamp(static_cast<float>(ny * render_height), 0.0f, static_cast<float>(render_height - 1));
  return true;
}

}  // namespace

bool MousePositionProvider::ConvertViewPointToUnity(
    UIView* view, CGPoint point, Il2CppRuntime* il2cpp, float* out_x, float* out_y) {
  if (view == nil || il2cpp == nullptr || out_x == nullptr || out_y == nullptr) {
    return false;
  }
  const CGSize size = view.bounds.size;
  if (size.width <= 0.0 || size.height <= 0.0) {
    return false;
  }
  const int render_width = il2cpp->UnityEngine_Screen_GetWidth();
  const int render_height = il2cpp->UnityEngine_Screen_GetHeight();
  if (render_width <= 0 || render_height <= 0) {
    return false;
  }
  const double nx = point.x / size.width;
  const double ny = (size.height - point.y) / size.height;
  if (!std::isfinite(nx) || !std::isfinite(ny)) {
    return false;
  }
  *out_x = std::clamp(static_cast<float>(nx * render_width), 0.0f, static_cast<float>(render_width - 1));
  *out_y = std::clamp(static_cast<float>(ny * render_height), 0.0f, static_cast<float>(render_height - 1));
  return true;
}

struct MousePositionProvider::State {
  Il2CppRuntime* il2cpp = nullptr;
  PositionListener listener;
  UIPointerInteraction* pointer_interaction = nil;
  PointerInteractionDelegate* pointer_delegate = nil;
  UIHoverGestureRecognizer* hover_recognizer = nil;
  HoverGestureTarget* hover_target = nil;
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
  UIView* view = PlatformUtils::GetUnityView();
  if (state_->pointer_interaction != nil && view != nil) {
    [view removeInteraction:state_->pointer_interaction];
  }
  if (state_->hover_recognizer != nil && view != nil) {
    [view removeGestureRecognizer:state_->hover_recognizer];
  }
  state_->pointer_interaction = nil;
  state_->pointer_delegate = nil;
  state_->hover_recognizer = nil;
  state_->hover_target = nil;
}

void MousePositionProvider::Initialize() {
  auto condition = []() {
    return PlatformUtils::GetUnityView() != nullptr;
  };
  auto callback = [this]() {
    AttachHoverRecognizer();
    if (PlatformUtils::IsMac()) {
      Update();
    } else {
      AttachPointerInteraction();
      Update();
    }
  };
  TaskUtils::WaitUntil(0.2f, condition, callback);
}

void MousePositionProvider::Update() {
  if (Cursor::GetLockState() == CursorLockMode::Locked) {
    return;
  }

  if (state_->hover_recognizer == nil) {
    AttachHoverRecognizer();
  }

  if (PlatformUtils::IsMac()) {
    CheckWindowResized();
    float ux = 0.0f;
    float uy = 0.0f;
    if (GetAppKitMouseUnityPosition(state_->il2cpp, &ux, &uy)) {
      NotifyUnityPixels(ux, uy);
    }
  } else {
    [state_->pointer_interaction invalidate];
  }
}

void MousePositionProvider::OnResolutionChanged() {
  UpdateScaleFactor();
}

void MousePositionProvider::NotifyUnityPixels(float x, float y) {
  if (state_->listener) {
    state_->listener(x, y);
  }
}

void MousePositionProvider::NotifyPositionChanged(float x, float y) {
  if (state_->listener) {
    state_->listener(x * state_->scale_factor, y * state_->scale_factor);
  }
}

void MousePositionProvider::AttachHoverRecognizer() {
  if (state_->hover_recognizer != nil) {
    return;
  }

  UIView* view = PlatformUtils::GetUnityView();
  if (view == nil) {
    return;
  }

  state_->hover_target = [[HoverGestureTarget alloc] initWithCallback:^(UIView* target_view, CGPoint location) {
    if (Cursor::GetLockState() == CursorLockMode::Locked) {
      return;
    }
    float ux = 0.0f;
    float uy = 0.0f;
    if (ConvertViewPointToUnity(target_view, location, this->state_->il2cpp, &ux, &uy)) {
      this->NotifyUnityPixels(ux, uy);
    }
  }];
  state_->hover_recognizer =
      [[UIHoverGestureRecognizer alloc] initWithTarget:state_->hover_target
                                                action:@selector(handleHover:)];
  state_->hover_recognizer.cancelsTouchesInView = NO;
  state_->hover_recognizer.delaysTouchesBegan = NO;
  state_->hover_recognizer.delaysTouchesEnded = NO;
  [view addGestureRecognizer:state_->hover_recognizer];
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
