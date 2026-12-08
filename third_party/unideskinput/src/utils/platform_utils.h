#pragma once

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

// UIView is only complete inside Objective-C++ translation units; the C++
// callers that include this header see an opaque pointer type.
#if defined(__OBJC__)
@class UIView;
#else
struct UIView;
#endif

namespace unideskinput {

class PlatformUtils {
 public:
  static bool IsMac();
  static std::string GetBundleIdentifier();
  static std::string GetUnityLibraryPath();
  static void* GetObjectiveCMethodPointer(const char* klass, const char* selector);
  static UIView* GetUnityView();
  static void SetUnityView(UIView* view);
#if defined(__OBJC__)
  static id FindGameNSWindow();
#endif
  static bool IsUnityViewInUIWindow();
  static bool IsWindowFocused();
  static void AddWindowFocusMonitor(std::function<void(bool)> callback);
  static std::vector<int> SearchBytesInFile(const char* path, const std::vector<std::vector<uint8_t>>& patterns);
  static void StartTick(std::function<void()> func);
};

}  // namespace unideskinput
