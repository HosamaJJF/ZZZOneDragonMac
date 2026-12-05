#pragma once

#include "input/keycode.h"

namespace unideskinput {

class InputHandler {
 public:
  virtual ~InputHandler() = default;
  virtual void SetKey(KeyCode keycode, bool pressed) = 0;
  virtual void SetMouseButton(int button, bool pressed) = 0;
  virtual void SetMousePosition(float x, float y) = 0;
  virtual void SetMouseMoveDelta(float x, float y) = 0;
  virtual void SetMouseScrollDelta(float x, float y) = 0;

  // Flush updated mouse position into event-driven input backends (e.g. InputSystem).
  virtual void FlushMousePosition() {
  }

  // Called once per frame from the display link update.
  virtual void Tick() {
  }
};

}  // namespace unideskinput
