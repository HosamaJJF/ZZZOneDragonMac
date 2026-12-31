#include "games/game.h"
#include "games/game_registry.h"
#include "il2cpp/il2cpp_runtime.h"
#include "input/cursor.h"
#include "input/handler/input_system_input_handler.h"
#include "input/input_manager.h"

#include <cassert>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#import <Foundation/Foundation.h>

namespace unideskinput {

// 测试构建不链接游戏特定 IL2CPP 静态库，提供最小 GameRegistry 桩。
Game* GameRegistry::GetCurrentGame() {
  return nullptr;
}

bool Game::IsHoyoGame() const {
  return false;
}

}  // namespace unideskinput

using namespace unideskinput;

namespace {

struct MouseStateEventBuffer {
  UnityEngine::InputEvent base;
  int32_t format;
  UnityEngine::MouseState state;
} __attribute__((packed));

struct KeyboardStateEventBuffer {
  UnityEngine::InputEvent base;
  int32_t format;
  UnityEngine::KeyboardState state;
} __attribute__((packed));

class DelayedInputSystemRuntime final : public Il2CppRuntime {
 public:
  bool mouse_manager_ready = false;
  bool keyboard_manager_ready = false;

  int mouse_add_calls = 0;
  int keyboard_add_calls = 0;

  int fake_mouse_device = 1;
  int fake_keyboard_device = 2;

  MouseStateEventBuffer mouse_event_buf{};
  KeyboardStateEventBuffer keyboard_event_buf{};

  std::vector<UnityEngine::MouseState> queued_mouse_states;
  std::vector<UnityEngine::KeyboardState> queued_keyboard_states;

  bool Connect() override { return true; }
  bool IsReady() override { return true; }
  bool CanResolveInternalCalls() const override { return true; }
  void* GetMethodPointer_UnityEngine_Input_GetMousePresent() override { return nullptr; }
  void* GetMethodPointer_UnityEngine_Input_GetMousePosition() override { return nullptr; }
  void* GetMethodPointer_UnityEngine_Input_GetMouseScrollDelta() override { return nullptr; }
  void* GetMethodPointer_UnityEngine_Input_GetAxis() override { return nullptr; }
  void* GetMethodPointer_UnityEngine_Input_GetAxisRaw() override { return nullptr; }
  void* GetMethodPointer_UnityEngine_Input_GetTouchCount() override { return nullptr; }
  void* GetMethodPointer_UnityEngine_Input_GetTouch() override { return nullptr; }
  void* GetMethodPointer_UnityEngine_Cursor_SetVisible() override { return nullptr; }
  void* GetMethodPointer_UnityEngine_Cursor_SetLockState() override { return nullptr; }
  void* GetMethodPointer_UnityEngine_Cursor_GetVisible() override { return nullptr; }
  void* GetMethodPointer_UnityEngine_Cursor_GetLockState() override { return nullptr; }

  void* UnityEngine_InputSystem_AddDevice(const char* layout) override {
    if (layout == nullptr) {
      return nullptr;
    }
    if (std::strcmp(layout, "Mouse") == 0) {
      ++mouse_add_calls;
      return mouse_manager_ready ? static_cast<void*>(&fake_mouse_device) : nullptr;
    }
    if (std::strcmp(layout, "Keyboard") == 0) {
      ++keyboard_add_calls;
      return keyboard_manager_ready ? static_cast<void*>(&fake_keyboard_device) : nullptr;
    }
    return nullptr;
  }

  void UnityEngine_StateEvent_From(void* device, UnityEngine::InputEventPtr* event_ptr) override {
    if (device == &fake_mouse_device) {
      std::memset(&mouse_event_buf, 0, sizeof(mouse_event_buf));
      mouse_event_buf.format = 0x4D4F5553;  // 'MOUS'
      event_ptr->m_EventPtr = &mouse_event_buf.base;
      return;
    }
    if (device == &fake_keyboard_device) {
      std::memset(&keyboard_event_buf, 0, sizeof(keyboard_event_buf));
      keyboard_event_buf.format = 0x4B455953;  // 'KEYS'
      event_ptr->m_EventPtr = &keyboard_event_buf.base;
      return;
    }
    event_ptr->m_EventPtr = nullptr;
  }

