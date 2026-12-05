#include "GamepadState.h"

#include <cassert>
#include <cmath>

using namespace zzzbridge;

static bool Near(float a, float b)
{
    return std::fabs(a - b) < 1e-4f;
}

int main()
{
    // 1. Profile 解析
    assert(ParseProfile("xbox") == GamepadProfile::Xbox);
    assert(ParseProfile("DS4") == GamepadProfile::DS4);
    assert(!ParseProfile("switch"));

    // 2. 上游 Xbox / DS4 按键名兼容解析
    GamepadState state;
    assert(!state.hasAnyActiveInput());

    assert(state.setKey("xbox_a", true));
    assert(state.buttonPressed(Button::A));
    assert(Near(state.buttonValue(Button::A), 1.0f));
    assert(state.hasAnyActiveInput());

    assert(state.setKey("ds4_cross", false));
    assert(!state.buttonPressed(Button::A));

    assert(state.setKey("xbox_lt", true));
    assert(Near(state.leftTrigger(), 1.0f));
    assert(state.setKey("ds4_r2", true));
    assert(Near(state.rightTrigger(), 1.0f));

    // 3. 十字键合成
    assert(state.setKey("xbox_dpad_right", true));
    assert(state.setKey("xbox_dpad_up", true));
    auto dpad = state.dpadAxes();
    assert(Near(dpad.x, 1.0f) && Near(dpad.y, 1.0f));
    assert(state.setKey("xbox_dpad_up", false));
    dpad = state.dpadAxes();
    assert(Near(dpad.x, 1.0f) && Near(dpad.y, 0.0f));

    // 4. 摇杆方向叠加与归一化（如 W+D 斜向移动）
    assert(state.setKey("xbox_ls_up", true));
    assert(state.setKey("xbox_ls_right", true));
    auto ls = state.effectiveStick(StickSide::Left);
    const float inv_sqrt2 = 1.0f / std::sqrt(2.0f);
    assert(Near(ls.x, inv_sqrt2) && Near(ls.y, inv_sqrt2));

    assert(state.setKey("xbox_ls_up", false));
    ls = state.effectiveStick(StickSide::Left);
    assert(Near(ls.x, 1.0f) && Near(ls.y, 0.0f));

    // 5. 模拟右摇杆视角转向与限幅
    state.setAnalogStick(StickSide::Right, 1.5f, -0.5f);
    auto rs = state.effectiveStick(StickSide::Right);
    assert(Near(rs.x, 1.0f) && Near(rs.y, -0.5f));

    // 6. 非法键名返回 false
    assert(!state.setKey("unknown_button", true));

    // 7. 复位清空全部状态
    state.reset();
    assert(!state.hasAnyActiveInput());
    assert(Near(state.leftTrigger(), 0.0f));
    assert(Near(state.rightTrigger(), 0.0f));
    ls = state.effectiveStick(StickSide::Left);
    rs = state.effectiveStick(StickSide::Right);
    assert(Near(ls.x, 0.0f) && Near(ls.y, 0.0f));
    assert(Near(rs.x, 0.0f) && Near(rs.y, 0.0f));

    return 0;
}
