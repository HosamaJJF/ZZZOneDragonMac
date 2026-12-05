#pragma once

#include <string>

namespace unideskinput {

// Where mouse wheel deltas come from.
enum class MouseScrollSource {
  GCMouse = 0,
  AppKit = 1,
  PanGesture = 2,
};

// Where mouse buttons and movement come from.
enum class MouseSource {
  GCMouse = 0,
  AppKit = 1,
};

// Where keyboard key state comes from.
enum class KeyboardSource {
  GCKeyboard = 0,
  AppKit = 1,
};

struct InputConfiguration {
  bool enable_input_system_input = false;
  bool enable_legacy_input = false;
  bool enable_legacy_keyboard = true;
  std::string mouse_x_axis_name = "Mouse X";
  std::string mouse_y_axis_name = "Mouse Y";
  bool resolution_may_change = false;
  float base_scroll_sensitivity = 1.0f;
};

}  // namespace unideskinput
