#include "Server.h"
#include "VirtualGamepad.h"

#include <arpa/inet.h>
#include <atomic>
#include <cassert>
#include <cstring>
#include <sys/socket.h>
#include <thread>
#include <unistd.h>

#import <Foundation/Foundation.h>

using namespace zzzbridge;

static bool WriteAll(int fd, const void* buf, size_t n)
{
    const char* p = static_cast<const char*>(buf);
    while (n) {
        const ssize_t k = send(fd, p, n, 0);
        if (k <= 0) return false;
        p += k;
        n -= static_cast<size_t>(k);
    }
    return true;
}

static bool ReadAll(int fd, void* buf, size_t n)
{
    char* p = static_cast<char*>(buf);
    while (n) {
        const ssize_t k = recv(fd, p, n, 0);
        if (k <= 0) return false;
        p += k;
        n -= static_cast<size_t>(k);
    }
    return true;
}

static NSDictionary* RoundTrip(int fd, NSDictionary* payload)
{
    NSData* body = [NSJSONSerialization dataWithJSONObject:payload options:0 error:nil];
    assert(body != nil);
    uint32_t len = htonl(static_cast<uint32_t>(body.length));
    assert(WriteAll(fd, &len, sizeof(len)));
    assert(WriteAll(fd, body.bytes, body.length));

    uint32_t rlen = 0;
    assert(ReadAll(fd, &rlen, sizeof(rlen)));
    rlen = ntohl(rlen);
    assert(rlen > 0 && rlen < 65536);
    NSMutableData* resp = [NSMutableData dataWithLength:rlen];
    assert(ReadAll(fd, resp.mutableBytes, resp.length));
    id obj = [NSJSONSerialization JSONObjectWithData:resp options:0 error:nil];
    assert([obj isKindOfClass:NSDictionary.class]);
    return static_cast<NSDictionary*>(obj);
}

int main()
{
    @autoreleasepool {
        GetVirtualGamepad().installHooks();
        assert(!GetVirtualGamepad().attached());

        int fds[2];
        assert(socketpair(AF_UNIX, SOCK_STREAM, 0, fds) == 0);

        NSString* token = @"test-token-1234";
        std::atomic<bool> done { false };

        // 服务端在后台线程处理 socket，主线程跑 RunLoop 执行主队列派发。
        std::thread server_thread([&] {
            @autoreleasepool {
                transport::HandleClient(fds[1], token);
            }
        });

        std::thread client_thread([&] {
            @autoreleasepool {
                NSDictionary* hello_resp = RoundTrip(fds[0], @{
                    @"op": @"hello",
                    @"protocol": @1,
                    @"token": token,
                });
                assert([hello_resp[@"ok"] isEqual:@YES]);
                assert([hello_resp[@"plugin"] isEqual:@"ZZZPlayCoverBridge"]);

                NSDictionary* ping_resp = RoundTrip(fds[0], @{ @"op": @"ping" });
                assert([ping_resp[@"ok"] isEqual:@YES]);

                // begin 不应自动挂载虚拟手柄，避免默认 PC 键鼠模式启动时触发手柄切换。
                assert([RoundTrip(fds[0], @{ @"op": @"begin" })[@"ok"] isEqual:@YES]);
                NSDictionary* status_before_pad = RoundTrip(fds[0], @{ @"op": @"status" });
                assert([status_before_pad[@"ok"] isEqual:@YES]);
                assert([status_before_pad[@"gamepad"][@"attached"] isEqual:@NO]);
                assert(status_before_pad[@"desktop"][@"input_system_ready"] != nil);

                // 显式发送手柄按键时再按需挂载虚拟手柄。
                assert([RoundTrip(fds[0], @{ @"op": @"gamepad_key", @"key": @"xbox_a", @"down": @YES })[@"ok"] isEqual:@YES]);

                NSDictionary* status = RoundTrip(fds[0], @{ @"op": @"status" });
                assert([status[@"ok"] isEqual:@YES]);
                assert([status[@"gamepad"][@"attached"] isEqual:@YES]);
                assert([status[@"gamepad"][@"button_a_pressed"] isEqual:@YES]);

                // 直接断开连接，验证服务端在主队列自动复位按键
                close(fds[0]);
            }
            done.store(true);
        });

        const NSDate* deadline = [NSDate dateWithTimeIntervalSinceNow:5.0];
        while (!done.load() && [deadline timeIntervalSinceNow] > 0) {
            [NSRunLoop.mainRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.01]];
        }
        client_thread.join();
        server_thread.join();

        // 泵一轮主队列以执行断连后的 reset 清理
        for (int i = 0; i < 20; ++i) {
            [NSRunLoop.mainRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.01]];
            if (!GetVirtualGamepad().state().hasAnyActiveInput()) break;
        }
        assert(!GetVirtualGamepad().state().hasAnyActiveInput());
    }
    return 0;
}
