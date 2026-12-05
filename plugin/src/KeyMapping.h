#pragma once

#include <optional>
#include <string_view>
#include <utility>

namespace zzzbridge
{

struct MouseOrKey
{
    bool is_mouse = false;
    int code = 0; // Unity KeyCode when !is_mouse; button index (0..4) when is_mouse
};

// 将 ZZZ-OneDragon / 通用键名解析为 Unity KeyCode 或鼠标按键索引（0=左键, 1=右键, 2=中键）。
std::optional<MouseOrKey> ParseDesktopInputName(std::string_view raw_name);

// 将左上角原点归一化坐标 (nx, ny) ∈ [0, 1] 转换为 Unity 左下角原点渲染像素坐标。
std::pair<float, float> NormalizedTopLeftToUnityPixels(
    double nx, double ny, int render_width, int render_height);

} // namespace zzzbridge
