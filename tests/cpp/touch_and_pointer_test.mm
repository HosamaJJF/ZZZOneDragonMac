#include "il2cpp/il2cpp_runtime.h"
#include "games/game.h"
#include "games/game_registry.h"
#include "input/UnityView+Swizzling.h"
#include "input/cursor.h"
#include "input/handler/input_handler.h"
#include "input/handler/mouse_to_touch_input_handler.h"
#include "input/input_manager.h"
#include "input/source/mouse_position_provider.h"
#include "utils/platform_utils.h"

#include <cassert>
#include <cmath>
#include <cstdio>
#include <memory>
#include <vector>

#import <Foundation/Foundation.h>
#import <UIKit/UIKit.h>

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

class MockIl2CppRuntime final : public Il2CppRuntime {
 public:
  int width = 1920;
  int height = 1080;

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
  void* UnityEngine_InputSystem_AddDevice(const char*) override { return nullptr; }
  void UnityEngine_StateEvent_From(void*, UnityEngine::InputEventPtr*) override {}
  void UnityEngine_InputSystem_QueueEvent(UnityEngine::InputEventPtr) override {}
  int UnityEngine_Screen_GetWidth() override { return width; }
  int UnityEngine_Screen_GetHeight() override { return height; }
  void* Il2CppString_New(const char*) override { return nullptr; }
  int Il2CppString_GetLength(void*) override { return 0; }
  char16_t* Il2CppString_GetChars(void*) override { return nullptr; }
};

class RecordingHandler final : public InputHandler {
 public:
  struct ButtonEvent {
    int button;
    bool pressed;
  };
  struct Vec2 {
    float x;
    float y;
  };

  std::vector<ButtonEvent> button_events;
  std::vector<Vec2> positions;
  std::vector<Vec2> deltas;
  int flush_count = 0;

  void Reset() {
    button_events.clear();
    positions.clear();
    deltas.clear();
    flush_count = 0;
  }

  void SetKey(KeyCode, bool) override {}
  void SetMouseButton(int button, bool pressed) override {
    button_events.push_back({button, pressed});
  }
  void SetMousePosition(float x, float y) override {
    positions.push_back({x, y});
  }
  void SetMouseMoveDelta(float x, float y) override {
    deltas.push_back({x, y});
  }
  void SetMouseScrollDelta(float, float) override {}
  void FlushMousePosition() override { ++flush_count; }
};

static bool Near(float a, float b, float eps = 0.5f) {
  return std::fabs(a - b) <= eps;
}

// 模拟原生 Unity 多点触控状态
static int g_native_touch_count = 0;
static UnityEngine::Touch g_native_touches[4]{};

static int MockOrigGetTouchCount() {
  return g_native_touch_count;
}

static void MockOrigGetTouch(int index, UnityEngine::Touch* out) {
  assert(index >= 0 && index < g_native_touch_count);
  *out = g_native_touches[index];
}

__attribute__((noinline)) static int CallGetTouchCountFromOtherSite(void** count_slot) {
  auto fn = reinterpret_cast<int (*)()>(*count_slot);
  volatile int result = fn();
  return result;
}

__attribute__((noinline)) static int CallGetTouchCountFromAllowedSite(void** count_slot) {
  auto fn = reinterpret_cast<int (*)()>(*count_slot);
  volatile int result = fn();
  return result;
}

__attribute__((noinline)) static void CallGetTouchWithLazyResolve(
    void** touch_slot, int index, UnityEngine::Touch* out) {
  if (*touch_slot == nullptr) {
    // 模拟 Unity 托管包装在 slot 为空时自动懒解析真实原生 GetTouch_Injected。
    *touch_slot = reinterpret_cast<void*>(&MockOrigGetTouch);
  }
  auto fn = reinterpret_cast<void (*)(int, UnityEngine::Touch*)>(*touch_slot);
  fn(index, out);
}

}  // namespace

