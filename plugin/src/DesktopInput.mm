#include "DesktopInput.h"

#include "KeyMapping.h"

#include <atomic>
#include <memory>

#import <os/log.h>

#if defined(ZZZ_ENABLE_UNIDESK) && ZZZ_ENABLE_UNIDESK
#include "games/game.h"
#include "games/game_registry.h"
#include "input/cursor.h"
#include "input/input_manager.h"
#include "input/keycode.h"
#include "utils/platform_utils.h"
#include "utils/task_utils.h"
#endif

namespace zzzbridge
{
namespace
{

enum class InitState : int
{
    NotStarted = 0,
    ConnectingIl2Cpp = 1,
    WaitingIl2CppReady = 2,
    Ready = 3,
    FailedNullRuntime = 4,
    FailedConnect = 5,
    DisabledHostTest = 6,
};

std::atomic<int> g_init_state { static_cast<int>(InitState::NotStarted) };

const char* InitStateName(int raw)
{
    switch (static_cast<InitState>(raw)) {
    case InitState::NotStarted: return "not_started";
    case InitState::ConnectingIl2Cpp: return "connecting_il2cpp";
    case InitState::WaitingIl2CppReady: return "waiting_il2cpp_ready";
    case InitState::Ready: return "ready";
    case InitState::FailedNullRuntime: return "il2cpp_runtime_null";
    case InitState::FailedConnect: return "il2cpp_connect_failed";
    case InitState::DisabledHostTest: return "disabled_in_host_test";
    }
    return "unknown";
}

#if defined(ZZZ_ENABLE_UNIDESK) && ZZZ_ENABLE_UNIDESK
std::atomic<bool> g_ready { false };
std::atomic<bool> g_failed { false };

bool ResolveRenderSize(int* width_out, int* height_out)
{
    auto& mgr = unideskinput::InputManager::GetInstance();
    auto* il2cpp = mgr.GetIl2CppRuntime();
    if (!il2cpp) return false;
    const int w = il2cpp->UnityEngine_Screen_GetWidth();
    const int h = il2cpp->UnityEngine_Screen_GetHeight();
    if (w <= 0 || h <= 0) return false;
    *width_out = w;
    *height_out = h;
    return true;
}

const char* CursorLockStateName(unideskinput::CursorLockMode mode)
{
    switch (mode) {
    case unideskinput::CursorLockMode::None: return "none";
    case unideskinput::CursorLockMode::Locked: return "locked";
    case unideskinput::CursorLockMode::Confined: return "confined";
    }
    return "none";
}
#endif

} // namespace

void DesktopInput::start()
{
    if (started_) return;
    started_ = true;

#if defined(ZZZ_ENABLE_UNIDESK) && ZZZ_ENABLE_UNIDESK
    g_init_state.store(static_cast<int>(InitState::ConnectingIl2Cpp));
    unideskinput::TaskUtils::RunInBackground([]() {
        constexpr int kMaxConnectAttempts = 300;
        constexpr float kWaitConnectInterval = 0.1f;
        constexpr float kWaitInitInterval = 0.1f;

        static std::unique_ptr<unideskinput::Game> game =
            unideskinput::GameRegistry::CreateCurrentGame();

        const float startup_delay = game->GetStartupDelay();
        if (startup_delay > 0.0f) {
            unideskinput::TaskUtils::Sleep(startup_delay);
        }

        auto* il2cpp = game->GetIl2CppRuntime();
        if (!il2cpp) {
            g_failed.store(true);
            g_init_state.store(static_cast<int>(InitState::FailedNullRuntime));
            os_log_error(OS_LOG_DEFAULT, "[ZZZPlayCoverBridge] Unidesk IL2CPP runtime is null");
            return;
        }

        bool connected = false;
        for (int i = 0; i < kMaxConnectAttempts; ++i) {
            if (il2cpp->Connect()) {
                connected = true;
                break;
            }
            unideskinput::TaskUtils::Sleep(kWaitConnectInterval);
        }
        if (!connected) {
            g_failed.store(true);
            g_init_state.store(static_cast<int>(InitState::FailedConnect));
            os_log_error(OS_LOG_DEFAULT, "[ZZZPlayCoverBridge] Unidesk IL2CPP connect failed");
            return;
        }

        g_init_state.store(static_cast<int>(InitState::WaitingIl2CppReady));
        while (!il2cpp->IsReady()) {
            unideskinput::TaskUtils::Sleep(kWaitInitInterval);
        }

        unideskinput::TaskUtils::RunOnMainThread([]() {
            game->Initialize();
            unideskinput::PlatformUtils::StartTick([]() {
                unideskinput::InputManager::GetInstance().Tick();
            });
            g_ready.store(true);
            g_init_state.store(static_cast<int>(InitState::Ready));
            os_log_info(OS_LOG_DEFAULT, "[ZZZPlayCoverBridge] Unidesk ZZZ PC mode ready");
        });
    });
#else
    g_init_state.store(static_cast<int>(InitState::DisabledHostTest));
#endif
}

bool DesktopInput::isReady() const
{
#if defined(ZZZ_ENABLE_UNIDESK) && ZZZ_ENABLE_UNIDESK
    return g_ready.load();
#else
    return false;
#endif
}

void DesktopInput::setAutomationActive(bool active)
{
#if defined(ZZZ_ENABLE_UNIDESK) && ZZZ_ENABLE_UNIDESK
    if (!g_ready.load()) return;
    unideskinput::InputManager::GetInstance().SetAutomationActive(active);
#else
    (void)active;
#endif
}

void DesktopInput::resetAll()
{
#if defined(ZZZ_ENABLE_UNIDESK) && ZZZ_ENABLE_UNIDESK
    if (!g_ready.load()) return;
    unideskinput::InputManager::GetInstance().ReleaseAllInjected();
#endif
}

bool DesktopInput::setKey(const std::string& key_name, bool down, std::string* error_out)
{
    const auto parsed = ParseDesktopInputName(key_name);
    if (!parsed) {
        if (error_out) *error_out = "unsupported desktop key: " + key_name;
        return false;
    }

#if defined(ZZZ_ENABLE_UNIDESK) && ZZZ_ENABLE_UNIDESK
    if (!g_ready.load()) {
        if (error_out) *error_out = "desktop PC input runtime not ready yet";
        return false;
    }
    auto& mgr = unideskinput::InputManager::GetInstance();
    if (parsed->is_mouse) {
        mgr.InjectMouseButton(parsed->code, down);
    } else {
        mgr.InjectKey(static_cast<unideskinput::KeyCode>(parsed->code), down);
    }
    return true;
#else
    (void)down;
    if (error_out) *error_out = "desktop PC input is disabled in host test build";
    return false;
#endif
}

bool DesktopInput::setMousePositionNormalized(double nx, double ny, std::string* error_out)
{
#if defined(ZZZ_ENABLE_UNIDESK) && ZZZ_ENABLE_UNIDESK
    if (!g_ready.load()) {
        if (error_out) *error_out = "desktop PC input runtime not ready yet";
        return false;
    }
    int rw = 0;
    int rh = 0;
    if (!ResolveRenderSize(&rw, &rh)) {
        if (error_out) *error_out = "Unity Screen render size unavailable";
        return false;
    }
    const auto [ux, uy] = NormalizedTopLeftToUnityPixels(nx, ny, rw, rh);
    unideskinput::InputManager::GetInstance().InjectMousePosition(ux, uy);
    return true;
#else
    (void)nx;
    (void)ny;
    if (error_out) *error_out = "desktop PC input is disabled in host test build";
    return false;
#endif
}

bool DesktopInput::setMouseButton(
    int button, bool down, bool has_pos, double nx, double ny, std::string* error_out)
{
    if (button < 0 || button >= 5) {
        if (error_out) *error_out = "mouse button index must be 0..4";
        return false;
    }

#if defined(ZZZ_ENABLE_UNIDESK) && ZZZ_ENABLE_UNIDESK
    if (!g_ready.load()) {
        if (error_out) *error_out = "desktop PC input runtime not ready yet";
        return false;
    }
    if (has_pos) {
        if (!setMousePositionNormalized(nx, ny, error_out)) return false;
    }
    unideskinput::InputManager::GetInstance().InjectMouseButton(button, down);
    return true;
#else
    (void)down;
    (void)has_pos;
    (void)nx;
    (void)ny;
    if (error_out) *error_out = "desktop PC input is disabled in host test build";
    return false;
#endif
}

bool DesktopInput::moveMouseDelta(double dx, double dy, std::string* error_out)
{
#if defined(ZZZ_ENABLE_UNIDESK) && ZZZ_ENABLE_UNIDESK
    if (!g_ready.load()) {
        if (error_out) *error_out = "desktop PC input runtime not ready yet";
        return false;
    }
    // 输入约定与 Windows mouse_event 一致（+dx 向右，+dy 向下）；Unity 视角 Y 轴向上为正故取反。
    unideskinput::InputManager::GetInstance().InjectMouseMoveDelta(
        static_cast<float>(dx), static_cast<float>(-dy));
    return true;
#else
    (void)dx;
    (void)dy;
    if (error_out) *error_out = "desktop PC input is disabled in host test build";
    return false;
#endif
}

bool DesktopInput::scrollMouse(
    double dx, double dy, bool has_pos, double nx, double ny, std::string* error_out)
{
#if defined(ZZZ_ENABLE_UNIDESK) && ZZZ_ENABLE_UNIDESK
    if (!g_ready.load()) {
        if (error_out) *error_out = "desktop PC input runtime not ready yet";
        return false;
    }
    if (has_pos) {
        if (!setMousePositionNormalized(nx, ny, error_out)) return false;
    }
    unideskinput::InputManager::GetInstance().InjectMouseScroll(
        static_cast<float>(dx), static_cast<float>(dy));
    return true;
#else
    (void)dx;
    (void)dy;
    (void)has_pos;
    (void)nx;
    (void)ny;
    if (error_out) *error_out = "desktop PC input is disabled in host test build";
    return false;
#endif
}

NSDictionary* DesktopInput::statusDictionary() const
{
#if defined(ZZZ_ENABLE_UNIDESK) && ZZZ_ENABLE_UNIDESK
    int rw = 0;
    int rh = 0;
    const bool ready = g_ready.load();
    if (ready) {
        ResolveRenderSize(&rw, &rh);
    }
    auto& mgr = unideskinput::InputManager::GetInstance();
    const char* state_name = InitStateName(g_init_state.load());
    return @{
        @"enabled": @YES,
        @"ready": @(ready),
        @"failed": @(g_failed.load()),
        @"state": [NSString stringWithUTF8String:state_name] ?: @"",
        @"render_width": @(rw),
        @"render_height": @(rh),
        @"focused": @(ready ? mgr.IsFocused() : false),
        @"automation_active": @(ready ? mgr.IsAutomationActive() : false),
        @"cursor_visible": @(ready ? unideskinput::Cursor::IsVisible() : true),
        @"cursor_lock_state": [NSString stringWithUTF8String:ready
            ? CursorLockStateName(unideskinput::Cursor::GetLockState())
            : "none"],
    };
#else
    const char* state_name = InitStateName(g_init_state.load());
    return @{
        @"enabled": @NO,
        @"ready": @NO,
        @"failed": @NO,
        @"state": [NSString stringWithUTF8String:state_name] ?: @"",
        @"render_width": @0,
        @"render_height": @0,
        @"focused": @NO,
        @"automation_active": @NO,
        @"cursor_visible": @YES,
        @"cursor_lock_state": @"none",
    };
#endif
}

DesktopInput& GetDesktopInput()
{
    static DesktopInput instance;
    return instance;
}

} // namespace zzzbridge
