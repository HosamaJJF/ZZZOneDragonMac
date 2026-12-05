#pragma once

#include "GamepadState.h"

#import <Foundation/Foundation.h>

namespace zzzbridge
{

class VirtualGamepad
{
public:
    VirtualGamepad();
    ~VirtualGamepad();

    VirtualGamepad(const VirtualGamepad&) = delete;
    VirtualGamepad& operator=(const VirtualGamepad&) = delete;

    void installHooks();
    bool attach(GamepadProfile profile = GamepadProfile::Xbox);
    void detach();
    bool setProfile(GamepadProfile profile);
    void reconnect();

    bool setKey(std::string_view key, bool down);
    void setButton(Button button, float value);
    void setTrigger(StickSide side, float value);
    void setStick(StickSide side, float x, float y);
    void reset();

    bool attached() const;
    GamepadProfile profile() const;
    const GamepadState& state() const { return state_; }
    uint64_t updateCount() const { return update_count_; }
    NSDictionary* statusDictionary() const;

    // 供测试与内部验证读取底层 GCController
    id rawController() const;

private:
    void syncToController(const GamepadState& previous);

    GamepadProfile profile_ = GamepadProfile::Xbox;
    GamepadState state_;
    bool attached_ = false;
    uint64_t update_count_ = 0;
};

VirtualGamepad& GetVirtualGamepad();

} // namespace zzzbridge
