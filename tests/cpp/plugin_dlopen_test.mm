#include <cstdio>
#include <dlfcn.h>

// 在真实 Mac Catalyst 进程中验证 libZZZPlayCoverBridge.dylib 可被 dyld 正常 dlopen 加载。
// 这会同时校验 Mach-O LC_BUILD_VERSION 平台为 MACCATALYST、依赖框架解析以及代码签名有效性。
int main(int argc, char** argv)
{
    if (argc < 2) {
        std::fprintf(stderr, "usage: %s <path-to-dylib>\n", argv[0]);
        return 2;
    }

    void* handle = dlopen(argv[1], RTLD_NOW);
    if (!handle) {
        std::fprintf(stderr, "dlopen(%s) failed: %s\n", argv[1], dlerror());
        return 1;
    }

    std::printf("plugin_dlopen_test: dlopen OK (%s)\n", argv[1]);
    return 0;
}
