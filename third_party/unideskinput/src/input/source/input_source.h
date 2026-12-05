#pragma once

#include "input/keycode.h"

namespace unideskinput {

class InputSourceListener {
 public:
  virtual ~InputSourceListener() = default;
  virtual void OnKeyChanged(KeyCode keycode, bool pressed) = 0;
  virtual void OnMouseButtonChanged(int button, bool pressed) = 0;
  virtual void OnMousePositionChanged(float x, float y) = 0;
  virtual void OnMouseMoved(float delta_x, float delta_y) = 0;
  virtual void OnMouseScroll(float delta_x, float delta_y) = 0;
};

class InputSource {
 public:
  virtual ~InputSource() = default;
  virtual void OnResolutionChanged();
  void SetListener(InputSourceListener* listener);
  void NotifyKeyChanged(KeyCode key_code, bool pressed);
  void NotifyMouseButtonChanged(int button, bool pressed);
  void NotifyMousePositionChanged(float x, float y);
  void NotifyMouseMoved(float delta_x, float delta_y);
  void NotifyMouseScroll(float delta_x, float delta_y);

 protected:
  InputSourceListener* listener_ = nullptr;
};

}  // namespace unideskinput
