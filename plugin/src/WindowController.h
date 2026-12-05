#pragma once

#include "WindowGeometry.h"

#import <Foundation/Foundation.h>

namespace zzzbridge
{

class WindowController
{
public:
    WindowController() = default;

    NSDictionary* statusDictionary() const;
    NSDictionary* alignWindow(double target_width,
                              double target_height,
                              ResizeMode mode,
                              bool lock_aspect,
                              bool lock_size);
    bool activateWindow();

private:
    bool size_locked_ = false;
    bool aspect_locked_ = false;
};

WindowController& GetWindowController();

} // namespace zzzbridge