@interface TestMockView : NSObject
@property(nonatomic) CGRect bounds;
@property(nonatomic, strong) id window;
@property(nonatomic, strong) NSMutableArray<UIGestureRecognizer*>* attachedGestures;
- (void)addGestureRecognizer:(UIGestureRecognizer*)gesture;
- (void)removeGestureRecognizer:(UIGestureRecognizer*)gesture;
- (void)addInteraction:(id)interaction;
- (void)removeInteraction:(id)interaction;
@end
@implementation TestMockView
- (instancetype)init {
  self = [super init];
  if (self) {
    _attachedGestures = [NSMutableArray array];
  }
  return self;
}
- (void)addGestureRecognizer:(UIGestureRecognizer*)gesture {
  if (gesture != nil) {
    [self.attachedGestures addObject:gesture];
  }
}
- (void)removeGestureRecognizer:(UIGestureRecognizer*)gesture {
  if (gesture != nil) {
    [self.attachedGestures removeObject:gesture];
  }
}
- (void)addInteraction:(__unused id)interaction {}
- (void)removeInteraction:(__unused id)interaction {}
@end

@interface TestMockTouch : NSObject
@property(nonatomic) UITouchType type;
@property(nonatomic) UITouchPhase phase;
@property(nonatomic) CGPoint point;
- (CGPoint)locationInView:(UIView*)view;
@end
@implementation TestMockTouch
- (CGPoint)locationInView:(__unused UIView*)view {
  return self.point;
}
@end

@interface TestMockEvent : NSObject
@property(nonatomic) UIEventButtonMask buttonMask;
@end
@implementation TestMockEvent
@end

static void TestCoordinateConversion(MockIl2CppRuntime& il2cpp) {
  TestMockView* view = [TestMockView new];
  view.bounds = CGRectMake(0, 0, 960, 540);

  float ux = -1.0f;
  float uy = -1.0f;
  assert(MousePositionProvider::ConvertViewPointToUnity(
      (UIView*)view, CGPointMake(240, 135), &il2cpp, &ux, &uy));
  // UIKit (240/960=0.25, 135/540=0.25 from top) -> Unity (480, 810 from bottom)
  assert(Near(ux, 480.0f) && Near(uy, 810.0f));

  // 边界裁剪验证
  assert(MousePositionProvider::ConvertViewPointToUnity(
      (UIView*)view, CGPointMake(-50, 999), &il2cpp, &ux, &uy));
  assert(Near(ux, 0.0f) && Near(uy, 0.0f));

  assert(MousePositionProvider::ConvertViewPointToUnity(
      (UIView*)view, CGPointMake(1200, -20), &il2cpp, &ux, &uy));
  assert(Near(ux, 1919.0f) && Near(uy, 1079.0f));
}

