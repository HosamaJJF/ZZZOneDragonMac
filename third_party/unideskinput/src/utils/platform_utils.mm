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

static UIView* unity_view_ = nil;

static UIView* FindUnityView() {
  NSSet<UIScene*>* scenes = UIApplication.sharedApplication.connectedScenes;
  for (UIScene* scene in scenes) {
    if ([scene isKindOfClass:[UIWindowScene class]]) {
      UIWindow* window = ((UIWindowScene*)scene).windows.firstObject;
      UIView* view = window.rootViewController.view;
      if ([NSStringFromClass([view class]) isEqualToString:@"UnityView"]) {
        return view;
      }
    }
  }
  return nil;
}

UIView* PlatformUtils::GetUnityView() {
  if (unity_view_ == nil) {
    unity_view_ = FindUnityView();
  }
  return unity_view_;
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

static id FindMainWindow() {
  id application = [objc_getClass("NSApplication") valueForKey:@"sharedApplication"];
  NSArray* windows = (NSArray*)[application valueForKey:@"windows"];
  return windows.firstObject;
}

bool PlatformUtils::IsWindowFocused() {
  if (!IsMac()) {
    return true;
  }
  id application = [objc_getClass("NSApplication") valueForKey:@"sharedApplication"];
  if (application == nil) {
    return true;
  }
  SEL sel_is_active = sel_registerName("isActive");
  if (![application respondsToSelector:sel_is_active]) {
    return true;
  }
  return ((BOOL (*)(id, SEL))objc_msgSend)(application, sel_is_active) != NO;
}

void PlatformUtils::AddWindowFocusMonitor(std::function<void(bool)> callback) {
  if (!IsMac() || !callback) {
    return;
  }

  __block id tracked_window = nil;
  NSNotificationCenter* center = [NSNotificationCenter defaultCenter];
  [center addObserverForName:@"NSWindowDidBecomeKeyNotification"
                      object:nil
                       queue:NSOperationQueue.mainQueue
                  usingBlock:^(NSNotification* note) {
                    if (tracked_window == nil) {
                      tracked_window = FindMainWindow();
                    }
                    if (note.object == tracked_window) {
                      callback(true);
                    }
                  }];
  [center addObserverForName:@"NSWindowDidResignKeyNotification"
                      object:nil
                       queue:NSOperationQueue.mainQueue
                  usingBlock:^(NSNotification* note) {
                    if (tracked_window == nil) {
                      tracked_window = FindMainWindow();
                    }
                    if (note.object == tracked_window) {
                      callback(false);
                    }
                  }];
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
