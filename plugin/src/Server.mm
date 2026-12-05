#include "Server.h"

#include "DesktopInput.h"
#include "GamepadState.h"
#include "VirtualGamepad.h"
#include "WindowController.h"
#include "WindowGeometry.h"

#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cmath>
#include <cstring>
#include <memory>
#include <netinet/in.h>
#include <stdexcept>
#include <string>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

#import <os/log.h>

namespace zzzbridge
{
namespace
{

constexpr uint32_t kMaxMessage = 64 * 1024;
constexpr int kLeaseSeconds = 5;
std::atomic<bool> g_session_claimed { false };
std::atomic<bool> g_automation_active { false };

class Socket
{
public:
    explicit Socket(int fd) : fd_(fd) {}
    ~Socket() { if (fd_ >= 0) close(fd_); }
    Socket(const Socket&) = delete;
    Socket& operator=(const Socket&) = delete;
    int get() const { return fd_; }
private:
    int fd_;
};

using Deadline = std::chrono::steady_clock::time_point;

bool Transfer(int fd, void* bytes, size_t count, bool writing, Deadline deadline)
{
    char* cursor = static_cast<char*>(bytes);
    while (count) {
        const auto remaining = std::chrono::duration_cast<std::chrono::microseconds>(
            deadline - std::chrono::steady_clock::now());
        if (remaining.count() <= 0) return false;
        const timeval timeout {
            static_cast<time_t>(remaining.count() / 1000000),
            static_cast<suseconds_t>(remaining.count() % 1000000),
        };
        if (setsockopt(fd, SOL_SOCKET, writing ? SO_SNDTIMEO : SO_RCVTIMEO, &timeout, sizeof(timeout))) {
            return false;
        }
        const ssize_t done = writing ? send(fd, cursor, count, 0) : recv(fd, cursor, count, 0);
        if (done < 0 && errno == EINTR) continue;
        if (done <= 0) return false;
        cursor += done;
        count -= static_cast<size_t>(done);
    }
    return true;
}

NSDictionary* Receive(int fd)
{
    uint32_t length = 0;
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(kLeaseSeconds);
    if (!Transfer(fd, &length, sizeof(length), false, deadline)) return nil;
    length = ntohl(length);
    if (!length || length > kMaxMessage) return nil;
    NSMutableData* data = [NSMutableData dataWithLength:length];
    if (!Transfer(fd, data.mutableBytes, data.length, false, deadline)) return nil;
    id result = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
    return [result isKindOfClass:NSDictionary.class] ? result : nil;
}

bool Reply(int fd, NSDictionary* response)
{
    NSData* data = [NSJSONSerialization dataWithJSONObject:response options:0 error:nil];
    if (!data || data.length > kMaxMessage) return false;
    uint32_t length = htonl(static_cast<uint32_t>(data.length));
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(kLeaseSeconds);
    return Transfer(fd, &length, sizeof(length), true, deadline)
        && Transfer(fd, const_cast<void*>(data.bytes), data.length, true, deadline);
}

NSDictionary* Error(const std::string& message)
{
    return @{
        @"ok": @NO,
        @"error": [NSString stringWithUTF8String:message.c_str()] ?: @"bridge error",
    };
}

double RequireNumber(NSDictionary* request, NSString* name, double min_val, double max_val)
{
    id item = request[name];
    if (![item isKindOfClass:NSNumber.class]
        || CFGetTypeID((__bridge CFTypeRef)item) == CFBooleanGetTypeID()) {
        throw std::invalid_argument(std::string("numeric field required: ") + name.UTF8String);
    }
    const double val = [item doubleValue];
    if (!std::isfinite(val) || val < min_val || val > max_val) {
        throw std::invalid_argument(std::string("numeric field out of range: ") + name.UTF8String);
    }
    return val;
}

bool RequireBool(NSDictionary* request, NSString* name)
{
    id item = request[name];
    if (!item || CFGetTypeID((__bridge CFTypeRef)item) != CFBooleanGetTypeID()) {
        throw std::invalid_argument(std::string("boolean field required: ") + name.UTF8String);
    }
    return [item boolValue];
}

bool OptionalBool(NSDictionary* request, NSString* name, bool fallback)
{
    id item = request[name];
    if (!item || item == NSNull.null) return fallback;
    if (CFGetTypeID((__bridge CFTypeRef)item) != CFBooleanGetTypeID()) {
        throw std::invalid_argument(std::string("boolean field required: ") + name.UTF8String);
    }
    return [item boolValue];
}

bool OptionalNumber(NSDictionary* request, NSString* name, double min_val, double max_val, double* out)
{
    id item = request[name];
    if (!item || item == NSNull.null) return false;
    *out = RequireNumber(request, name, min_val, max_val);
    return true;
}

std::string RequireString(NSDictionary* request, NSString* name)
{
    id item = request[name];
    if (![item isKindOfClass:NSString.class]) {
        throw std::invalid_argument(std::string("string field required: ") + name.UTF8String);
    }
    return std::string([static_cast<NSString*>(item) UTF8String]);
}

NSDictionary* MainCommand(NSDictionary* request)
{
    if ([NSThread isMainThread]) {
        return transport::ExecuteCommand(request);
    }
    struct Pending
    {
        std::atomic<bool> cancelled { false };
        dispatch_semaphore_t completed = dispatch_semaphore_create(0);
        NSDictionary* response = nil;
    };
    auto pending = std::make_shared<Pending>();
    dispatch_async(dispatch_get_main_queue(), ^{
        if (!pending->cancelled.load()) pending->response = transport::ExecuteCommand(request);
        dispatch_semaphore_signal(pending->completed);
    });
    if (dispatch_semaphore_wait(pending->completed, dispatch_time(DISPATCH_TIME_NOW, 3 * NSEC_PER_SEC))) {
        pending->cancelled.store(true);
        return @{ @"ok": @NO, @"error": @"game main thread did not respond" };
    }
    return pending->response;
}

NSString* NewToken()
{
    std::array<uint8_t, 32> bytes {};
    arc4random_buf(bytes.data(), bytes.size());
    NSMutableString* token = [NSMutableString stringWithCapacity:64];
    for (uint8_t b : bytes) [token appendFormat:@"%02x", b];
    return token;
}

bool WriteEndpoint(uint16_t port, NSString* token)
{
    NSURL* cache = [NSFileManager.defaultManager URLsForDirectory:NSCachesDirectory
                                                        inDomains:NSUserDomainMask].firstObject;
    if (!cache) return false;
    NSURL* directory = [cache URLByAppendingPathComponent:@"ZZZPlayCoverBridge" isDirectory:YES];
    NSError* error = nil;
    if (![NSFileManager.defaultManager createDirectoryAtURL:directory
                                withIntermediateDirectories:YES
                                                 attributes:@{ NSFilePosixPermissions: @0700 }
                                                      error:&error]) {
        return false;
    }
    chmod(directory.fileSystemRepresentation, 0700);
    NSURL* file = [directory URLByAppendingPathComponent:@"endpoint.json"];
    NSDictionary* endpoint = @{
        @"protocol": @1,
        @"plugin": @"ZZZPlayCoverBridge",
        @"version": @"0.1.0",
        @"host": @"127.0.0.1",
        @"port": @(port),
        @"pid": @(getpid()),
        @"bundle_id": NSBundle.mainBundle.bundleIdentifier ?: @"",
        @"token": token,
    };
    NSData* data = [NSJSONSerialization dataWithJSONObject:endpoint options:0 error:&error];
    if (!data || ![data writeToURL:file options:NSDataWritingAtomic error:&error]) return false;
    if (chmod(file.fileSystemRepresentation, 0600)) return false;
    os_log_info(OS_LOG_DEFAULT, "[ZZZPlayCoverBridge] endpoint descriptor: %{public}@", file.path);
    return true;
}

} // namespace

NSDictionary* transport::ExecuteCommand(NSDictionary* request)
{
    try {
        const std::string op = RequireString(request, @"op");
        auto& gamepad = GetVirtualGamepad();
        auto& window = GetWindowController();
        auto& desktop = GetDesktopInput();

        if (op == "status") {
            return @{
                @"ok": @YES,
                @"protocol": @1,
                @"plugin": @"ZZZPlayCoverBridge",
                @"version": @"0.2.0",
                @"pid": @(getpid()),
                @"bundle_id": NSBundle.mainBundle.bundleIdentifier ?: @"",
                @"automation": @(g_automation_active.load()),
                @"gamepad": gamepad.statusDictionary(),
                @"window": window.statusDictionary(),
                @"desktop": desktop.statusDictionary(),
            };
        }
        if (op == "begin") {
            if (!gamepad.attached()) gamepad.attach(gamepad.profile());
            gamepad.reset();
            desktop.resetAll();
            desktop.setAutomationActive(true);
            g_automation_active.store(true);
            return @{ @"ok": @YES, @"automation": @YES };
        }
        if (op == "end") {
            gamepad.reset();
            desktop.setAutomationActive(false);
            g_automation_active.store(false);
            return @{ @"ok": @YES, @"automation": @NO };
        }
        if (op == "key") {
            const std::string key = RequireString(request, @"key");
            const bool down = RequireBool(request, @"down");
            std::string err;
            if (!desktop.setKey(key, down, &err)) return Error(err);
            return @{ @"ok": @YES };
        }
        if (op == "mouse_move") {
            const double nx = RequireNumber(request, @"nx", 0.0, 1.0);
            const double ny = RequireNumber(request, @"ny", 0.0, 1.0);
            std::string err;
            if (!desktop.setMousePositionNormalized(nx, ny, &err)) return Error(err);
            return @{ @"ok": @YES };
        }
        if (op == "mouse_button") {
            const int button = static_cast<int>(RequireNumber(request, @"button", 0.0, 4.0));
            const bool down = RequireBool(request, @"down");
            double nx = 0.0;
            double ny = 0.0;
            const bool has_nx = OptionalNumber(request, @"nx", 0.0, 1.0, &nx);
            const bool has_ny = OptionalNumber(request, @"ny", 0.0, 1.0, &ny);
            if (has_nx != has_ny) return Error("nx and ny must be provided together");
            std::string err;
            if (!desktop.setMouseButton(button, down, has_nx && has_ny, nx, ny, &err)) return Error(err);
            return @{ @"ok": @YES };
        }
        if (op == "mouse_delta") {
            const double dx = RequireNumber(request, @"dx", -10000.0, 10000.0);
            const double dy = RequireNumber(request, @"dy", -10000.0, 10000.0);
            std::string err;
            if (!desktop.moveMouseDelta(dx, dy, &err)) return Error(err);
            return @{ @"ok": @YES };
        }
        if (op == "mouse_scroll") {
            double dx = 0.0;
            double dy = 0.0;
            OptionalNumber(request, @"dx", -1000.0, 1000.0, &dx);
            OptionalNumber(request, @"dy", -1000.0, 1000.0, &dy);
            double nx = 0.0;
            double ny = 0.0;
            const bool has_nx = OptionalNumber(request, @"nx", 0.0, 1.0, &nx);
            const bool has_ny = OptionalNumber(request, @"ny", 0.0, 1.0, &ny);
            if (has_nx != has_ny) return Error("nx and ny must be provided together");
            std::string err;
            if (!desktop.scrollMouse(dx, dy, has_nx && has_ny, nx, ny, &err)) return Error(err);
            return @{ @"ok": @YES };
        }
        if (op == "input_reset") {
            gamepad.reset();
            desktop.resetAll();
            return @{ @"ok": @YES };
        }
        if (op == "gamepad_profile") {
            const auto parsed = ParseProfile(RequireString(request, @"profile"));
            if (!parsed) return Error("unsupported gamepad profile (expected xbox or ds4)");
            if (!gamepad.setProfile(*parsed)) return Error("failed to attach virtual gamepad");
            return @{ @"ok": @YES, @"gamepad": gamepad.statusDictionary() };
        }
        if (op == "gamepad_reconnect") {
            gamepad.reconnect();
            return @{ @"ok": @YES, @"gamepad": gamepad.statusDictionary() };
        }
        if (op == "gamepad_key") {
            const std::string key = RequireString(request, @"key");
            const bool down = RequireBool(request, @"down");
            if (!gamepad.setKey(key, down)) {
                return Error(std::string("unsupported gamepad key: ") + key);
            }
            return @{ @"ok": @YES };
        }
        if (op == "gamepad_button") {
            const auto btn = ParseButtonName(RequireString(request, @"button"));
            if (!btn) return Error("unsupported gamepad button");
            const float value = static_cast<float>(RequireNumber(request, @"value", 0.0, 1.0));
            gamepad.setButton(*btn, value);
            return @{ @"ok": @YES };
        }
        if (op == "gamepad_trigger") {
            const std::string side = RequireString(request, @"side");
            if (side != "left" && side != "right") return Error("side must be left or right");
            const float value = static_cast<float>(RequireNumber(request, @"value", 0.0, 1.0));
            gamepad.setTrigger(side == "left" ? StickSide::Left : StickSide::Right, value);
            return @{ @"ok": @YES };
        }
        if (op == "gamepad_stick") {
            const std::string side = RequireString(request, @"side");
            if (side != "left" && side != "right") return Error("side must be left or right");
            const float x = static_cast<float>(RequireNumber(request, @"x", -1.0, 1.0));
            const float y = static_cast<float>(RequireNumber(request, @"y", -1.0, 1.0));
            gamepad.setStick(side == "left" ? StickSide::Left : StickSide::Right, x, y);
            return @{ @"ok": @YES };
        }
        if (op == "gamepad_reset") {
            gamepad.reset();
            return @{ @"ok": @YES };
        }
        if (op == "window_resize") {
            const double width = RequireNumber(request, @"width", 64.0, 7680.0);
            const double height = RequireNumber(request, @"height", 64.0, 4320.0);
            ResizeMode mode = ResizeMode::PhysicalPixels;
            if (id mode_obj = request[@"mode"]; mode_obj && mode_obj != NSNull.null) {
                if (![mode_obj isKindOfClass:NSString.class]) return Error("mode must be string");
                const auto parsed = ParseResizeMode([static_cast<NSString*>(mode_obj) UTF8String]);
                if (!parsed) return Error("mode must be physical or logical");
                mode = *parsed;
            }
            const bool lock_aspect = OptionalBool(request, @"lock_aspect", true);
            const bool lock_size = OptionalBool(request, @"lock_size", false);
            return window.alignWindow(width, height, mode, lock_aspect, lock_size);
        }
        if (op == "window_activate") {
            return @{ @"ok": @(window.activateWindow()) };
        }
        return Error(std::string("unsupported op: ") + op);
    } catch (const std::exception& e) {
        return Error(e.what());
    }
}

void transport::HandleClient(int fd, NSString* token)
{
    Socket client(fd);
    const timeval timeout { kLeaseSeconds, 0 };
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout));
    const int no_sigpipe = 1;
    setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &no_sigpipe, sizeof(no_sigpipe));

    NSDictionary* hello = Receive(fd);
    if (![hello[@"op"] isEqual:@"hello"] || ![hello[@"protocol"] isEqual:@1]
        || ![hello[@"token"] isEqual:token]) {
        Reply(fd, @{ @"ok": @NO, @"error": @"authentication or protocol mismatch" });
        return;
    }
    if (g_session_claimed.exchange(true)) {
        Reply(fd, @{ @"ok": @NO, @"error": @"another client owns the connection" });
        return;
    }

    if (Reply(fd, MainCommand(@{ @"op": @"status" }))) {
        while (NSDictionary* request = Receive(fd)) {
            NSDictionary* response = [request[@"op"] isEqual:@"ping"]
                ? @{ @"ok": @YES }
                : MainCommand(request);
            if (!Reply(fd, response)) break;
            if ([response[@"error"] isEqual:@"game main thread did not respond"]) break;
        }
    }

    dispatch_async(dispatch_get_main_queue(), ^{
        GetVirtualGamepad().reset();
        GetDesktopInput().setAutomationActive(false);
        g_automation_active.store(false);
        g_session_claimed.store(false);
    });
}

