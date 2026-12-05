#include "VirtualGamepad.h"

#include <atomic>
#include <cmath>
#include <mutex>

#import <GameController/GameController.h>
#import <objc/runtime.h>
#import <os/log.h>

namespace zzzbridge
{
namespace
{

std::mutex g_hook_mutex;
bool g_hooks_installed = false;

GCController* g_virtual_controller = nil;
std::atomic<bool> g_virtual_attached { false };
std::atomic<int> g_virtual_profile { static_cast<int>(GamepadProfile::Xbox) };
thread_local bool g_allow_snapshot_write = false;

IMP g_orig_controllers = nullptr;
IMP g_orig_current = nullptr;
IMP g_orig_is_snapshot = nullptr;
IMP g_orig_vendor_name = nullptr;
IMP g_orig_product_category = nullptr;
IMP g_orig_attached_to_device = nullptr;

struct ScopedSnapshotWrite
{
    bool previous;
    ScopedSnapshotWrite() : previous(g_allow_snapshot_write) { g_allow_snapshot_write = true; }
    ~ScopedSnapshotWrite() { g_allow_snapshot_write = previous; }
};

NSArray<GCController*>* SwizzledControllers(id self, SEL _cmd)
{
    NSArray<GCController*>* base = g_orig_controllers
        ? reinterpret_cast<NSArray<GCController*>* (*)(id, SEL)>(g_orig_controllers)(self, _cmd)
        : @[];
    GCController* virt = g_virtual_controller;
    if (!g_virtual_attached.load() || !virt) return base;
    if ([base containsObject:virt]) return base;
    return [base arrayByAddingObject:virt];
}

GCController* SwizzledCurrent(id self, SEL _cmd)
{
    GCController* base = g_orig_current
        ? reinterpret_cast<GCController* (*)(id, SEL)>(g_orig_current)(self, _cmd)
        : nil;
    GCController* virt = g_virtual_controller;
    if (g_virtual_attached.load() && virt) {
        return virt;
    }
    return base;
}

BOOL SwizzledIsSnapshot(id self, SEL _cmd)
{
    if (self == g_virtual_controller) {
        return g_allow_snapshot_write ? YES : NO;
    }
    return g_orig_is_snapshot
        ? reinterpret_cast<BOOL (*)(id, SEL)>(g_orig_is_snapshot)(self, _cmd)
        : NO;
}

NSString* SwizzledVendorName(id self, SEL _cmd)
{
    if (self == g_virtual_controller) {
        const auto profile = static_cast<GamepadProfile>(g_virtual_profile.load());
        return profile == GamepadProfile::DS4
            ? @"DualShock 4 Wireless Controller"
            : @"Xbox Wireless Controller";
    }
    return g_orig_vendor_name
        ? reinterpret_cast<NSString* (*)(id, SEL)>(g_orig_vendor_name)(self, _cmd)
        : nil;
}

NSString* SwizzledProductCategory(id self, SEL _cmd)
{
    if (self == g_virtual_controller) {
        const auto profile = static_cast<GamepadProfile>(g_virtual_profile.load());
        return profile == GamepadProfile::DS4 ? @"DualShock 4" : @"Xbox One";
    }
    return g_orig_product_category
        ? reinterpret_cast<NSString* (*)(id, SEL)>(g_orig_product_category)(self, _cmd)
        : @"Generic Controller";
}

BOOL SwizzledIsAttachedToDevice(id self, SEL _cmd)
{
    if (self == g_virtual_controller) return NO;
    return g_orig_attached_to_device
        ? reinterpret_cast<BOOL (*)(id, SEL)>(g_orig_attached_to_device)(self, _cmd)
        : NO;
}

void SwizzleMethod(Class cls, SEL selector, IMP replacement, IMP* original_out)
{
    Method method = class_getInstanceMethod(cls, selector);
    if (!method) return;
    *original_out = method_getImplementation(method);
    if (!class_addMethod(cls, selector, replacement, method_getTypeEncoding(method))) {
        method_setImplementation(method, replacement);
    }
}

void DispatchToHandlerQueue(GCController* controller, dispatch_block_t block)
{
    if (!block) return;
    dispatch_queue_t queue = controller.handlerQueue;
    if (!queue || queue == dispatch_get_main_queue()) {
        if ([NSThread isMainThread]) block();
        else dispatch_async(dispatch_get_main_queue(), block);
        return;
    }
    dispatch_async(queue, block);
}

void UpdateButtonInput(GCController* controller,
                       GCExtendedGamepad* pad,
                       GCControllerButtonInput* button,
                       float old_value,
                       float new_value)
{
    if (!button) return;
    if (std::fabs(old_value - new_value) < 1e-5f) return;

    const bool old_pressed = old_value > 0.0f;
    const bool new_pressed = new_value > 0.0f;
    {
        ScopedSnapshotWrite guard;
        [button setValue:new_value];
    }

    // 某些 macOS/Catalyst 版本下 snapshot 控制器的 setValue: 不会自动触发 handler，
    // 显式在 handlerQueue 上补发一次通知以同时兼容轮询和回调两种读取方式。
    GCControllerButtonValueChangedHandler value_handler = button.valueChangedHandler;
    GCControllerButtonValueChangedHandler pressed_handler = button.pressedChangedHandler;
    GCExtendedGamepadValueChangedHandler pad_handler = pad.valueChangedHandler;
    if (value_handler || (pressed_handler && old_pressed != new_pressed) || pad_handler) {
        DispatchToHandlerQueue(controller, ^{
            if (value_handler) value_handler(button, new_value, new_pressed ? YES : NO);
            if (pressed_handler && old_pressed != new_pressed) {
                pressed_handler(button, new_value, new_pressed ? YES : NO);
            }
            if (pad_handler) pad_handler(pad, button);
        });
    }
}

void UpdateDirectionPad(GCController* controller,
                        GCExtendedGamepad* pad,
                        GCControllerDirectionPad* dpad,
                        StickAxes old_axes,
                        StickAxes new_axes)
{
    if (!dpad) return;
    if (std::fabs(old_axes.x - new_axes.x) < 1e-5f && std::fabs(old_axes.y - new_axes.y) < 1e-5f) {
        return;
    }

    {
        ScopedSnapshotWrite guard;
        [dpad setValueForXAxis:new_axes.x yAxis:new_axes.y];
    }

    GCControllerDirectionPadValueChangedHandler dpad_handler = dpad.valueChangedHandler;
    GCControllerAxisValueChangedHandler x_handler = dpad.xAxis.valueChangedHandler;
    GCControllerAxisValueChangedHandler y_handler = dpad.yAxis.valueChangedHandler;
    GCExtendedGamepadValueChangedHandler pad_handler = pad.valueChangedHandler;
    const bool x_changed = std::fabs(old_axes.x - new_axes.x) >= 1e-5f;
    const bool y_changed = std::fabs(old_axes.y - new_axes.y) >= 1e-5f;

    if (dpad_handler || (x_handler && x_changed) || (y_handler && y_changed) || pad_handler) {
        DispatchToHandlerQueue(controller, ^{
            if (dpad_handler) dpad_handler(dpad, new_axes.x, new_axes.y);
            if (x_handler && x_changed) x_handler(dpad.xAxis, new_axes.x);
            if (y_handler && y_changed) y_handler(dpad.yAxis, new_axes.y);
            if (pad_handler) pad_handler(pad, dpad);
        });
    }
}

GCControllerButtonInput* MapButton(GCExtendedGamepad* pad, Button button)
{
    switch (button) {
    case Button::A: return pad.buttonA;
    case Button::B: return pad.buttonB;
    case Button::X: return pad.buttonX;
    case Button::Y: return pad.buttonY;
    case Button::LeftShoulder: return pad.leftShoulder;
    case Button::RightShoulder: return pad.rightShoulder;
    case Button::LeftThumbstick: return pad.leftThumbstickButton;
    case Button::RightThumbstick: return pad.rightThumbstickButton;
    case Button::Menu: return pad.buttonMenu;
    case Button::Options: return pad.buttonOptions;
    case Button::Home: return pad.buttonHome;
    case Button::DpadUp:
    case Button::DpadDown:
    case Button::DpadLeft:
    case Button::DpadRight:
    case Button::Count:
        return nil;
    }
    return nil;
}

} // namespace

VirtualGamepad::VirtualGamepad() = default;
VirtualGamepad::~VirtualGamepad() = default;

void VirtualGamepad::installHooks()
{
    std::lock_guard lock(g_hook_mutex);
    if (g_hooks_installed) return;

    Class gc_class = GCController.class;
    Class gc_meta = object_getClass(gc_class);
    SwizzleMethod(gc_meta, @selector(controllers), reinterpret_cast<IMP>(SwizzledControllers), &g_orig_controllers);
    SwizzleMethod(gc_meta, @selector(current), reinterpret_cast<IMP>(SwizzledCurrent), &g_orig_current);
    SwizzleMethod(gc_class, @selector(isSnapshot), reinterpret_cast<IMP>(SwizzledIsSnapshot), &g_orig_is_snapshot);
    SwizzleMethod(gc_class, @selector(vendorName), reinterpret_cast<IMP>(SwizzledVendorName), &g_orig_vendor_name);
    SwizzleMethod(gc_class, @selector(productCategory), reinterpret_cast<IMP>(SwizzledProductCategory), &g_orig_product_category);
    SwizzleMethod(gc_class, @selector(isAttachedToDevice), reinterpret_cast<IMP>(SwizzledIsAttachedToDevice), &g_orig_attached_to_device);

    GCController.shouldMonitorBackgroundEvents = YES;
    g_hooks_installed = true;
}

bool VirtualGamepad::attach(GamepadProfile profile)
{
    installHooks();
    profile_ = profile;
    g_virtual_profile.store(static_cast<int>(profile));

    if (!g_virtual_controller) {
        g_virtual_controller = [GCController controllerWithExtendedGamepad];
        if (!g_virtual_controller || !g_virtual_controller.extendedGamepad) {
            os_log_error(OS_LOG_DEFAULT, "[ZZZPlayCoverBridge] failed to create GCController extended gamepad");
            return false;
        }
        g_virtual_controller.playerIndex = GCControllerPlayerIndex1;
    }

    GCController.shouldMonitorBackgroundEvents = YES;
    const bool was_attached = attached_;
    attached_ = true;
    g_virtual_attached.store(true);

    if (!was_attached) {
        [NSNotificationCenter.defaultCenter postNotificationName:GCControllerDidConnectNotification
                                                          object:g_virtual_controller];
        [NSNotificationCenter.defaultCenter postNotificationName:GCControllerDidBecomeCurrentNotification
                                                          object:g_virtual_controller];
        os_log_info(OS_LOG_DEFAULT, "[ZZZPlayCoverBridge] virtual GCController attached (profile=%{public}s)",
                    ProfileName(profile_));
    }
    return true;
}

void VirtualGamepad::detach()
{
    if (!attached_) return;
    reset();
    attached_ = false;
    g_virtual_attached.store(false);
    if (g_virtual_controller) {
        [NSNotificationCenter.defaultCenter postNotificationName:GCControllerDidStopBeingCurrentNotification
                                                          object:g_virtual_controller];
        [NSNotificationCenter.defaultCenter postNotificationName:GCControllerDidDisconnectNotification
                                                          object:g_virtual_controller];
    }
}

bool VirtualGamepad::setProfile(GamepadProfile profile)
{
    if (attached_ && profile_ == profile) return true;
    if (attached_) {
        detach();
    }
    return attach(profile);
}

void VirtualGamepad::reconnect()
{
    const auto current = profile_;
    if (attached_) detach();
    attach(current);
}

bool VirtualGamepad::setKey(std::string_view key, bool down)
{
    if (!attached_) attach(profile_);
    const GamepadState previous = state_;
    if (!state_.setKey(key, down)) return false;
    syncToController(previous);
    return true;
}

void VirtualGamepad::setButton(Button button, float value)
{
    if (!attached_) attach(profile_);
    const GamepadState previous = state_;
    state_.setButton(button, value);
    syncToController(previous);
}

void VirtualGamepad::setTrigger(StickSide side, float value)
{
    if (!attached_) attach(profile_);
    const GamepadState previous = state_;
    state_.setTrigger(side, value);
    syncToController(previous);
}

void VirtualGamepad::setStick(StickSide side, float x, float y)
{
    if (!attached_) attach(profile_);
    const GamepadState previous = state_;
    state_.setAnalogStick(side, x, y);
    syncToController(previous);
}

void VirtualGamepad::reset()
{
    const GamepadState previous = state_;
    state_.reset();
    if (attached_) {
        syncToController(previous);
    }
}

bool VirtualGamepad::attached() const
{
    return attached_ && g_virtual_controller != nil;
}

GamepadProfile VirtualGamepad::profile() const
{
    return profile_;
}

id VirtualGamepad::rawController() const
{
    return g_virtual_controller;
}

void VirtualGamepad::syncToController(const GamepadState& previous)
{
    GCController* controller = g_virtual_controller;
    GCExtendedGamepad* pad = controller.extendedGamepad;
    if (!controller || !pad) return;

    constexpr Button kScalarButtons[] = {
        Button::A, Button::B, Button::X, Button::Y,
        Button::LeftShoulder, Button::RightShoulder,
        Button::LeftThumbstick, Button::RightThumbstick,
        Button::Menu, Button::Options, Button::Home,
    };
    for (Button button : kScalarButtons) {
        UpdateButtonInput(controller, pad, MapButton(pad, button),
                          previous.buttonValue(button), state_.buttonValue(button));
    }

    UpdateButtonInput(controller, pad, pad.leftTrigger, previous.leftTrigger(), state_.leftTrigger());
    UpdateButtonInput(controller, pad, pad.rightTrigger, previous.rightTrigger(), state_.rightTrigger());

    UpdateDirectionPad(controller, pad, pad.dpad, previous.dpadAxes(), state_.dpadAxes());
    UpdateDirectionPad(controller, pad, pad.leftThumbstick,
                       previous.effectiveStick(StickSide::Left),
                       state_.effectiveStick(StickSide::Left));
    UpdateDirectionPad(controller, pad, pad.rightThumbstick,
                       previous.effectiveStick(StickSide::Right),
                       state_.effectiveStick(StickSide::Right));

    ++update_count_;
}

NSDictionary* VirtualGamepad::statusDictionary() const
{
    GCController* controller = g_virtual_controller;
    GCExtendedGamepad* pad = controller.extendedGamepad;
    const auto ls = state_.effectiveStick(StickSide::Left);
    const auto rs = state_.effectiveStick(StickSide::Right);
    const auto dpad = state_.dpadAxes();

    return @{
        @"attached": @(attached()),
        @"profile": @(ProfileName(profile_)),
        @"vendor_name": controller.vendorName ?: @"",
        @"product_category": controller.productCategory ?: @"",
        @"controller_count": @(GCController.controllers.count),
        @"monitor_background_events": @(GCController.shouldMonitorBackgroundEvents),
        @"has_options_button": @(pad.buttonOptions != nil),
        @"has_home_button": @(pad.buttonHome != nil),
        @"has_thumbstick_buttons": @(pad.leftThumbstickButton != nil && pad.rightThumbstickButton != nil),
        @"update_count": @(update_count_),
        @"active_input": @(state_.hasAnyActiveInput()),
        @"left_stick": @[@(ls.x), @(ls.y)],
        @"right_stick": @[@(rs.x), @(rs.y)],
        @"dpad": @[@(dpad.x), @(dpad.y)],
        @"left_trigger": @(state_.leftTrigger()),
        @"right_trigger": @(state_.rightTrigger()),
        @"button_a_pressed": @(pad ? pad.buttonA.isPressed : NO),
    };
}

VirtualGamepad& GetVirtualGamepad()
{
    static VirtualGamepad* instance = new VirtualGamepad;
    return *instance;
}

} // namespace zzzbridge
