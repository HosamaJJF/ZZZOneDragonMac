#pragma once

#include <string>

#include "il2cpp/il2cpp_runtime.h"
#include "input/handler/input_handler.h"

namespace unideskinput {

using Il2CppRuntime = il2cpp::core::Il2CppRuntime;
namespace UnityEngine = il2cpp::core::UnityEngine;

class LegacyInputHandler : public InputHandler {
 public:
  LegacyInputHandler(Il2CppRuntime* il2cpp, bool enable_keyboard,
      std::string mouse_x_axis_name, std::string mouse_y_axis_name);
  ~LegacyInputHandler() = default;
  void SetKey(KeyCode keycode, bool pressed);
  void SetMouseButton(int button, bool pressed);
  void SetMousePosition(float x, float y);
  void SetMouseMoveDelta(float x, float y);
  void SetMouseScrollDelta(float x, float y);
  void Tick();

 private:
  static float GetAxis(void* axis_name);
  static float GetAxisRaw(void* axis_name);
  static bool GetMousePresent();
  static void GetMousePosition(UnityEngine::Vector3* value);
  static void GetMouseScrollDelta(UnityEngine::Vector2* value);

  static LegacyInputHandler* instance_;
  Il2CppRuntime* il2cpp_;
  static void* get_axis_original_;
  static void* get_axis_raw_original_;
  bool enable_keyboard_;
  std::string mouse_x_axis_name_;
  std::string mouse_y_axis_name_;
  std::string scroll_wheel_axis_name_;
  float mouse_position_[2]{};
  float mouse_move_delta_[2]{};
  float mouse_scroll_delta_[2]{};
  int current_frame_ = 0;
  int last_moved_frame_ = -1;
  int last_scrolled_frame_ = -1;
  void* unity_set_key_state_ = nullptr;
};

}  // namespace unideskinput
