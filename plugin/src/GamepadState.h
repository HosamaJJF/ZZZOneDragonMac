#pragma once

#include <array>
#include <cstddef>
#include <optional>
#include <string_view>

namespace zzzbridge
{

enum class GamepadProfile
{
    Xbox,
    DS4,
};

enum class Button : size_t
{
    A = 0,
    B,
    X,
    Y,
    LeftShoulder,
    RightShoulder,
    LeftThumbstick,
    RightThumbstick,
    DpadUp,
    DpadDown,
    DpadLeft,
    DpadRight,
    Menu,
    Options,
    Home,
    Count,
};

enum class StickSide
{
    Left,
    Right,
};

enum class StickDirection : size_t
{
    Up = 0,
    Down,
    Left,
    Right,
    Count,
};

enum class KeyTargetKind
{
    Button,
    LeftTrigger,
    RightTrigger,
    LeftStickDir,
    RightStickDir,
};

struct KeyTarget
{
    KeyTargetKind kind;
    Button button = Button::A;
    StickDirection direction = StickDirection::Up;
};

struct StickAxes
{
    float x = 0.0f;
    float y = 0.0f;
};

std::optional<GamepadProfile> ParseProfile(std::string_view name);
const char* ProfileName(GamepadProfile profile);
std::optional<Button> ParseButtonName(std::string_view name);
std::optional<KeyTarget> ParseKeyName(std::string_view key);

class GamepadState
{
public:
    GamepadState() = default;

    bool setKey(std::string_view key, bool down);
    void setButton(Button button, float value);
    void setTrigger(StickSide side, float value);
    void setAnalogStick(StickSide side, float x, float y);
    void reset();

    float buttonValue(Button button) const;
    bool buttonPressed(Button button) const;
    float leftTrigger() const { return left_trigger_; }
    float rightTrigger() const { return right_trigger_; }
    StickAxes dpadAxes() const;
    StickAxes effectiveStick(StickSide side) const;
    bool hasAnyActiveInput() const;

private:
    std::array<float, static_cast<size_t>(Button::Count)> buttons_ {};
    float left_trigger_ = 0.0f;
    float right_trigger_ = 0.0f;
    StickAxes left_analog_ {};
    StickAxes right_analog_ {};
    std::array<bool, static_cast<size_t>(StickDirection::Count)> left_dirs_ {};
    std::array<bool, static_cast<size_t>(StickDirection::Count)> right_dirs_ {};
};

} // namespace zzzbridge
