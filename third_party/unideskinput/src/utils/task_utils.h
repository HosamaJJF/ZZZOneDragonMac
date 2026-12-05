#pragma once

#include <functional>

namespace unideskinput {

class TaskUtils {
 public:
  static void RunTask(const std::string& name, float delay, std::function<void()> func);
  static void RunRepeatedTask(const std::string& name, float time_interval, std::function<void()> func);
  static void CancelTask(const std::string& name);
  static void RunInBackground(std::function<void()> func);
  static void RunOnMainThread(std::function<void()> func);
  static void Sleep(float seconds);
  static void RunDelayed(float delay, std::function<void()> func);
  static void WaitUntil(float time_interval, std::function<bool()> condition, std::function<void()> callback);
};

}  // namespace unideskinput
