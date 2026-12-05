#include "KeyMapping.h"

#include <cassert>
#include <cmath>
#include <iostream>

int main()
{
    using namespace zzzbridge;

    // 常用键盘按键映射
    {
        auto k = ParseDesktopInputName("W");
        assert(k.has_value() && !k->is_mouse && k->code == 119);

        auto f = ParseDesktopInputName("f");
        assert(f.has_value() && !f->is_mouse && f->code == 102);

        auto esc = ParseDesktopInputName("esc");
        assert(esc.has_value() && !esc->is_mouse && esc->code == 27);

        auto shift = ParseDesktopInputName("l_shift");
        assert(shift.has_value() && !shift->is_mouse && shift->code == 304);

        auto alt = ParseDesktopInputName("left-alt");
        assert(alt.has_value() && !alt->is_mouse && alt->code == 308);

        auto space = ParseDesktopInputName("spacebar");
        assert(space.has_value() && !space->is_mouse && space->code == 32);

        auto f2 = ParseDesktopInputName("F2");
        assert(f2.has_value() && !f2->is_mouse && f2->code == 283);
    }

    // 鼠标按键映射
    {
        auto lmb = ParseDesktopInputName("mouse_left");
        assert(lmb.has_value() && lmb->is_mouse && lmb->code == 0);

        auto rmb = ParseDesktopInputName("mouse_right");
        assert(rmb.has_value() && rmb->is_mouse && rmb->code == 1);

        auto mmb = ParseDesktopInputName("mouse_middle");
        assert(mmb.has_value() && mmb->is_mouse && mmb->code == 2);

        assert(!ParseDesktopInputName("unknown_key").has_value());
    }

    // 左上角归一化坐标 -> Unity 左下角像素坐标
    {
        auto [x0, y0] = NormalizedTopLeftToUnityPixels(0.0, 0.0, 1920, 1080);
        assert(std::fabs(x0 - 0.0f) < 1e-4f);
        assert(std::fabs(y0 - 1080.0f) < 1e-4f);

        auto [x1, y1] = NormalizedTopLeftToUnityPixels(1.0, 1.0, 1920, 1080);
        assert(std::fabs(x1 - 1920.0f) < 1e-4f);
        assert(std::fabs(y1 - 0.0f) < 1e-4f);

        auto [xc, yc] = NormalizedTopLeftToUnityPixels(0.5, 0.25, 2000, 1000);
        assert(std::fabs(xc - 1000.0f) < 1e-4f);
        assert(std::fabs(yc - 750.0f) < 1e-4f);

        // 越界裁剪
        auto [clamped_x, clamped_y] = NormalizedTopLeftToUnityPixels(-0.5, 1.5, 1920, 1080);
        assert(std::fabs(clamped_x - 0.0f) < 1e-4f);
        assert(std::fabs(clamped_y - 0.0f) < 1e-4f);
    }

    std::cout << "key_mapping_test passed\n";
    return 0;
}