static void TestTouchRoutingAndButtonDedup(MockIl2CppRuntime& il2cpp) {
  TestMockView* view = [TestMockView new];
  view.bounds = CGRectMake(0, 0, 960, 540);

  auto& mgr = InputManager::GetInstance();
  assert(!mgr.IsInitialized());

  // 1. 初始化前：所有触摸（含 IndirectPointer）必须原样透传。
  TestMockTouch* pre_touch = [TestMockTouch new];
  pre_touch.type = UITouchTypeIndirectPointer;
  pre_touch.phase = UITouchPhaseBegan;
  pre_touch.point = CGPointMake(100, 100);
  __block NSUInteger forwarded_count = 0;
  HandleUnityViewTouches(
      (UIView*)view,
      [NSSet setWithObject:(UITouch*)pre_touch],
      nil,
      UITouchPhaseBegan,
      ^(NSSet<UITouch*>* forward) {
        forwarded_count += forward.count;
      });
  assert(forwarded_count == 1);

  // 初始化 InputManager（宿主机测试不开启真实 IL2CPP handler，注入 RecordingHandler）
  InputConfiguration cfg{};
  cfg.enable_input_system_input = false;
  cfg.enable_legacy_input = false;
  mgr.Initialize(&il2cpp, cfg);
  auto recording = std::make_unique<RecordingHandler>();
  RecordingHandler* rec = recording.get();
  mgr.AddInputHandler(std::move(recording));
  mgr.SetFocusedForTest(true);
  mgr.SetHostPointerEventMonitorActive(false);
  ResetDirectTouchTrackingForTest();

  // 验证 MouseScrollInputSource 挂载的 UIPanGestureRecognizer 不得取消或延迟 UnityView 触摸。
  assert(view.attachedGestures.count >= 2);
  for (UIGestureRecognizer* gesture in view.attachedGestures) {
    assert(gesture.cancelsTouchesInView == NO);
    assert(gesture.delaysTouchesBegan == NO);
    assert(gesture.delaysTouchesEnded == NO);
  }

  // 2. IndirectPointer（鼠标/触控板点击）：不透传给 Unity 触屏，但实时更新坐标并刷新 InputSystem + 触发按键。
  TestMockTouch* ptr_touch = [TestMockTouch new];
  ptr_touch.type = UITouchTypeIndirectPointer;
  ptr_touch.phase = UITouchPhaseBegan;
  ptr_touch.point = CGPointMake(480, 270);
  TestMockEvent* evt = [TestMockEvent new];
  evt.buttonMask = UIEventButtonMaskPrimary;

  forwarded_count = 0;
  HandleUnityViewTouches(
      (UIView*)view,
      [NSSet setWithObject:(UITouch*)ptr_touch],
      (UIEvent*)evt,
      UITouchPhaseBegan,
      ^(NSSet<UITouch*>* forward) {
        forwarded_count += forward.count;
      });
  assert(forwarded_count == 0);
  assert(rec->positions.size() == 1);
  assert(Near(rec->positions.back().x, 960.0f) && Near(rec->positions.back().y, 540.0f));
  assert(rec->flush_count == 1);
  assert(rec->button_events.size() == 1);
  assert(rec->button_events.back().button == 0 && rec->button_events.back().pressed == true);

  // 重复来自其他物理源（如 GCMouse）的同键按下必须幂等去重。
  static_cast<InputSourceListener*>(&mgr)->OnMouseButtonChanged(0, true);
  assert(rec->button_events.size() == 1);

  // IndirectPointer 拖动：在无 host monitor 时发 delta；开启 host monitor 后不重复发 delta。
  ptr_touch.phase = UITouchPhaseMoved;
  ptr_touch.point = CGPointMake(580, 220);
  HandleUnityViewTouches(
      (UIView*)view,
      [NSSet setWithObject:(UITouch*)ptr_touch],
      (UIEvent*)evt,
      UITouchPhaseMoved,
      ^(NSSet<UITouch*>* forward) {
        forwarded_count += forward.count;
      });
  assert(forwarded_count == 0);
  assert(rec->positions.size() == 2);
  assert(Near(rec->positions.back().x, 1160.0f) && Near(rec->positions.back().y, 640.0f));
  assert(rec->deltas.size() == 1);
  assert(Near(rec->deltas.back().x, 200.0f) && Near(rec->deltas.back().y, 100.0f));

  mgr.SetHostPointerEventMonitorActive(true);
  ptr_touch.point = CGPointMake(600, 200);
  HandleUnityViewTouches(
      (UIView*)view,
      [NSSet setWithObject:(UITouch*)ptr_touch],
      (UIEvent*)evt,
      UITouchPhaseMoved,
      ^(NSSet<UITouch*>* forward) {
        forwarded_count += forward.count;
      });
  assert(rec->deltas.size() == 1);  // 有 host monitor 时不重复叠加 delta

  // 抬起：即使 event.buttonMask 归 0，仍根据缓存的按键掩码释放左键。
  ptr_touch.phase = UITouchPhaseEnded;
  evt.buttonMask = 0;
  HandleUnityViewTouches(
      (UIView*)view,
      [NSSet setWithObject:(UITouch*)ptr_touch],
      (UIEvent*)evt,
      UITouchPhaseEnded,
      ^(NSSet<UITouch*>* forward) {
        forwarded_count += forward.count;
      });
  assert(forwarded_count == 0);
  assert(rec->button_events.size() == 2);
  assert(rec->button_events.back().button == 0 && rec->button_events.back().pressed == false);

  // 3. Direct 多点触控（macOS 27 触屏双指）：全部原样透传给 Unity 原生触屏，并抑制合成左键双击。
  rec->Reset();
  TestMockTouch* finger1 = [TestMockTouch new];
  finger1.type = UITouchTypeDirect;
  finger1.phase = UITouchPhaseBegan;
  finger1.point = CGPointMake(120, 420);

  TestMockTouch* finger2 = [TestMockTouch new];
  finger2.type = UITouchTypeDirect;
  finger2.phase = UITouchPhaseBegan;
  finger2.point = CGPointMake(840, 420);

  forwarded_count = 0;
  HandleUnityViewTouches(
      (UIView*)view,
      [NSSet setWithObjects:(UITouch*)finger1, (UITouch*)finger2, nil],
      nil,
      UITouchPhaseBegan,
      ^(NSSet<UITouch*>* forward) {
        forwarded_count += forward.count;
      });
  assert(forwarded_count == 2);
  assert(mgr.HasActiveDirectTouch());
  assert(rec->button_events.empty());  // 直接触控不发虚拟鼠标左键

  // 活跃直接触控期间，GCMouse/NSEvent 合成的左键按下应被抑制以防双击。
  static_cast<InputSourceListener*>(&mgr)->OnMouseButtonChanged(0, true);
  assert(rec->button_events.empty());

  // 抬起其中一根手指：另一根手指仍活跃。
  finger2.phase = UITouchPhaseEnded;
  forwarded_count = 0;
  HandleUnityViewTouches(
      (UIView*)view,
      [NSSet setWithObject:(UITouch*)finger2],
      nil,
      UITouchPhaseEnded,
      ^(NSSet<UITouch*>* forward) {
        forwarded_count += forward.count;
      });
  assert(forwarded_count == 1);
  assert(mgr.HasActiveDirectTouch());

  // 单指移动时同步鼠标位置到手指所在点，且不注入左键点击。
  finger1.phase = UITouchPhaseMoved;
  finger1.point = CGPointMake(200, 300);
  HandleUnityViewTouches(
      (UIView*)view,
      [NSSet setWithObject:(UITouch*)finger1],
      nil,
      UITouchPhaseMoved,
      ^(NSSet<UITouch*>* forward) {
        forwarded_count += forward.count;
      });
  assert(forwarded_count == 2);
  assert(!rec->positions.empty());
  assert(Near(rec->positions.back().x, 400.0f) && Near(rec->positions.back().y, 480.0f));
  assert(rec->button_events.empty());

  // 混合集合（同时包含 1 个 Direct 与 1 个 IndirectPointer）：各自精确分流。
  rec->Reset();
  TestMockTouch* mix_direct = [TestMockTouch new];
  mix_direct.type = UITouchTypeDirect;
  mix_direct.phase = UITouchPhaseBegan;
  mix_direct.point = CGPointMake(300, 300);

  TestMockTouch* mix_ptr = [TestMockTouch new];
  mix_ptr.type = UITouchTypeIndirectPointer;
  mix_ptr.phase = UITouchPhaseBegan;
  mix_ptr.point = CGPointMake(720, 135);
  TestMockEvent* mix_evt = [TestMockEvent new];
  mix_evt.buttonMask = UIEventButtonMaskSecondary;

  forwarded_count = 0;
  HandleUnityViewTouches(
      (UIView*)view,
      [NSSet setWithObjects:(UITouch*)mix_direct, (UITouch*)mix_ptr, nil],
      (UIEvent*)mix_evt,
      UITouchPhaseBegan,
      ^(NSSet<UITouch*>* forward) {
        forwarded_count += forward.count;
        assert([forward containsObject:(UITouch*)mix_direct]);
        assert(![forward containsObject:(UITouch*)mix_ptr]);
      });
  assert(forwarded_count == 1);
  assert(rec->button_events.size() == 1);
  assert(rec->button_events.back().button == 1 && rec->button_events.back().pressed == true);

  // 释放混合测试里的间接右键与剩余直接触控。
  mix_ptr.phase = UITouchPhaseEnded;
  mix_evt.buttonMask = 0;
  HandleUnityViewTouches(
      (UIView*)view,
      [NSSet setWithObject:(UITouch*)mix_ptr],
      (UIEvent*)mix_evt,
      UITouchPhaseEnded,
      ^(NSSet<UITouch*>*) {});
  assert(rec->button_events.size() == 2);
  assert(rec->button_events.back().button == 1 && rec->button_events.back().pressed == false);

  finger1.phase = UITouchPhaseEnded;
  mix_direct.phase = UITouchPhaseEnded;
  HandleUnityViewTouches(
      (UIView*)view,
      [NSSet setWithObjects:(UITouch*)finger1, (UITouch*)mix_direct, nil],
      nil,
      UITouchPhaseEnded,
      ^(NSSet<UITouch*>*) {});
  ResetDirectTouchTrackingForTest();

  rec->Reset();
  mgr.OnPointerButtonFromView(0, true);
  mgr.InjectMouseButton(0, true);
  assert(rec->button_events.size() == 1);  // 已按下，自动化再按不重复
  // 模拟窗口失焦：只释放物理按键，不影响后台自动化持键。
  mgr.SetFocusedForTest(false);
  assert(rec->button_events.size() == 1);  // 自动化仍按住，不得提前释放
  mgr.ReleaseAllInjected();
  assert(rec->button_events.size() == 2);
  assert(rec->button_events.back().button == 0 && rec->button_events.back().pressed == false);
  mgr.SetFocusedForTest(true);

  // 验证普通悬停位置更新（经 InputSourceListener::OnMousePositionChanged）会立即 FlushMousePosition。
  rec->Reset();
  static_cast<InputSourceListener*>(&mgr)->OnMousePositionChanged(777.0f, 333.0f);
  assert(rec->positions.size() == 1);
  assert(rec->flush_count == 1);
  assert(Near(rec->positions.back().x, 777.0f) && Near(rec->positions.back().y, 333.0f));

  // 自动化移动鼠标后，物理光标即便再次停在同一旧物理坐标也必须重新下推。
  rec->Reset();
  mgr.OnPointerPositionFromView(100.0f, 200.0f, false);
  assert(rec->positions.size() == 1);
  mgr.InjectMousePosition(900.0f, 500.0f);
  assert(rec->positions.size() == 2);
  mgr.OnPointerPositionFromView(100.0f, 200.0f, false);
  assert(rec->positions.size() == 3);
  assert(Near(rec->positions.back().x, 100.0f) && Near(rec->positions.back().y, 200.0f));

  // 4. Cursor.lockState 进出 Locked 状态时归中虚拟鼠标（还原 Windows/Unity 原生行为）。
  Cursor::SetLockState(CursorLockMode::None);
  // 模拟后台运行（窗口失焦 -> force_show_cursor_ == true）且上一次点击停留在底部按钮位置。
  mgr.SetFocusedForTest(false);
  mgr.InjectMousePosition(1370.0f, 51.0f);
  rec->Reset();

  // 进入战斗（None -> Locked）：即便窗口失焦，逻辑鼠标位置也必须归中到 (960, 540) 并 Flush，且不产生 delta。
  Cursor::SetLockState(CursorLockMode::Locked);
  assert(rec->positions.size() == 1);
  assert(Near(rec->positions.back().x, 960.0f) && Near(rec->positions.back().y, 540.0f));
  assert(rec->flush_count == 1);
  assert(rec->deltas.empty());

  // 战斗中重复调用 Locked -> Locked 必须幂等，不重复刷事件。
  Cursor::SetLockState(CursorLockMode::Locked);
  assert(rec->positions.size() == 1);
  assert(rec->flush_count == 1);

  // 战斗结束解锁光标（Locked -> None）：逻辑鼠标保持从渲染中心 (960, 540) 解锁。
  Cursor::SetLockState(CursorLockMode::None);
  assert(rec->positions.size() == 2);
  assert(Near(rec->positions.back().x, 960.0f) && Near(rec->positions.back().y, 540.0f));
  assert(rec->flush_count == 2);

  // 普通 UI 状态间切换（None <-> Confined / None -> None）绝不重置鼠标位置。
  rec->Reset();
  mgr.InjectMousePosition(1695.0f, 67.0f);
  assert(rec->positions.size() == 1);
  Cursor::SetLockState(CursorLockMode::None);
  Cursor::SetLockState(CursorLockMode::Confined);
  Cursor::SetLockState(CursorLockMode::None);
  assert(rec->positions.size() == 1);
  assert(Near(rec->positions.back().x, 1695.0f) && Near(rec->positions.back().y, 67.0f));

  // 归中后切回前台手操：物理鼠标即便在同一旧坐标也必须能够立即重新同步。
  mgr.SetFocusedForTest(true);
  rec->Reset();
  mgr.OnPointerPositionFromView(300.0f, 400.0f, false);
  assert(rec->positions.size() == 1);
  Cursor::SetLockState(CursorLockMode::Locked);
  Cursor::SetLockState(CursorLockMode::None);
  assert(Near(rec->positions.back().x, 960.0f) && Near(rec->positions.back().y, 540.0f));
  mgr.OnPointerPositionFromView(300.0f, 400.0f, false);
  assert(Near(rec->positions.back().x, 300.0f) && Near(rec->positions.back().y, 400.0f));
}

