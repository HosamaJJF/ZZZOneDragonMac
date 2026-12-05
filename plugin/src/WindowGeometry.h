#pragma once

#include <optional>
#include <string_view>

namespace zzzbridge
{

enum class ResizeMode
{
    PhysicalPixels,
    LogicalPoints,
};

struct WindowSizeRequest
{
    double target_width = 1920.0;
    double target_height = 1080.0;
    double scale_factor = 2.0;
    double max_content_width = 0.0;   // <= 0 表示不做屏幕可见区裁剪
    double max_content_height = 0.0;
    ResizeMode mode = ResizeMode::PhysicalPixels;
};

struct ComputedContentSize
{
    double logical_width = 0.0;
    double logical_height = 0.0;
    int expected_pixel_width = 0;
    int expected_pixel_height = 0;
    bool clamped = false;
};

std::optional<ResizeMode> ParseResizeMode(std::string_view mode);
const char* ResizeModeName(ResizeMode mode);
std::optional<ComputedContentSize> ComputeContentSize(const WindowSizeRequest& request);

} // namespace zzzbridge
