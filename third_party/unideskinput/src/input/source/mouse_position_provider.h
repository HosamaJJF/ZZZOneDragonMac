#pragma once

#include <functional>
#include <memory>

#if defined(__OBJC__)
#import <CoreGraphics/CoreGraphics.h>
@class UIView;
#endif

#include "il2cpp/il2cpp_runtime.h"

namespace unideskinput {

using Il2CppRuntime = il2cpp::core::Il2CppRuntime;

class MousePositionProvider {
 public:
  using PositionListener = std::function<void(float x, float y)>;

  MousePositionProvider(Il2CppRuntime* il2cpp, PositionListener listener);
  ~MousePositionProvider();

  void Update();
  void OnResolutionChanged();

#if defined(__OBJC__)
  static bool ConvertViewPointToUnity(
      UIView* view, CGPoint point, Il2CppRuntime* il2cpp, float* out_x, float* out_y);
#endif

 private:
  struct State;
  void Initialize();
  void NotifyUnityPixels(float x, float y);
  void NotifyPositionChanged(float x, float y);
  void AttachHoverRecognizer();
  void AttachPointerInteraction();
  void CheckWindowResized();
  void UpdateScaleFactor();

  std::unique_ptr<State> state_;
};

}  // namespace unideskinput