static void TestMouseToTouchNativeMultitouchPassthrough() {
  void* count_slot = reinterpret_cast<void*>(&MockOrigGetTouchCount);
  void* touch_slot = nullptr;  // 故意为空，验证零风险延迟懒解析！

  const intptr_t allowed_addr =
      reinterpret_cast<intptr_t>(&CallGetTouchCountFromAllowedSite);
  const intptr_t other_addr =
      reinterpret_cast<intptr_t>(&CallGetTouchCountFromOtherSite);
  const size_t allowed_size = (other_addr > allowed_addr)
      ? static_cast<size_t>(other_addr - allowed_addr)
      : 64;
  std::vector<TouchCallerInfo> callers = {{allowed_addr, allowed_size, 0}};
  MouseToTouchInputHandler handler(&count_slot, &touch_slot, callers, -252);

  // 1. 无真实触控时：鼠标左键模拟仅对白名单调用方生效，非白名单返回 0。
  g_native_touch_count = 0;
  handler.SetMousePosition(640.0f, 360.0f);
  handler.SetMouseButton(0, true);

  assert(CallGetTouchCountFromOtherSite(&count_slot) == 0);
  assert(CallGetTouchCountFromAllowedSite(&count_slot) == 1);
  assert(touch_slot == reinterpret_cast<void*>(&MouseToTouchInputHandler::GetTouch));

  UnityEngine::Touch synthetic{};
  CallGetTouchWithLazyResolve(&touch_slot, 0, &synthetic);
  assert(synthetic.m_FingerId == -252);
  assert(synthetic.m_Phase == UnityEngine::TouchPhase::Began);
  assert(Near(synthetic.m_Position.x, 640.0f) && Near(synthetic.m_Position.y, 360.0f));

  // 松开左键并推进 2 帧，模拟结束且未解析原生槽自动还原为 nullptr。
  handler.SetMouseButton(0, false);
  handler.Tick();
  handler.Tick();
  assert(CallGetTouchCountFromAllowedSite(&count_slot) == 0);
  assert(touch_slot == nullptr);

  // 2. 真实双指多点触控到来：任何调用方都拿到 2，且首次自动触发 Unity 懒解析并透传全部手指！
  g_native_touch_count = 2;
  g_native_touches[0] = {};
  g_native_touches[0].m_FingerId = 11;
  g_native_touches[0].m_Phase = UnityEngine::TouchPhase::Moved;
  g_native_touches[0].m_Position = {150.0f, 220.0f};
  g_native_touches[1] = {};
  g_native_touches[1].m_FingerId = 22;
  g_native_touches[1].m_Phase = UnityEngine::TouchPhase::Began;
  g_native_touches[1].m_Position = {1700.0f, 310.0f};

  assert(CallGetTouchCountFromOtherSite(&count_slot) == 2);
  assert(touch_slot == nullptr);  // 放行 Unity 首次懒解析

  UnityEngine::Touch t0{};
  UnityEngine::Touch t1{};
  CallGetTouchWithLazyResolve(&touch_slot, 0, &t0);
  CallGetTouchWithLazyResolve(&touch_slot, 1, &t1);
  assert(t0.m_FingerId == 11 && Near(t0.m_Position.x, 150.0f) && Near(t0.m_Position.y, 220.0f));
  assert(t1.m_FingerId == 22 && Near(t1.m_Position.x, 1700.0f) && Near(t1.m_Position.y, 310.0f));

  // 下一帧自动捕获到原生 GetTouch 指针，之后鼠标模拟与原生多点触控均可自由切换。
  assert(CallGetTouchCountFromOtherSite(&count_slot) == 2);
  assert(touch_slot == reinterpret_cast<void*>(&MouseToTouchInputHandler::GetTouch));
  UnityEngine::Touch t1_again{};
  CallGetTouchWithLazyResolve(&touch_slot, 1, &t1_again);
  assert(t1_again.m_FingerId == 22 && Near(t1_again.m_Position.x, 1700.0f));

  // 多点触控松手后，鼠标再次点击新位置仍可精确回退到新坐标。
  g_native_touch_count = 0;
  handler.SetMousePosition(1234.0f, 567.0f);
  handler.SetMouseButton(0, true);
  assert(CallGetTouchCountFromAllowedSite(&count_slot) == 1);
  UnityEngine::Touch synthetic2{};
  CallGetTouchWithLazyResolve(&touch_slot, 0, &synthetic2);
  assert(synthetic2.m_FingerId == -252);
  assert(Near(synthetic2.m_Position.x, 1234.0f) && Near(synthetic2.m_Position.y, 567.0f));
}

int main() {
  @autoreleasepool {
    MockIl2CppRuntime il2cpp;
    TestCoordinateConversion(il2cpp);
    TestTouchRoutingAndButtonDedup(il2cpp);
    TestMouseToTouchNativeMultitouchPassthrough();
    std::printf("touch_and_pointer_test: all assertions passed\n");
  }
  return 0;
}
