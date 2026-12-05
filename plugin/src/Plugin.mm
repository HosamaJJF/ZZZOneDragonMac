#include "DesktopInput.h"
#include "Server.h"
#include "VirtualGamepad.h"

#include <cstdlib>

#import <Foundation/Foundation.h>
#import <UIKit/UIKit.h>
#import <os/log.h>

namespace
{

bool IsSupportedBundle(NSString* bundle_id)
{
    if (!bundle_id) return false;
    return [bundle_id isEqualToString:@"com.miHoYo.Nap"]
        || [bundle_id isEqualToString:@"com.HoYoverse.Nap"];
}

} // namespace

__attribute__((constructor)) static void ZZZPlayCoverBridgeLoad()
{
    @autoreleasepool {
        NSString* bundle_id = NSBundle.mainBundle.bundleIdentifier;
        const bool forced = std::getenv("ZZZ_BRIDGE_FORCE_LOAD") != nullptr;
        if (!forced && !IsSupportedBundle(bundle_id)) {
            return;
        }

        // 在游戏初始化前安装 GameController hook（按需挂载，避免启动时触发手柄模式覆盖键鼠布局），
        // 同时尽早启动 Unidesk PC 模式补丁与本地 RPC 服务。
        zzzbridge::GetVirtualGamepad().installHooks();
        zzzbridge::GetDesktopInput().start();
        zzzbridge::StartServer();

        dispatch_async(dispatch_get_main_queue(), ^{
            os_log_info(OS_LOG_DEFAULT,
                        "[ZZZPlayCoverBridge] loaded for %{public}@ (PC keyboard/mouse default, virtual gamepad on-demand)",
                        bundle_id ?: @"<unknown>");
        });
    }
}