  void UnityEngine_InputSystem_QueueEvent(UnityEngine::InputEventPtr event_ptr) override {
    if (event_ptr.m_EventPtr == &mouse_event_buf.base) {
      queued_mouse_states.push_back(mouse_event_buf.state);
    } else if (event_ptr.m_EventPtr == &keyboard_event_buf.base) {
      queued_keyboard_states.push_back(keyboard_event_buf.state);
    }
  }

  int UnityEngine_Screen_GetWidth() override { return 1920; }
  int UnityEngine_Screen_GetHeight() override { return 1080; }
  void* Il2CppString_New(const char*) override { return nullptr; }
  int Il2CppString_GetLength(void*) override { return 0; }
  char16_t* Il2CppString_GetChars(void*) override { return nullptr; }
};

static bool Near(float a, float b, float eps = 0.01f) {
  return std::fabs(a - b) <= eps;
}

static void TestColdStartRaceRetryAndFlush() {
  DelayedInputSystemRuntime rt;
  rt.mouse_manager_ready = false;
  rt.keyboard_manager_ready = false;

  // 1. 冷启动抢跑：InputSystem.s_Manager 尚未创建时，AddDevice("Mouse") 失败且不重复探测 Keyboard。
  InputSystemInputHandler handler(&rt);
  assert(!handler.AreDevicesReady());
  assert(!handler.HasMouseDevice());
  assert(!handler.HasKeyboardDevice());
  assert(rt.mouse_add_calls == 1);
  assert(rt.keyboard_add_calls == 0);

  // 未就绪期间的绝对位置与按键应缓存，但增量 delta/scroll 应丢弃以免挂载瞬间跳变。
  handler.SetMousePosition(640.0f, 360.0f);
  handler.SetMouseButton(0, true);
  handler.SetMouseMoveDelta(120.0f, -80.0f);
  handler.SetMouseScrollDelta(0.0f, 5.0f);
  handler.SetKey(KeyCode::W, true);
  assert(rt.queued_mouse_states.empty());
  assert(rt.queued_keyboard_states.empty());

  // 2. 节流验证：不足 kRetryIntervalTicks 帧不应刷屏调用 AddDevice。
  for (int i = 0; i < InputSystemInputHandler::kRetryIntervalTicks - 1; ++i) {
    handler.Tick();
  }
  assert(rt.mouse_add_calls == 1);

  // 第 kRetryIntervalTicks 帧触发一次重试（仍未就绪）。
  handler.Tick();
  assert(rt.mouse_add_calls == 2);
  assert(rt.keyboard_add_calls == 0);
  assert(!handler.AreDevicesReady());

  // 3. Unity InputSystem.s_Manager 创建完成，下一次节流周期自动挂载双设备并补刷缓存状态。
  rt.mouse_manager_ready = true;
  rt.keyboard_manager_ready = true;
  for (int i = 0; i < InputSystemInputHandler::kRetryIntervalTicks; ++i) {
    handler.Tick();
  }
  assert(handler.AreDevicesReady());
  assert(handler.HasMouseDevice());
  assert(handler.HasKeyboardDevice());
  assert(rt.mouse_add_calls == 3);
  assert(rt.keyboard_add_calls == 1);

  // 缓存的绝对鼠标位置、按键与 W 键被同步，且未就绪期间的脏 delta/scroll 为 0。
  assert(rt.queued_mouse_states.size() == 1);
  assert(Near(rt.queued_mouse_states[0].positon[0], 640.0f));
  assert(Near(rt.queued_mouse_states[0].positon[1], 360.0f));
  assert((rt.queued_mouse_states[0].buttons & 1u) != 0);
  assert(Near(rt.queued_mouse_states[0].delta[0], 0.0f));
  assert(Near(rt.queued_mouse_states[0].delta[1], 0.0f));
  assert(Near(rt.queued_mouse_states[0].scroll[1], 0.0f));
  assert(rt.queued_keyboard_states.size() == 1);

  // 4. 就绪后继续 Tick 不再重复调用 AddDevice。
  for (int i = 0; i < InputSystemInputHandler::kRetryIntervalTicks * 3; ++i) {
    handler.Tick();
  }
  assert(rt.mouse_add_calls == 3);
  assert(rt.keyboard_add_calls == 1);
}

static void TestPartialAttachmentDoesNotDuplicateMouse() {
  DelayedInputSystemRuntime rt;
  rt.mouse_manager_ready = true;
  rt.keyboard_manager_ready = false;

  InputSystemInputHandler handler(&rt);
  assert(handler.HasMouseDevice());
  assert(!handler.HasKeyboardDevice());
  assert(!handler.AreDevicesReady());
  assert(rt.mouse_add_calls == 1);
  assert(rt.keyboard_add_calls == 1);

  // Keyboard 稍后就绪：重试只能补建 Keyboard，绝不可重复添加 Mouse。
  rt.keyboard_manager_ready = true;
  assert(handler.EnsureDevices());
  assert(handler.AreDevicesReady());
  assert(rt.mouse_add_calls == 1);
  assert(rt.keyboard_add_calls == 2);
}

static void TestInputManagerReadyGateIntegration() {
  DelayedInputSystemRuntime rt;
  rt.mouse_manager_ready = false;
  rt.keyboard_manager_ready = false;

  auto& mgr = InputManager::GetInstance();
  InputConfiguration cfg{};
  cfg.enable_input_system_input = true;
  cfg.enable_legacy_input = false;
  cfg.resolution_may_change = false;
  mgr.Initialize(&rt, cfg);

  // 冷启动尚未就绪：InputManager 必须准确上报未就绪。
  assert(mgr.IsInitialized());
  assert(!mgr.IsInputSystemReady());
  assert(!mgr.EnsureInputSystemReady());

  // 模拟 Unity InputSystem 就绪后由主队列保底定时器调用 EnsureInputSystemReady()。
  rt.mouse_manager_ready = true;
  rt.keyboard_manager_ready = true;
  assert(mgr.EnsureInputSystemReady());
  assert(mgr.IsInputSystemReady());

  // 再次调用应保持幂等，不重复 AddDevice。
  const int mouse_calls_after_ready = rt.mouse_add_calls;
  const int keyboard_calls_after_ready = rt.keyboard_add_calls;
  assert(mgr.EnsureInputSystemReady());
  assert(rt.mouse_add_calls == mouse_calls_after_ready);
  assert(rt.keyboard_add_calls == keyboard_calls_after_ready);

  // 端到端验证：先点击底部 UI 坐标，再经由 Cursor.lockState 进入/退出 Locked，
  // 后续注入鼠标左键（如战后残留普攻）入队给 Unity InputSystem 的坐标必须是渲染中心 (960, 540)。
  Cursor::SetLockState(CursorLockMode::None);
  mgr.SetFocusedForTest(false);
  mgr.InjectMousePosition(1695.0f, 67.0f);
  rt.queued_mouse_states.clear();

  Cursor::SetLockState(CursorLockMode::Locked);
  assert(!rt.queued_mouse_states.empty());
  assert(Near(rt.queued_mouse_states.back().positon[0], 960.0f));
  assert(Near(rt.queued_mouse_states.back().positon[1], 540.0f));

  Cursor::SetLockState(CursorLockMode::None);
  mgr.InjectMouseButton(0, true);
  assert(!rt.queued_mouse_states.empty());
  assert(Near(rt.queued_mouse_states.back().positon[0], 960.0f));
  assert(Near(rt.queued_mouse_states.back().positon[1], 540.0f));
  assert((rt.queued_mouse_states.back().buttons & 1u) != 0);
  mgr.ReleaseAllInjected();
}

}  // namespace

int main() {
  @autoreleasepool {
    TestColdStartRaceRetryAndFlush();
    TestPartialAttachmentDoesNotDuplicateMouse();
    TestInputManagerReadyGateIntegration();
    std::printf("input_system_retry_test: all assertions passed\n");
  }
  return 0;
}
