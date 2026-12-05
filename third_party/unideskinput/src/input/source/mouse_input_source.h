#pragma once

#include <memory>

#include "il2cpp/il2cpp_runtime.h"
#include "input/input_configuration.h"
#include "input/source/input_source.h"

namespace unideskinput {

using Il2CppRuntime = il2cpp::core::Il2CppRuntime;

class MousePositionProvider;

// Delivers mouse button state and movement. Two interchangeable mechanisms
// exist: the GameController mouse and an AppKit local monitor over NSEvents.
// Both feed the movement through the same rate limiter.
class MouseInputSource : public InputSource {
 public:
  MouseInputSource(MouseSource source, Il2CppRuntime* il2cpp);
  ~MouseInputSource() override;
  void OnResolutionChanged() override;
  void SetSource(MouseSource source);
  MouseSource GetSource() const;

 private:
  struct State;
  void Teardown();
  void SetupGameController();
  void SetupAppKit();
  void AccumulateMouseMove(float delta_x, float delta_y);

  std::unique_ptr<MousePositionProvider> mouse_position_provider_;
  std::unique_ptr<State> state_;
};

}  // namespace unideskinput
