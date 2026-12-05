#include "VirtualGamepad.h"

#include <atomic>
#include <cassert>
#include <cmath>
#include <cstdio>

#import <Foundation/Foundation.h>
#import <GameController/GameController.h>

using namespace zzzbridge;

static bool Near(float a, float b)
{
    return std::fabs(a - b) < 1e-4f;
}

int main()
{
    @autoreleasepool {
        auto& vg = GetVirtualGamepad();

        __block int connect_events = 0;
        id observer = [NSNotificationCenter.defaultCenter
            addObserverForName:GCControllerDidConnectNotification
                        object:nil
                         queue:nil
                    usingBlock:^(__unused NSNotification* note) {
                        ++connect_events;
                    }];

        assert(vg.attach(GamepadProfile::Xbox));
        assert(vg.attached());
        assert(connect_events == 1);
        assert(GCController.shouldMonitorBackgroundEvents == YES);

        GCController* ctrl = static_cast<GCController*>(vg.rawController());
        assert(ctrl != nil);
        assert(ctrl.extendedGamepad != nil);
        assert([GCController.controllers containsObject:ctrl]);
        assert(GCController.current == ctrl);
        assert(ctrl.isSnapshot == NO);
        assert([ctrl.vendorName isEqualToString:@"Xbox Wireless Controller"]);
        assert([ctrl.productCategory isEqualToString:@"Xbox One"]);

        // 校验按键状态写入与回调触发次数（避免双重触发或零触发）
        __block int a_value_calls = 0;
        __block int a_pressed_calls = 0;
        __block int pad_calls = 0;
        __block BOOL last_a_pressed = NO;
        ctrl.extendedGamepad.buttonA.valueChangedHandler =
            ^(__unused GCControllerButtonInput* button, __unused float value, BOOL pressed) {
                ++a_value_calls;
                last_a_pressed = pressed;
            };
        ctrl.extendedGamepad.buttonA.pressedChangedHandler =
            ^(__unused GCControllerButtonInput* button, __unused float value, __unused BOOL pressed) {
                ++a_pressed_calls;
            };
        ctrl.extendedGamepad.valueChangedHandler =
            ^(__unused GCExtendedGamepad* gamepad, __unused GCControllerElement* element) {
                ++pad_calls;
            };

        assert(vg.setKey("xbox_a", true));
        assert(ctrl.extendedGamepad.buttonA.isPressed == YES);
        assert(Near(ctrl.extendedGamepad.buttonA.value, 1.0f));
        assert(last_a_pressed == YES);
        std::printf("buttonA handlers fired: value=%d pressed=%d pad=%d\n",
                    a_value_calls, a_pressed_calls, pad_calls);
        assert(a_value_calls == 1);
        assert(a_pressed_calls == 1);
        assert(pad_calls == 1);

        // 释放 A
        assert(vg.setKey("xbox_a", false));
        assert(ctrl.extendedGamepad.buttonA.isPressed == NO);
        assert(Near(ctrl.extendedGamepad.buttonA.value, 0.0f));
        assert(last_a_pressed == NO);
        assert(a_value_calls == 2);
        assert(a_pressed_calls == 2);

        // 扳机与右摇杆
        vg.setTrigger(StickSide::Right, 0.8f);
        assert(Near(ctrl.extendedGamepad.rightTrigger.value, 0.8f));
        vg.setStick(StickSide::Right, 0.5f, -0.75f);
        assert(Near(ctrl.extendedGamepad.rightThumbstick.xAxis.value, 0.5f));
        assert(Near(ctrl.extendedGamepad.rightThumbstick.yAxis.value, -0.75f));

        // 切换 DS4 profile
        assert(vg.setProfile(GamepadProfile::DS4));
        assert([ctrl.vendorName isEqualToString:@"DualShock 4 Wireless Controller"]);
        assert([ctrl.productCategory isEqualToString:@"DualShock 4"]);

        // reset 清零
        vg.reset();
        assert(Near(ctrl.extendedGamepad.rightTrigger.value, 0.0f));
        assert(Near(ctrl.extendedGamepad.rightThumbstick.xAxis.value, 0.0f));
        assert(Near(ctrl.extendedGamepad.rightThumbstick.yAxis.value, 0.0f));

        vg.detach();
        assert(!vg.attached());
        assert(![GCController.controllers containsObject:ctrl]);

        [NSNotificationCenter.defaultCenter removeObserver:observer];
    }
    return 0;
}
