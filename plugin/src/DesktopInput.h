#pragma once

#include <string>

#import <Foundation/Foundation.h>

namespace zzzbridge
{

class DesktopInput
{
public:
    // 启动后台线程连接 Unity IL2CPP、启用绝区零 PC 键鼠 UI 与 InputSystem/Legacy 钩子。
    void start();

    bool isReady() const;
    void setAutomationActive(bool active);
    void resetAll();

    // 以下注入接口均假定在游戏主线程（由 Server::MainCommand 调度）调用。
    bool setKey(const std::string& key_name, bool down, std::string* error_out = nullptr);
    bool setMousePositionNormalized(double nx, double ny, std::string* error_out = nullptr);
    bool setMouseButton(int button, bool down, bool has_pos, double nx, double ny, std::string* error_out = nullptr);
    bool moveMouseDelta(double dx, double dy, std::string* error_out = nullptr);
    bool scrollMouse(double dx, double dy, bool has_pos, double nx, double ny, std::string* error_out = nullptr);

    NSDictionary* statusDictionary() const;

private:
    bool started_ = false;
};

DesktopInput& GetDesktopInput();

} // namespace zzzbridge
