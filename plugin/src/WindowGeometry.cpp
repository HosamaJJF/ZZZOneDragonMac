#include "WindowGeometry.h"

#include <algorithm>
#include <cmath>
#include <string>

namespace zzzbridge
{

std::optional<ResizeMode> ParseResizeMode(std::string_view mode)
{
    std::string lower;
    lower.reserve(mode.size());
    for (char ch : mode) {
        lower.push_back(ch >= 'A' && ch <= 'Z' ? static_cast<char>(ch - 'A' + 'a') : ch);
    }
    if (lower == "physical" || lower == "pixels" || lower == "pixel") return ResizeMode::PhysicalPixels;
    if (lower == "logical" || lower == "points" || lower == "point") return ResizeMode::LogicalPoints;
    return std::nullopt;
}

const char* ResizeModeName(ResizeMode mode)
{
    return mode == ResizeMode::LogicalPoints ? "logical" : "physical";
}

std::optional<ComputedContentSize> ComputeContentSize(const WindowSizeRequest& request)
{
    if (!std::isfinite(request.target_width) || !std::isfinite(request.target_height)
        || !std::isfinite(request.scale_factor) || request.target_width < 64.0
        || request.target_height < 64.0 || request.scale_factor <= 0.0) {
        return std::nullopt;
    }

    const double divisor = request.mode == ResizeMode::PhysicalPixels ? request.scale_factor : 1.0;
    double logical_w = request.target_width / divisor;
    double logical_h = request.target_height / divisor;
    bool clamped = false;

    if (request.max_content_width > 0.0 && request.max_content_height > 0.0) {
        if (!std::isfinite(request.max_content_width) || !std::isfinite(request.max_content_height)) {
            return std::nullopt;
        }
        const double ratio = std::min(request.max_content_width / logical_w,
                                      request.max_content_height / logical_h);
        if (ratio < 1.0) {
            logical_w *= ratio;
            logical_h *= ratio;
            clamped = true;
        }
    }

    // 保留整数逻辑点（避免 Catalyst 子像素偏移造成标题栏或底部黑边），
    // 同时在裁剪场景下保证不超过屏幕可用范围。
    double rounded_w = clamped ? std::floor(logical_w) : std::round(logical_w);
    double rounded_h = clamped ? std::floor(logical_h) : std::round(logical_h);
    if (rounded_w < 64.0 || rounded_h < 64.0) {
        return std::nullopt;
    }

    ComputedContentSize result;
    result.logical_width = rounded_w;
    result.logical_height = rounded_h;
    result.expected_pixel_width = static_cast<int>(std::llround(rounded_w * request.scale_factor));
    result.expected_pixel_height = static_cast<int>(std::llround(rounded_h * request.scale_factor));
    result.clamped = clamped;
    return result;
}

} // namespace zzzbridge