void StartServer()
{
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        @autoreleasepool {
            Socket listener(socket(AF_INET, SOCK_STREAM, 0));
            sockaddr_in address {};
            address.sin_len = sizeof(address);
            address.sin_family = AF_INET;
            address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
            if (listener.get() < 0
                || bind(listener.get(), reinterpret_cast<sockaddr*>(&address), sizeof(address))
                || listen(listener.get(), 4)) {
                os_log_error(OS_LOG_DEFAULT, "[ZZZPlayCoverBridge] cannot start TCP server: %s",
                             strerror(errno));
                return;
            }
            socklen_t size = sizeof(address);
            if (getsockname(listener.get(), reinterpret_cast<sockaddr*>(&address), &size)) return;

            NSString* token = NewToken();
            if (!WriteEndpoint(ntohs(address.sin_port), token)) {
                os_log_error(OS_LOG_DEFAULT, "[ZZZPlayCoverBridge] cannot write endpoint.json");
                return;
            }

            for (;;) {
                const int client = accept(listener.get(), nullptr, nullptr);
                if (client < 0) {
                    if (errno == EINTR) continue;
                    os_log_error(OS_LOG_DEFAULT, "[ZZZPlayCoverBridge] accept failed: %s",
                                 strerror(errno));
                    break;
                }
                dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
                    @autoreleasepool {
                        transport::HandleClient(client, token);
                    }
                });
            }
        }
    });
}

} // namespace zzzbridge
