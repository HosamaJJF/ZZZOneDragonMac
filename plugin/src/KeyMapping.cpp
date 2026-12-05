#include "KeyMapping.h"

#include <algorithm>
#include <cctype>
#include <string>
#include <unordered_map>

namespace zzzbridge
{
namespace
{

std::string NormalizeKeyName(std::string_view raw)
{
    std::string out;
    out.reserve(raw.size());
    for (unsigned char ch : raw) {
        if (std::isspace(ch)) continue;
        if (ch == '-') {
            out.push_back('_');
        } else {
            out.push_back(static_cast<char>(std::tolower(ch)));
        }
    }
    return out;
}

// 数值与 UnityEngine.KeyCode（及 third_party/unideskinput/src/input/keycode.h）严格一致。
const std::unordered_map<std::string, MouseOrKey>& KeyTable()
{
    static const std::unordered_map<std::string, MouseOrKey> table = {
        // 鼠标按键
        { "mouse_left", { true, 0 } },
        { "left_mouse", { true, 0 } },
        { "mouse0", { true, 0 } },
        { "lmb", { true, 0 } },
        { "mouse_right", { true, 1 } },
        { "right_mouse", { true, 1 } },
        { "mouse1", { true, 1 } },
        { "rmb", { true, 1 } },
        { "mouse_middle", { true, 2 } },
        { "middle_mouse", { true, 2 } },
        { "mouse2", { true, 2 } },
        { "mmb", { true, 2 } },
        { "mouse_x1", { true, 3 } },
        { "mouse3", { true, 3 } },
        { "mouse_x2", { true, 4 } },
        { "mouse4", { true, 4 } },

        // 控制与常用功能键
        { "backspace", { false, 8 } },
        { "tab", { false, 9 } },
        { "enter", { false, 13 } },
        { "return", { false, 13 } },
        { "esc", { false, 27 } },
        { "escape", { false, 27 } },
        { "space", { false, 32 } },
        { "spacebar", { false, 32 } },
        { "delete", { false, 127 } },
        { "del", { false, 127 } },

        // 符号键
        { "quote", { false, 39 } },
        { "comma", { false, 44 } },
        { "minus", { false, 45 } },
        { "period", { false, 46 } },
        { "slash", { false, 47 } },
        { "semicolon", { false, 59 } },
        { "equals", { false, 61 } },
        { "equal", { false, 61 } },
        { "left_bracket", { false, 91 } },
        { "backslash", { false, 92 } },
        { "right_bracket", { false, 93 } },
        { "backquote", { false, 96 } },
        { "grave", { false, 96 } },
        { "`", { false, 96 } },
        { "~", { false, 96 } },

        // 数字键
        { "0", { false, 48 } },
        { "1", { false, 49 } },
        { "2", { false, 50 } },
        { "3", { false, 51 } },
        { "4", { false, 52 } },
        { "5", { false, 53 } },
        { "6", { false, 54 } },
        { "7", { false, 55 } },
        { "8", { false, 56 } },
        { "9", { false, 57 } },

        // 字母键
        { "a", { false, 97 } },
        { "b", { false, 98 } },
        { "c", { false, 99 } },
        { "d", { false, 100 } },
        { "e", { false, 101 } },
        { "f", { false, 102 } },
        { "g", { false, 103 } },
        { "h", { false, 104 } },
        { "i", { false, 105 } },
        { "j", { false, 106 } },
        { "k", { false, 107 } },
        { "l", { false, 108 } },
        { "m", { false, 109 } },
        { "n", { false, 110 } },
        { "o", { false, 111 } },
        { "p", { false, 112 } },
        { "q", { false, 113 } },
        { "r", { false, 114 } },
        { "s", { false, 115 } },
        { "t", { false, 116 } },
        { "u", { false, 117 } },
        { "v", { false, 118 } },
        { "w", { false, 119 } },
        { "x", { false, 120 } },
        { "y", { false, 121 } },
        { "z", { false, 122 } },

        // 方向键与导航键
        { "up", { false, 273 } },
        { "up_arrow", { false, 273 } },
        { "down", { false, 274 } },
        { "down_arrow", { false, 274 } },
        { "right", { false, 275 } },
        { "right_arrow", { false, 275 } },
        { "left", { false, 276 } },
        { "left_arrow", { false, 276 } },
        { "insert", { false, 277 } },
        { "home", { false, 278 } },
        { "end", { false, 279 } },
        { "page_up", { false, 280 } },
        { "pageup", { false, 280 } },
        { "page_down", { false, 281 } },
        { "pagedown", { false, 281 } },

        // 功能键 F1-F12
        { "f1", { false, 282 } },
        { "f2", { false, 283 } },
        { "f3", { false, 284 } },
        { "f4", { false, 285 } },
        { "f5", { false, 286 } },
        { "f6", { false, 287 } },
        { "f7", { false, 288 } },
        { "f8", { false, 289 } },
        { "f9", { false, 290 } },
        { "f10", { false, 291 } },
        { "f11", { false, 292 } },
        { "f12", { false, 293 } },

        // 修饰键
        { "caps_lock", { false, 301 } },
        { "capslock", { false, 301 } },
        { "shift", { false, 304 } },
        { "l_shift", { false, 304 } },
        { "left_shift", { false, 304 } },
        { "shift_l", { false, 304 } },
        { "r_shift", { false, 303 } },
        { "right_shift", { false, 303 } },
        { "shift_r", { false, 303 } },
        { "ctrl", { false, 306 } },
        { "control", { false, 306 } },
        { "l_ctrl", { false, 306 } },
        { "left_ctrl", { false, 306 } },
        { "left_control", { false, 306 } },
        { "ctrl_l", { false, 306 } },
        { "r_ctrl", { false, 305 } },
        { "right_ctrl", { false, 305 } },
        { "right_control", { false, 305 } },
        { "ctrl_r", { false, 305 } },
        { "alt", { false, 308 } },
        { "l_alt", { false, 308 } },
        { "left_alt", { false, 308 } },
        { "alt_l", { false, 308 } },
        { "option", { false, 308 } },
        { "r_alt", { false, 307 } },
        { "right_alt", { false, 307 } },
        { "alt_r", { false, 307 } },
        { "cmd", { false, 310 } },
        { "command", { false, 310 } },
        { "l_cmd", { false, 310 } },
        { "left_command", { false, 310 } },
        { "r_cmd", { false, 309 } },
        { "right_command", { false, 309 } },
    };
    return table;
}

} // namespace

std::optional<MouseOrKey> ParseDesktopInputName(std::string_view raw_name)
{
    const std::string key = NormalizeKeyName(raw_name);
    if (key.empty()) return std::nullopt;
    const auto& table = KeyTable();
    const auto it = table.find(key);
    if (it == table.end()) return std::nullopt;
    return it->second;
}

std::pair<float, float> NormalizedTopLeftToUnityPixels(
    double nx, double ny, int render_width, int render_height)
{
    const double cx = std::clamp(nx, 0.0, 1.0);
    const double cy = std::clamp(ny, 0.0, 1.0);
    const float ux = static_cast<float>(cx * static_cast<double>(std::max(0, render_width)));
    const float uy = static_cast<float>((1.0 - cy) * static_cast<double>(std::max(0, render_height)));
    return { ux, uy };
}

} // namespace zzzbridge
