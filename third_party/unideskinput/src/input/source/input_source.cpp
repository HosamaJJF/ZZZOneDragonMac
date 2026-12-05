#include "input/source/input_source.h"

namespace unideskinput {

void InputSource::OnResolutionChanged() {
  // no-op
}

void InputSource::SetListener(InputSourceListener* listener) {
  listener_ = listener;
}

void InputSource::NotifyKeyChanged(KeyCode keycode, bool pressed) {
  if (listener_) listener_->OnKeyChanged(keycode, pressed);
}

void InputSource::NotifyMouseButtonChanged(int button, bool pressed) {
  if (listener_) listener_->OnMouseButtonChanged(button, pressed);
}

void InputSource::NotifyMousePositionChanged(float x, float y) {
  if (listener_) listener_->OnMousePositionChanged(x, y);
}

void InputSource::NotifyMouseMoved(float delta_x, float delta_y) {
  if (listener_) listener_->OnMouseMoved(delta_x, delta_y);
}

void InputSource::NotifyMouseScroll(float delta_x, float delta_y) {
  if (listener_) listener_->OnMouseScroll(delta_x, delta_y);
}

}  // namespace unideskinput
