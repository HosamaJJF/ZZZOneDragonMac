#include "WindowGeometry.h"

#include <cassert>
#include <cmath>

using namespace zzzbridge;

int main()
{
    assert(ParseResizeMode("physical") == ResizeMode::PhysicalPixels);
    assert(ParseResizeMode("LOGICAL") == ResizeMode::LogicalPoints);
    assert(!ParseResizeMode("other"));

    // 1. Retina 2x 屏幕对齐 1920x1080 物理像素 -> 960x540 逻辑点（14寸 MacBook 完全放得下）
    {
        WindowSizeRequest req;
        req.target_width = 1920.0;
        req.target_height = 1080.0;
        req.scale_factor = 2.0;
        req.max_content_width = 1512.0;
        req.max_content_height = 900.0;
        req.mode = ResizeMode::PhysicalPixels;

        const auto res = ComputeContentSize(req);
        assert(res.has_value());
        assert(res->logical_width == 960.0);
        assert(res->logical_height == 540.0);
        assert(res->expected_pixel_width == 1920);
        assert(res->expected_pixel_height == 1080);
        assert(!res->clamped);
    }

    // 2. 非 Retina 1x 外接小屏（可用内容区 1440x820）请求 1920x1080 物理像素 -> 按 16:9 等比缩小且不越界
    {
        WindowSizeRequest req;
        req.target_width = 1920.0;
        req.target_height = 1080.0;
        req.scale_factor = 1.0;
        req.max_content_width = 1440.0;
        req.max_content_height = 820.0;
        req.mode = ResizeMode::PhysicalPixels;

        const auto res = ComputeContentSize(req);
        assert(res.has_value());
        assert(res->clamped);
        assert(res->logical_width == 1440.0);
        assert(res->logical_height == 810.0);
        assert(res->expected_pixel_width == 1440);
        assert(res->expected_pixel_height == 810);
    }

    // 3. LogicalPoints 模式（直接按逻辑点，不除以 scale_factor）
    {
        WindowSizeRequest req;
        req.target_width = 1280.0;
        req.target_height = 720.0;
        req.scale_factor = 2.0;
        req.max_content_width = 1512.0;
        req.max_content_height = 900.0;
        req.mode = ResizeMode::LogicalPoints;

        const auto res = ComputeContentSize(req);
        assert(res.has_value());
        assert(!res->clamped);
        assert(res->logical_width == 1280.0);
        assert(res->logical_height == 720.0);
        assert(res->expected_pixel_width == 2560);
        assert(res->expected_pixel_height == 1440);
    }

    // 4. 非法参数拒绝
    {
        WindowSizeRequest bad;
        bad.target_width = 10.0;
        assert(!ComputeContentSize(bad).has_value());
        bad.target_width = 1920.0;
        bad.scale_factor = 0.0;
        assert(!ComputeContentSize(bad).has_value());
    }

    return 0;
}
