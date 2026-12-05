#include "GamepadState.h"

#include <algorithm>
#include <cmath>
#include <string>

namespace zzzbridge
{
namespace
{

std::string Normalize(std::string_view input)
{
    std::string out;
    out.reserve(input.size());
    for (char ch : input) {
        if (ch >= 'A' && ch <= 'Z') out.push_back(static_cast<char>(ch - 'A' + 'a'));
        else if (ch == '-' || ch == ' ') out.push_back('_');
        else out.push_back(ch);
    }
    return out;
}

float ClampUnit(float v)
{
    if (!std::isfinite(v)) return 0.0f;
    return std::clamp(v, 0.0f, 1.0f);
}

float ClampAxis(float v)
{
    if (!std::isfinite(v)) return 0.0f;
    return std::clamp(v, -1.0f, 1.0f);
}

StickAxes ComputeEffectiveStick(const StickAxes& analog,
                                const std::array<bool, static_cast<size_t>(StickDirection::Count)>& dirs)
{
    const float dx = (dirs[static_cast<size_t>(StickDirection::Right)] ? 1.0f : 0.0f)
                   - (dirs[static_cast<size_t>(StickDirection::Left)] ? 1.0f : 0.0f);
    const float dy = (dirs[static_cast<size_t>(StickDirection::Up)] ? 1.0f : 0.0f)
                   - (dirs[static_cast<size_t>(StickDirection::Down)] ? 1.0f : 0.0f);
    if (dx != 0.0f || dy != 0.0f) {
        const float len = std::hypot(dx, dy);
        if (len > 1.0f) {
            return { dx / len, dy / len };
        }
        return { dx, dy };
    }
    return analog;
}

} // namespace

std::optional<GamepadProfile> ParseProfile(std::string_view name)
{
    const std::string n = Normalize(name);
    if (n == "xbox" || n == "x360" || n == "xbox_one") return GamepadProfile::Xbox;
    if (n == "ds4" || n == "ps4" || n == "ps5" || n == "dualshock" || n == "dualsense") return GamepadProfile::DS4;
    return std::nullopt;
}

const char* ProfileName(GamepadProfile profile)
{
    return profile == GamepadProfile::DS4 ? "ds4" : "xbox";
}

std::optional<Button> ParseButtonName(std::string_view name)
{
    const std::string n = Normalize(name);
    if (n == "a" || n == "xbox_a" || n == "ds4_cross" || n == "cross") return Button::A;
    if (n == "b" || n == "xbox_b" || n == "ds4_circle" || n == "circle") return Button::B;
    if (n == "x" || n == "xbox_x" || n == "ds4_square" || n == "square") return Button::X;
    if (n == "y" || n == "xbox_y" || n == "ds4_triangle" || n == "triangle") return Button::Y;
    if (n == "lb" || n == "l1" || n == "left_shoulder" || n == "xbox_lb" || n == "ds4_l1") return Button::LeftShoulder;
    if (n == "rb" || n == "r1" || n == "right_shoulder" || n == "xbox_rb" || n == "ds4_r1") return Button::RightShoulder;
    if (n == "l3" || n == "l_thumb" || n == "left_thumb" || n == "left_thumbstick_button"
        || n == "xbox_l_thumb" || n == "ds4_l_thumb") {
        return Button::LeftThumbstick;
    }
    if (n == "r3" || n == "r_thumb" || n == "right_thumb" || n == "right_thumbstick_button"
        || n == "xbox_r_thumb" || n == "ds4_r_thumb") {
        return Button::RightThumbstick;
    }
    if (n == "dpad_up" || n == "xbox_dpad_up" || n == "ds4_dpad_up") return Button::DpadUp;
    if (n == "dpad_down" || n == "xbox_dpad_down" || n == "ds4_dpad_down") return Button::DpadDown;
    if (n == "dpad_left" || n == "xbox_dpad_left" || n == "ds4_dpad_left") return Button::DpadLeft;
    if (n == "dpad_right" || n == "xbox_dpad_right" || n == "ds4_dpad_right") return Button::DpadRight;
    if (n == "menu" || n == "start" || n == "xbox_start" || n == "ds4_options") return Button::Menu;
    if (n == "options" || n == "back" || n == "view" || n == "share" || n == "touchpad"
        || n == "xbox_back" || n == "ds4_share" || n == "ds4_touchpad") {
        return Button::Options;
    }
    if (n == "home" || n == "guide" || n == "ps" || n == "xbox_guide" || n == "ds4_ps") return Button::Home;
    return std::nullopt;
}

std::optional<KeyTarget> ParseKeyName(std::string_view key)
{
    const std::string n = Normalize(key);
    if (const auto btn = ParseButtonName(n)) {
        return KeyTarget { KeyTargetKind::Button, *btn, StickDirection::Up };
    }
    if (n == "lt" || n == "l2" || n == "left_trigger" || n == "xbox_lt" || n == "ds4_l2") {
        return KeyTarget { KeyTargetKind::LeftTrigger, Button::A, StickDirection::Up };
    }
    if (n == "rt" || n == "r2" || n == "right_trigger" || n == "xbox_rt" || n == "ds4_r2") {
        return KeyTarget { KeyTargetKind::RightTrigger, Button::A, StickDirection::Up };
    }
    if (n == "ls_up" || n == "xbox_ls_up" || n == "ds4_ls_up") {
        return KeyTarget { KeyTargetKind::LeftStickDir, Button::A, StickDirection::Up };
    }
    if (n == "ls_down" || n == "xbox_ls_down" || n == "ds4_ls_down") {
        return KeyTarget { KeyTargetKind::LeftStickDir, Button::A, StickDirection::Down };
    }
    if (n == "ls_left" || n == "xbox_ls_left" || n == "ds4_ls_left") {
        return KeyTarget { KeyTargetKind::LeftStickDir, Button::A, StickDirection::Left };
    }
    if (n == "ls_right" || n == "xbox_ls_right" || n == "ds4_ls_right") {
        return KeyTarget { KeyTargetKind::LeftStickDir, Button::A, StickDirection::Right };
    }
    if (n == "rs_up" || n == "xbox_rs_up" || n == "ds4_rs_up") {
        return KeyTarget { KeyTargetKind::RightStickDir, Button::A, StickDirection::Up };
    }
    if (n == "rs_down" || n == "xbox_rs_down" || n == "ds4_rs_down") {
        return KeyTarget { KeyTargetKind::RightStickDir, Button::A, StickDirection::Down };
    }
    if (n == "rs_left" || n == "xbox_rs_left" || n == "ds4_rs_left") {
        return KeyTarget { KeyTargetKind::RightStickDir, Button::A, StickDirection::Left };
    }
    if (n == "rs_right" || n == "xbox_rs_right" || n == "ds4_rs_right") {
        return KeyTarget { KeyTargetKind::RightStickDir, Button::A, StickDirection::Right };
    }
    return std::nullopt;
}

bool GamepadState::setKey(std::string_view key, bool down)
{
    const auto target = ParseKeyName(key);
    if (!target) return false;

    switch (target->kind) {
    case KeyTargetKind::Button:
        buttons_[static_cast<size_t>(target->button)] = down ? 1.0f : 0.0f;
        return true;
    case KeyTargetKind::LeftTrigger:
        left_trigger_ = down ? 1.0f : 0.0f;
        return true;
    case KeyTargetKind::RightTrigger:
        right_trigger_ = down ? 1.0f : 0.0f;
        return true;
    case KeyTargetKind::LeftStickDir:
        left_dirs_[static_cast<size_t>(target->direction)] = down;
        return true;
    case KeyTargetKind::RightStickDir:
        right_dirs_[static_cast<size_t>(target->direction)] = down;
        return true;
    }
    return false;
}

void GamepadState::setButton(Button button, float value)
{
    buttons_[static_cast<size_t>(button)] = ClampUnit(value);
}

void GamepadState::setTrigger(StickSide side, float value)
{
    if (side == StickSide::Left) left_trigger_ = ClampUnit(value);
    else right_trigger_ = ClampUnit(value);
}

void GamepadState::setAnalogStick(StickSide side, float x, float y)
{
    const StickAxes clamped { ClampAxis(x), ClampAxis(y) };
    if (side == StickSide::Left) {
        left_analog_ = clamped;
        left_dirs_.fill(false);
    } else {
        right_analog_ = clamped;
        right_dirs_.fill(false);
    }
}

void GamepadState::reset()
{
    buttons_.fill(0.0f);
    left_trigger_ = 0.0f;
    right_trigger_ = 0.0f;
    left_analog_ = {};
    right_analog_ = {};
    left_dirs_.fill(false);
    right_dirs_.fill(false);
}

float GamepadState::buttonValue(Button button) const
{
    return buttons_[static_cast<size_t>(button)];
}

bool GamepadState::buttonPressed(Button button) const
{
    return buttonValue(button) > 0.0f;
}

StickAxes GamepadState::dpadAxes() const
{
    const float x = (buttonPressed(Button::DpadRight) ? 1.0f : 0.0f)
                  - (buttonPressed(Button::DpadLeft) ? 1.0f : 0.0f);
    const float y = (buttonPressed(Button::DpadUp) ? 1.0f : 0.0f)
                  - (buttonPressed(Button::DpadDown) ? 1.0f : 0.0f);
    return { x, y };
}

StickAxes GamepadState::effectiveStick(StickSide side) const
{
    return side == StickSide::Left
        ? ComputeEffectiveStick(left_analog_, left_dirs_)
        : ComputeEffectiveStick(right_analog_, right_dirs_);
}

bool GamepadState::hasAnyActiveInput() const
{
    for (float v : buttons_) {
        if (v > 0.0f) return true;
    }
    if (left_trigger_ > 0.0f || right_trigger_ > 0.0f) return true;
    const auto ls = effectiveStick(StickSide::Left);
    const auto rs = effectiveStick(StickSide::Right);
    return ls.x != 0.0f || ls.y != 0.0f || rs.x != 0.0f || rs.y != 0.0f;
}

} // namespace zzzbridge
