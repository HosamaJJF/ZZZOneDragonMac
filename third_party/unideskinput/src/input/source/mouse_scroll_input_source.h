#pragma once

#include <memory>

#include "input/input_configuration.h"
#include "input/source/input_source.h"

namespace unideskinput {

// Delivers mouse wheel deltas. Three interchangeable mechanisms exist: the
// GameController mouse and an AppKit local monitor report them directly, while
// a pan gesture on the Unity view captures the smoother trackpad scroll.
// Switching tears the active mechanism down before the other one is installed,
// so it can happen at any time and in either order.
class MouseScrollInputSource : public InputSource {
 public:
  explicit MouseScrollInputSource(MouseScrollSource source);
  ~MouseScrollInputSource() override;
  void SetSource(MouseScrollSource source);
  MouseScrollSource GetSource() const;

 private:
  struct State;
  void Teardown();
  void SetupGameController();
  void SetupAppKit();
  void SetupPanGesture();
  void AttachPanGesture();

  std::unique_ptr<State> state_;
};

}  // namespace unideskinput
