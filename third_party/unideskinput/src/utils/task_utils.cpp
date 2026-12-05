#include "utils/task_utils.h"

#include <dispatch/dispatch.h>

#include <chrono>
#include <thread>

#include "utils/log.h"

namespace unideskinput {

static std::unordered_map<std::string, dispatch_block_t> scheduled_tasks;

void TaskUtils::RunTask(const std::string& name, float delay, std::function<void()> func) {
  dispatch_block_t block = dispatch_block_create(DISPATCH_BLOCK_INHERIT_QOS_CLASS, ^{
    if (func) func();
  });

  scheduled_tasks[name] = block;

  dispatch_after(
      dispatch_time(DISPATCH_TIME_NOW, (int64_t)(delay * NSEC_PER_SEC)),
      dispatch_get_main_queue(),
      block);
}

void TaskUtils::RunRepeatedTask(const std::string& name, float time_interval, std::function<void()> func) {
  __block dispatch_block_t block = dispatch_block_create(DISPATCH_BLOCK_INHERIT_QOS_CLASS, ^{
    if (func) func();

    dispatch_after(
        dispatch_time(DISPATCH_TIME_NOW, (int64_t)(time_interval * NSEC_PER_SEC)),
        dispatch_get_main_queue(),
        block);
  });

  scheduled_tasks[name] = block;

  dispatch_after(
      dispatch_time(DISPATCH_TIME_NOW, (int64_t)(time_interval * NSEC_PER_SEC)),
      dispatch_get_main_queue(),
      block);
}

void TaskUtils::CancelTask(const std::string& name) {
  auto it = scheduled_tasks.find(name);
  if (it == scheduled_tasks.end()) {
    return;
  }

  dispatch_cancel(it->second);

  scheduled_tasks.erase(it);
}

void TaskUtils::RunInBackground(std::function<void()> func) {
  std::function<void()> task = std::move(func);
  dispatch_async(dispatch_get_global_queue(QOS_CLASS_DEFAULT, 0), ^{
    if (task) task();
  });
}

void TaskUtils::RunOnMainThread(std::function<void()> func) {
  std::function<void()> task = std::move(func);
  dispatch_async(dispatch_get_main_queue(), ^{
    if (task) task();
  });
}

void TaskUtils::Sleep(float seconds) {
  std::this_thread::sleep_for(std::chrono::duration<float>(seconds));
}

void TaskUtils::RunDelayed(float delay, std::function<void()> func) {
  dispatch_after(
      dispatch_time(DISPATCH_TIME_NOW, (int64_t)(delay * NSEC_PER_SEC)),
      dispatch_get_main_queue(),
      ^{
        if (func) func();
      });
}

void TaskUtils::WaitUntil(float time_interval, std::function<bool()> condition, std::function<void()> callback) {
  if (condition == nullptr) {
    LogError("TaskUtil.WaitUntil: condition must not be null");
    return;
  }

  __block dispatch_block_t block = dispatch_block_create(DISPATCH_BLOCK_INHERIT_QOS_CLASS, ^{
    if (condition()) {
      if (callback) callback();
      return;
    }

    dispatch_after(
        dispatch_time(DISPATCH_TIME_NOW, time_interval * NSEC_PER_SEC),
        dispatch_get_main_queue(),
        block);
  });

  block();
}

}  // namespace unideskinput
