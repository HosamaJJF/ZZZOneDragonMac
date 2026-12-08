#include "utils/platform_utils.h"

#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include <climits>

#import <CoreFoundation/CoreFoundation.h>
#import <Foundation/Foundation.h>
#import <QuartzCore/CADisplayLink.h>
#import <UIKit/UIKit.h>
#import <objc/message.h>
#import <objc/runtime.h>

#include "utils/log.h"

@interface DisplayLinkTarget : NSObject
- (instancetype)initWithCallback:(std::function<void()>)func;
- (void)tick:(CADisplayLink*)display_link;
@end

@implementation DisplayLinkTarget {
  std::function<void()> tick_func_;
}

- (instancetype)initWithCallback:(std::function<void()>)func {
  self = [super init];
  if (self) {
    tick_func_ = std::move(func);
  }
  return self;
}

- (void)tick:(CADisplayLink*)display_link {
  if (tick_func_) {
    tick_func_();
  }
}
@end

namespace unideskinput {

bool PlatformUtils::IsMac() {
  // The process kind never changes; cache the probe result.
  static const bool is_mac =
      NSProcessInfo.processInfo.isiOSAppOnMac ||
      NSProcessInfo.processInfo.isMacCatalystApp;
  return is_mac;
}

static __weak UIView* unity_view_ = nil;

static UIView* FindUnityViewInHierarchy(UIView* root) {
  if (root == nil) {
    return nil;
  }
  Class unity_cls = objc_getClass("UnityView");
  if ((unity_cls != Nil && [root isKindOfClass:unity_cls]) ||
      [NSStringFromClass([root class]) isEqualToString:@"UnityView"]) {
    return root;
  }
  for (UIView* child in root.subviews) {
    UIView* found = FindUnityViewInHierarchy(child);
    if (found != nil) {
      return found;
    }
  }
  return nil;
}

static UIView* FindUnityView() {
  NSSet<UIScene*>* scenes = UIApplication.sharedApplication.connectedScenes;
  for (UIScene* scene in scenes) {
    if (![scene isKindOfClass:[UIWindowScene class]]) {
      continue;
    }
    UIWindowScene* window_scene = (UIWindowScene*)scene;
    for (UIWindow* window in window_scene.windows) {
      UIView* found = FindUnityViewInHierarchy(window.rootViewController.view);
      if (found != nil) {
        return found;
      }
      found = FindUnityViewInHierarchy(window);
      if (found != nil) {
        return found;
      }
    }
  }
  return nil;
}

UIView* PlatformUtils::GetUnityView() {
  UIView* cached = unity_view_;
  if (cached != nil && cached.window != nil) {
    return cached;
  }
  UIView* found = FindUnityView();
  if (found != nil) {
    unity_view_ = found;
    return found;
  }
  return cached;
}

void PlatformUtils::SetUnityView(UIView* view) {
  if (view != nil) {
    unity_view_ = view;
  }
}

bool PlatformUtils::IsUnityViewInUIWindow() {
  UIView* unity_view = GetUnityView();
  if (unity_view == nil) {
    return false;
  }
  return unity_view.window != nil;
}

std::vector<int> PlatformUtils::SearchBytesInFile(const char* path,
    const std::vector<std::vector<uint8_t>>& patterns) {
  std::vector<int> results;
  for (int i = 0; i < patterns.size(); i++) {
    results.push_back(-1);
  }

  if (path == nullptr || patterns.empty()) return results;

  int fd = open(path, O_RDONLY);
  if (fd < 0) return results;

  struct stat st{};
  if (fstat(fd, &st) != 0 || st.st_size <= 0) {
    close(fd);
    return results;
  }

  const size_t size = (size_t)st.st_size;
  void* map = mmap(nullptr, size, PROT_READ, MAP_PRIVATE, fd, 0);
  close(fd);
  if (map == MAP_FAILED) return results;

  CFDataRef haystack = CFDataCreateWithBytesNoCopy(kCFAllocatorDefault,
      (const UInt8*)map,
      (CFIndex)size,
      kCFAllocatorNull);
  if (haystack != nullptr) {
    for (int i = 0; i < patterns.size(); i++) {
      int result = -1;
      CFDataRef needle = CFDataCreateWithBytesNoCopy(kCFAllocatorDefault,
          patterns[i].data(),
          (CFIndex)patterns[i].size(),
          kCFAllocatorNull);
      if (needle != nullptr) {
        CFRange found = CFDataFind(haystack, needle,
            CFRangeMake(0, CFDataGetLength(haystack)),
            (CFDataSearchFlags)0);
        if (found.location != kCFNotFound && found.location <= INT_MAX)
          result = (int)found.location;
        CFRelease(needle);
      }
      results[i] = result;
    }

    CFRelease(haystack);
  }

  munmap(map, size);
  return results;
}

static bool IsPreferencesNSWindow(id window) {
  if (window == nil) {
    return false;
  }
  SEL sel_autosave = sel_registerName("frameAutosaveName");
  if ([window respondsToSelector:sel_autosave]) {
    id name = ((id (*)(id, SEL))objc_msgSend)(window, sel_autosave);
    if ([name isKindOfClass:[NSString class]] &&
        [(NSString*)name isEqualToString:@"Preferences"]) {
      return true;
    }
  }
  SEL sel_delegate = sel_registerName("delegate");
  if ([window respondsToSelector:sel_delegate]) {
    id delegate = ((id (*)(id, SEL))objc_msgSend)(window, sel_delegate);
    if (delegate != nil &&
        [NSStringFromClass([delegate class]) isEqualToString:@"UINSPreferences"]) {
      return true;
    }
  }
  return false;
}

static id SharedNSApplication() {
  Class cls = objc_getClass("NSApplication");
  if (cls == Nil) {
    return nil;
  }
  SEL sel_shared = sel_registerName("sharedApplication");
  if (![cls respondsToSelector:sel_shared]) {
    return nil;
  }
  return ((id (*)(id, SEL))objc_msgSend)(cls, sel_shared);
}

id PlatformUtils::FindGameNSWindow() {
  if (!IsMac()) {
    return nil;
  }
  id application = SharedNSApplication();
  if (application == nil) {
    return nil;
  }

  SEL sel_content_view = sel_registerName("contentView");
  auto is_valid_game_window = [&](id win) -> bool {
    if (win == nil || IsPreferencesNSWindow(win)) {
      return false;
    }
    if (![win respondsToSelector:sel_content_view]) {
      return false;
    }
    return ((id (*)(id, SEL))objc_msgSend)(win, sel_content_view) != nil;
  };

  SEL sel_key = sel_registerName("keyWindow");
  if ([application respondsToSelector:sel_key]) {
    id key_win = ((id (*)(id, SEL))objc_msgSend)(application, sel_key);
    if (is_valid_game_window(key_win)) {
      return key_win;
    }
  }

  SEL sel_main = sel_registerName("mainWindow");
  if ([application respondsToSelector:sel_main]) {
    id main_win = ((id (*)(id, SEL))objc_msgSend)(application, sel_main);
    if (is_valid_game_window(main_win)) {
      return main_win;
    }
  }

  SEL sel_windows = sel_registerName("windows");
  if (![application respondsToSelector:sel_windows]) {
    return nil;
  }
  NSArray* windows = ((id (*)(id, SEL))objc_msgSend)(application, sel_windows);
  id best = nil;
  double best_score = -1.0;
  SEL sel_visible = sel_registerName("isVisible");
  SEL sel_frame = @selector(frame);
  for (id win in windows) {
    if (!is_valid_game_window(win) || ![win respondsToSelector:sel_frame]) {
      continue;
    }
    CGRect frame = ((CGRect (*)(id, SEL))objc_msgSend)(win, sel_frame);
    double area = (double)frame.size.width * (double)frame.size.height;
    if (area <= 1.0) {
      continue;
    }
    BOOL visible = [win respondsToSelector:sel_visible]
        ? ((BOOL (*)(id, SEL))objc_msgSend)(win, sel_visible)
        : YES;
    double score = visible ? area + 1e9 : area;
    if (score > best_score) {
      best_score = score;
      best = win;
    }
  }
  return best;
}

bool PlatformUtils::IsWindowFocused() {
  if (!IsMac()) {
    return true;
  }
  id application = SharedNSApplication();
  if (application == nil) {
    return true;
  }
  SEL sel_is_active = sel_registerName("isActive");
  if ([application respondsToSelector:sel_is_active]) {
    if (!((BOOL (*)(id, SEL))objc_msgSend)(application, sel_is_active)) {
      return false;
    }
  }
  SEL sel_key_window = sel_registerName("keyWindow");
  if ([application respondsToSelector:sel_key_window]) {
    id key_win = ((id (*)(id, SEL))objc_msgSend)(application, sel_key_window);
    if (key_win == nil) {
      return false;
    }
    if (IsPreferencesNSWindow(key_win)) {
      return false;
    }
    SEL sel_is_key = sel_registerName("isKeyWindow");
    if ([key_win respondsToSelector:sel_is_key] &&
        !((BOOL (*)(id, SEL))objc_msgSend)(key_win, sel_is_key)) {
      return false;
    }
  }
  return true;
}

void PlatformUtils::AddWindowFocusMonitor(std::function<void(bool)> callback) {
  if (!IsMac() || !callback) {
    return;
  }

  __block bool last_focused = IsWindowFocused();
  auto notify_if_changed = ^{
    bool now_focused = PlatformUtils::IsWindowFocused();
    if (now_focused != last_focused) {
      last_focused = now_focused;
      callback(now_focused);
    }
  };

  NSNotificationCenter* center = [NSNotificationCenter defaultCenter];
  NSArray<NSString*>* names = @[
    @"NSWindowDidBecomeKeyNotification",
    @"NSWindowDidResignKeyNotification",
    @"NSApplicationDidBecomeActiveNotification",
    @"NSApplicationDidResignActiveNotification",
    UIApplicationDidBecomeActiveNotification,
    UIApplicationWillResignActiveNotification,
  ];
  for (NSString* name in names) {
    [center addObserverForName:name
                        object:nil
                         queue:NSOperationQueue.mainQueue
                    usingBlock:^(__unused NSNotification* note) {
                      notify_if_changed();
                    }];
  }
}

void* PlatformUtils::GetObjectiveCMethodPointer(const char* klass,
    const char* selector) {
  Class cls = objc_getClass(klass);
  if (cls == nil) {
    return nullptr;
  }

  Method method = class_getInstanceMethod(cls, sel_getUid(selector));
  if (method == nil) {
    return nullptr;
  }

  IMP imp = method_getImplementation(method);

  return reinterpret_cast<void*>(imp);
}

std::string PlatformUtils::GetBundleIdentifier() {
  NSString* value = NSBundle.mainBundle.bundleIdentifier;
  return value != nil ? value.UTF8String : "";
}

std::string PlatformUtils::GetUnityLibraryPath() {
  NSURL* framework_url = [[NSBundle.mainBundle.privateFrameworksURL
      URLByAppendingPathComponent:@"UnityFramework.framework"]
      URLByAppendingPathComponent:@"UnityFramework"];
  if ([[NSFileManager defaultManager] fileExistsAtPath:framework_url.path]) {
    return framework_url.path != nil ? framework_url.path.UTF8String : "";
  }

  NSURL* bundle_url = NSBundle.mainBundle.bundleURL;
  NSString* executable_name =
      NSBundle.mainBundle.infoDictionary[@"CFBundleExecutable"];
  NSURL* executable_url = [bundle_url URLByAppendingPathComponent:executable_name];
  return executable_url.path != nil ? executable_url.path.UTF8String : "";
}

static CADisplayLink* display_link_ = nil;
static DisplayLinkTarget* display_link_target_ = nil;

void PlatformUtils::StartTick(std::function<void()> func) {
  if (display_link_ != nil) {
    return;
  }

  display_link_target_ =
      [[DisplayLinkTarget alloc] initWithCallback:std::move(func)];
  display_link_ = [CADisplayLink displayLinkWithTarget:display_link_target_
                                              selector:@selector(tick:)];
  [display_link_ addToRunLoop:NSRunLoop.mainRunLoop
                      forMode:NSRunLoopCommonModes];
}

}  // namespace unideskinput
