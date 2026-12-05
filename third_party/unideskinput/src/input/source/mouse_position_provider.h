#pragma once

#include <functional>
#include <memory>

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

 private:
  struct State;
  void Initialize();
  void NotifyPositionChanged(float x, float y);
  void AttachPointerInteraction();
  void CheckWindowResized();
  void UpdateScaleFactor();

  std::unique_ptr<State> state_;
};

}  // namespace unideskinput
