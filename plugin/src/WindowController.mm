#include "WindowController.h"

#include <algorithm>
#include <cmath>

#import <CoreGraphics/CoreGraphics.h>
#import <UIKit/UIKit.h>
#import <objc/message.h>
#import <objc/runtime.h>
#import <os/log.h>

namespace zzzbridge
{
namespace
{

template <typename Ret, typename... Args>
Ret SendMsg(id target, const char* selector_name, Args... args)
{
    SEL sel = sel_registerName(selector_name);
    return reinterpret_cast<Ret (*)(id, SEL, Args...)>(objc_msgSend)(target, sel, args...);
}

id SharedNSApplication()
{
    Class cls = NSClassFromString(@"NSApplication");
    if (!cls) return nil;
    SEL shared = sel_registerName("sharedApplication");
    if (![cls respondsToSelector:shared]) return nil;
    return reinterpret_cast<id (*)(id, SEL)>(objc_msgSend)(cls, shared);
}

id NativeAppActiveValue()
{
    id app = SharedNSApplication();
    if (!app || ![app respondsToSelector:sel_registerName("isActive")]) return NSNull.null;
    return @(SendMsg<BOOL>(app, "isActive"));
}

id FindPrimaryNSWindow()
{
    id app = SharedNSApplication();
    if (!app) return nil;

    if ([app respondsToSelector:sel_registerName("mainWindow")]) {
        id main_win = SendMsg<id>(app, "mainWindow");
        if (main_win && [main_win respondsToSelector:sel_registerName("contentView")]
            && SendMsg<id>(main_win, "contentView")) {
            return main_win;
        }
    }
    if ([app respondsToSelector:sel_registerName("keyWindow")]) {
        id key_win = SendMsg<id>(app, "keyWindow");
        if (key_win && [key_win respondsToSelector:sel_registerName("contentView")]
            && SendMsg<id>(key_win, "contentView")) {
            return key_win;
        }
    }
    if (![app respondsToSelector:sel_registerName("windows")]) return nil;
    NSArray* windows = SendMsg<NSArray*>(app, "windows");
    id best = nil;
    double best_area = -1.0;
    for (id win in windows) {
        if (![win respondsToSelector:sel_registerName("frame")]
            || ![win respondsToSelector:sel_registerName("contentView")]) {
            continue;
        }
        id content_view = SendMsg<id>(win, "contentView");
        if (!content_view) continue;
        const BOOL visible = [win respondsToSelector:sel_registerName("isVisible")]
            ? SendMsg<BOOL>(win, "isVisible")
            : YES;
        const CGRect frame = SendMsg<CGRect>(win, "frame");
        const double area = static_cast<double>(frame.size.width) * static_cast<double>(frame.size.height);
        if (area <= 1.0) continue;
        const double score = visible ? area + 1e9 : area;
        if (score > best_area) {
            best_area = score;
            best = win;
        }
    }
    return best;
}

UIWindowScene* FindPrimaryUIWindowScene()
{
    for (UIScene* scene in UIApplication.sharedApplication.connectedScenes) {
        if ([scene isKindOfClass:UIWindowScene.class]) {
            return static_cast<UIWindowScene*>(scene);
        }
    }
    return nil;
}

UIWindow* FindPrimaryUIWindow()
{
    UIWindowScene* scene = FindPrimaryUIWindowScene();
    if (!scene) return nil;
    for (UIWindow* win in scene.windows) {
        if (win.isKeyWindow) return win;
    }
    return scene.windows.firstObject;
}

struct NSWindowMetrics
{
    bool found = false;
    CGRect frame = CGRectZero;
    CGRect content_rect = CGRectZero;
    CGRect visible_screen = CGRectZero;
    double titlebar_height = 0.0;
    double scale_factor = 1.0;
};

NSWindowMetrics ReadNSWindowMetrics(id ns_window)
{
    NSWindowMetrics m {};
    if (!ns_window) return m;
    m.found = true;
    m.frame = SendMsg<CGRect>(ns_window, "frame");
    if ([ns_window respondsToSelector:sel_registerName("contentLayoutRect")]) {
        m.content_rect = SendMsg<CGRect>(ns_window, "contentLayoutRect");
    } else if ([ns_window respondsToSelector:sel_registerName("contentRectForFrameRect:")]) {
        m.content_rect = SendMsg<CGRect>(ns_window, "contentRectForFrameRect:", m.frame);
    } else {
        m.content_rect = CGRectMake(0, 0, m.frame.size.width, m.frame.size.height);
    }
    m.titlebar_height = std::max(0.0, static_cast<double>(m.frame.size.height - m.content_rect.size.height));
    if ([ns_window respondsToSelector:sel_registerName("backingScaleFactor")]) {
        const CGFloat scale = SendMsg<CGFloat>(ns_window, "backingScaleFactor");
        if (scale > 0.0) m.scale_factor = static_cast<double>(scale);
    }
    if ([ns_window respondsToSelector:sel_registerName("screen")]) {
        id screen = SendMsg<id>(ns_window, "screen");
        if (screen && [screen respondsToSelector:sel_registerName("visibleFrame")]) {
            m.visible_screen = SendMsg<CGRect>(screen, "visibleFrame");
        }
    }
    return m;
}

} // namespace

NSDictionary* WindowController::statusDictionary() const
{
    id ns_window = FindPrimaryNSWindow();
    const NSWindowMetrics m = ReadNSWindowMetrics(ns_window);
    UIWindow* ui_window = FindPrimaryUIWindow();
    const CGRect ui_bounds = ui_window ? ui_window.bounds : CGRectZero;
    const double ui_scale = ui_window && ui_window.screen ? ui_window.screen.scale : 0.0;
    const double ui_native_scale = ui_window && ui_window.screen ? ui_window.screen.nativeScale : 0.0;

    return @{
        @"window_found": @(m.found),
        @"ns_content_width": @(m.content_rect.size.width),
        @"ns_content_height": @(m.content_rect.size.height),
        @"ns_frame_width": @(m.frame.size.width),
        @"ns_frame_height": @(m.frame.size.height),
        @"titlebar_height": @(m.titlebar_height),
        @"backing_scale_factor": @(m.scale_factor),
        @"pixel_width": @(static_cast<int>(std::llround(m.content_rect.size.width * m.scale_factor))),
        @"pixel_height": @(static_cast<int>(std::llround(m.content_rect.size.height * m.scale_factor))),
        @"screen_visible_width": @(m.visible_screen.size.width),
        @"screen_visible_height": @(m.visible_screen.size.height),
        @"ui_width": @(ui_bounds.size.width),
        @"ui_height": @(ui_bounds.size.height),
        @"ui_scale": @(ui_scale),
        @"ui_native_scale": @(ui_native_scale),
        @"native_app_active": NativeAppActiveValue(),
        @"size_locked": @(size_locked_),
        @"aspect_locked": @(aspect_locked_),
    };
}

NSDictionary* WindowController::alignWindow(double target_width,
                                            double target_height,
                                            ResizeMode mode,
                                            bool lock_aspect,
                                            bool lock_size)
{
    id ns_window = FindPrimaryNSWindow();
    if (!ns_window) {
        return @{ @"ok": @NO, @"error": @"primary NSWindow not found" };
    }

    const NSWindowMetrics before = ReadNSWindowMetrics(ns_window);
    WindowSizeRequest req;
    req.target_width = target_width;
    req.target_height = target_height;
    req.scale_factor = before.scale_factor;
    req.mode = mode;
    if (before.visible_screen.size.width > 0.0 && before.visible_screen.size.height > 0.0) {
        req.max_content_width = static_cast<double>(before.visible_screen.size.width);
        req.max_content_height = std::max(64.0, static_cast<double>(before.visible_screen.size.height) - before.titlebar_height);
    }

    const auto computed = ComputeContentSize(req);
    if (!computed) {
        return @{ @"ok": @NO, @"error": @"invalid target window dimensions" };
    }

    const CGSize target_content = CGSizeMake(computed->logical_width, computed->logical_height);

    // 先放宽 min/max 约束，保证可从任意已锁定尺寸调整到目标尺寸。
    if ([ns_window respondsToSelector:sel_registerName("setContentMinSize:")]) {
        SendMsg<void>(ns_window, "setContentMinSize:", CGSizeMake(320.0, 180.0));
    }
    if ([ns_window respondsToSelector:sel_registerName("setContentMaxSize:")]) {
        SendMsg<void>(ns_window, "setContentMaxSize:", CGSizeMake(16384.0, 16384.0));
    }

    // 取消/应用宽高比锁定
    if (lock_aspect) {
        if ([ns_window respondsToSelector:sel_registerName("setContentAspectRatio:")]) {
            SendMsg<void>(ns_window, "setContentAspectRatio:", CGSizeMake(target_width, target_height));
        }
        aspect_locked_ = true;
    } else {
        if ([ns_window respondsToSelector:sel_registerName("setResizeIncrements:")]) {
            SendMsg<void>(ns_window, "setResizeIncrements:", CGSizeMake(1.0, 1.0));
        }
        aspect_locked_ = false;
    }

    // 保持左上角锚点不乱飘，调整内容区大小，让 Catalyst / PlayCover 走原生动态分辨率回调。
    if ([ns_window respondsToSelector:sel_registerName("setContentSize:")]) {
        const CGRect old_frame = SendMsg<CGRect>(ns_window, "frame");
        const CGFloat old_top = old_frame.origin.y + old_frame.size.height;
        SendMsg<void>(ns_window, "setContentSize:", target_content);
        CGRect new_frame = SendMsg<CGRect>(ns_window, "frame");
        new_frame.origin.y = old_top - new_frame.size.height;

        if (before.visible_screen.size.width > 0.0 && before.visible_screen.size.height > 0.0) {
            const CGRect vis = before.visible_screen;
            if (new_frame.origin.x < vis.origin.x) new_frame.origin.x = vis.origin.x;
            if (new_frame.origin.x + new_frame.size.width > vis.origin.x + vis.size.width) {
                new_frame.origin.x = std::max(vis.origin.x, vis.origin.x + vis.size.width - new_frame.size.width);
            }
            if (new_frame.origin.y < vis.origin.y) new_frame.origin.y = vis.origin.y;
            if (new_frame.origin.y + new_frame.size.height > vis.origin.y + vis.size.height) {
                new_frame.origin.y = std::max(vis.origin.y, vis.origin.y + vis.size.height - new_frame.size.height);
            }
        }
        if ([ns_window respondsToSelector:sel_registerName("setFrameOrigin:")]) {
            SendMsg<void>(ns_window, "setFrameOrigin:", new_frame.origin);
        }
    }

    if (lock_size) {
        if ([ns_window respondsToSelector:sel_registerName("setContentMinSize:")]) {
            SendMsg<void>(ns_window, "setContentMinSize:", target_content);
        }
        if ([ns_window respondsToSelector:sel_registerName("setContentMaxSize:")]) {
            SendMsg<void>(ns_window, "setContentMaxSize:", target_content);
        }
        size_locked_ = true;
    } else {
        size_locked_ = false;
    }

    os_log_info(OS_LOG_DEFAULT,
                "[ZZZPlayCoverBridge] aligned window content=%.0fx%.0f pt (scale=%.2f -> %dx%d px, clamped=%d, lock_size=%d)",
                computed->logical_width, computed->logical_height, before.scale_factor,
                computed->expected_pixel_width, computed->expected_pixel_height,
                computed->clamped ? 1 : 0, lock_size ? 1 : 0);

    return @{
        @"ok": @YES,
        @"mode": @(ResizeModeName(mode)),
        @"requested_width": @(target_width),
        @"requested_height": @(target_height),
        @"logical_width": @(computed->logical_width),
        @"logical_height": @(computed->logical_height),
        @"expected_pixel_width": @(computed->expected_pixel_width),
        @"expected_pixel_height": @(computed->expected_pixel_height),
        @"clamped": @(computed->clamped),
        @"window": statusDictionary(),
    };
}

bool WindowController::activateWindow()
{
    id app = SharedNSApplication();
    id ns_window = FindPrimaryNSWindow();
    if (app && [app respondsToSelector:sel_registerName("activateIgnoringOtherApps:")]) {
        SendMsg<void>(app, "activateIgnoringOtherApps:", YES);
    }
    if (ns_window && [ns_window respondsToSelector:sel_registerName("makeKeyAndOrderFront:")]) {
        SendMsg<void>(ns_window, "makeKeyAndOrderFront:", nil);
        return true;
    }
    return false;
}

WindowController& GetWindowController()
{
    static WindowController* instance = new WindowController;
    return *instance;
}

} // namespace zzzbridge
