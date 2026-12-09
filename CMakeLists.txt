cmake_minimum_required(VERSION 3.24)
project(ZZZPlayCoverBridge VERSION 0.2.0 LANGUAGES CXX OBJCXX)

if(NOT APPLE)
    message(FATAL_ERROR "ZZZPlayCoverBridge requires macOS and the Xcode SDK")
endif()

if(DEFINED ZZZ_MACOS_SDK AND EXISTS "${ZZZ_MACOS_SDK}")
    set(ZZZ_SDK "${ZZZ_MACOS_SDK}")
else()
    execute_process(
        COMMAND xcrun --sdk macosx --show-sdk-path
        OUTPUT_VARIABLE ZZZ_SDK
        OUTPUT_STRIP_TRAILING_WHITESPACE
        COMMAND_ERROR_IS_FATAL ANY
    )
endif()

if(DEFINED ZZZ_IPHONEOS_SDK AND EXISTS "${ZZZ_IPHONEOS_SDK}")
    set(ZZZ_IOS_SDK "${ZZZ_IPHONEOS_SDK}")
else()
    execute_process(
        COMMAND xcrun --sdk iphoneos --show-sdk-path
        OUTPUT_VARIABLE ZZZ_IOS_SDK
        OUTPUT_STRIP_TRAILING_WHITESPACE
        COMMAND_ERROR_IS_FATAL ANY
    )
endif()

find_program(ZZZ_VTOOL vtool
    HINTS
        /Applications/Xcode.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin
        /Library/Developer/CommandLineTools/usr/bin
)
if(NOT ZZZ_VTOOL)
    execute_process(
        COMMAND xcrun --find vtool
        OUTPUT_VARIABLE ZZZ_VTOOL
        OUTPUT_STRIP_TRAILING_WHITESPACE
        COMMAND_ERROR_IS_FATAL ANY
    )
endif()

function(configure_ios_plugin target)
    target_compile_features(${target} PRIVATE cxx_std_20)
    target_compile_options(${target} PRIVATE
        -arch arm64
        -mios-version-min=15.0
        -isysroot "${ZZZ_IOS_SDK}"
        -fvisibility=hidden
        -fno-common
    )
    set_target_properties(${target} PROPERTIES
        OSX_ARCHITECTURES arm64
    )
endfunction()

function(configure_catalyst target)
    target_compile_features(${target} PRIVATE cxx_std_20)
    target_compile_options(${target} PRIVATE
        -target arm64-apple-ios15.0-macabi
        -isysroot "${ZZZ_SDK}"
        -isystem "${ZZZ_SDK}/System/iOSSupport/usr/include"
        -iframework "${ZZZ_SDK}/System/iOSSupport/System/Library/Frameworks"
        -fobjc-arc -Wall -Wextra -Werror -fvisibility=hidden
    )
    target_link_options(${target} PRIVATE
        -target arm64-apple-ios15.0-macabi
        -isysroot "${ZZZ_SDK}"
        -iframework "${ZZZ_SDK}/System/iOSSupport/System/Library/Frameworks"
        "SHELL:-framework Foundation"
        "SHELL:-framework UIKit"
        "SHELL:-framework GameController"
        "SHELL:-framework QuartzCore"
        "SHELL:-framework CoreGraphics"
    )
    set_target_properties(${target} PROPERTIES
        OSX_ARCHITECTURES arm64
        INSTALL_NAME_DIR "@rpath"
    )
endfunction()

# UnideskInput（MIT）精简 ZZZ PC 模式与 Unity InputSystem/Legacy 输入适配库（iOS arm64）
set(UNIDESK_DIR "${CMAKE_CURRENT_SOURCE_DIR}/third_party/unideskinput")
set(UNIDESK_SOURCES
    "${UNIDESK_DIR}/src/games/game.cpp"
    "${UNIDESK_DIR}/src/games/game_registry.cpp"
    "${UNIDESK_DIR}/src/games/default/default_game.cpp"
    "${UNIDESK_DIR}/src/games/zzz/zzz_game.cpp"
    "${UNIDESK_DIR}/src/input/UnityView+Swizzling.mm"
    "${UNIDESK_DIR}/src/input/cursor.mm"
    "${UNIDESK_DIR}/src/input/input_manager.cpp"
    "${UNIDESK_DIR}/src/input/handler/input_system_input_handler.cpp"
    "${UNIDESK_DIR}/src/input/handler/legacy_input_handler.cpp"
    "${UNIDESK_DIR}/src/input/handler/mouse_to_touch_input_handler.cpp"
    "${UNIDESK_DIR}/src/input/source/input_source.cpp"
    "${UNIDESK_DIR}/src/input/source/keyboard_input_source.mm"
    "${UNIDESK_DIR}/src/input/source/mouse_input_source.mm"
    "${UNIDESK_DIR}/src/input/source/mouse_position_provider.mm"
    "${UNIDESK_DIR}/src/input/source/mouse_scroll_input_source.mm"
    "${UNIDESK_DIR}/src/settings/plugin_settings.mm"
    "${UNIDESK_DIR}/src/settings/plugin_settings_strings.mm"
    "${UNIDESK_DIR}/src/settings/plugin_settings_ui.mm"
    "${UNIDESK_DIR}/src/utils/assemble_utils.cpp"
    "${UNIDESK_DIR}/src/utils/log.mm"
    "${UNIDESK_DIR}/src/utils/memory_utils.cpp"
    "${UNIDESK_DIR}/src/utils/platform_utils.mm"
    "${UNIDESK_DIR}/src/utils/task_utils.cpp"
    "${UNIDESK_DIR}/src/utils/unity_utils.cpp"
)

add_library(unidesk_zzz OBJECT ${UNIDESK_SOURCES})
target_include_directories(unidesk_zzz PUBLIC
    "${UNIDESK_DIR}/include"
    "${UNIDESK_DIR}/src"
)
configure_ios_plugin(unidesk_zzz)
target_compile_options(unidesk_zzz PRIVATE
    $<$<COMPILE_LANGUAGE:OBJCXX>:-fobjc-arc>
    -Wno-unused-parameter
    -Wno-sign-compare
)

# PlayCover 绝区零进程内插件（iOS arm64，同时提供 PC 键鼠 UI、虚拟手柄与动态分辨率对齐）
add_library(ZZZPlayCoverBridge SHARED
    plugin/src/GamepadState.cpp
    plugin/src/WindowGeometry.cpp
    plugin/src/KeyMapping.cpp
    plugin/src/VirtualGamepad.mm
    plugin/src/WindowController.mm
    plugin/src/DesktopInput.mm
    plugin/src/Server.mm
    plugin/src/Plugin.mm
    $<TARGET_OBJECTS:unidesk_zzz>
)
target_include_directories(ZZZPlayCoverBridge PRIVATE
    plugin/src
    "${UNIDESK_DIR}/include"
    "${UNIDESK_DIR}/src"
)
target_compile_definitions(ZZZPlayCoverBridge PRIVATE ZZZ_ENABLE_UNIDESK=1)
configure_ios_plugin(ZZZPlayCoverBridge)
target_compile_options(ZZZPlayCoverBridge PRIVATE
    $<$<COMPILE_LANGUAGE:OBJCXX>:-fobjc-arc>
    -Wall -Wextra -Werror
)
target_link_options(ZZZPlayCoverBridge PRIVATE
    -arch arm64
    -mios-version-min=15.0
    -isysroot "${ZZZ_IOS_SDK}"
    -fobjc-link-runtime
    -Wl,-dead_strip
    "SHELL:-framework Foundation"
    "SHELL:-framework UIKit"
    "SHELL:-framework GameController"
    "SHELL:-framework QuartzCore"
    "SHELL:-framework CoreGraphics"
)
# 链接顺序要求：游戏库 libil2cpp_zzz.a 在前，核心库 libil2cpp_core.a 在后。
target_link_libraries(ZZZPlayCoverBridge PRIVATE
    "${UNIDESK_DIR}/lib/libil2cpp_zzz.a"
    "${UNIDESK_DIR}/lib/libil2cpp_core.a"
)
set_target_properties(ZZZPlayCoverBridge PROPERTIES
    INSTALL_NAME_DIR "@rpath"
)

# PlayCover 进程运行在 PLATFORM_MACCATALYST (6)；由于需链接 iPhoneOS 预编译的 libil2cpp_*.a，
# 链接完成后必须将最终 dylib 的 LC_BUILD_VERSION 平台转换为 maccatalyst 再签名，否则 dyld 拒绝加载。
add_custom_command(TARGET ZZZPlayCoverBridge POST_BUILD
    COMMAND "${ZZZ_VTOOL}" -set-build-version maccatalyst 15.0 18.0 -replace
        -output "$<TARGET_FILE:ZZZPlayCoverBridge>" "$<TARGET_FILE:ZZZPlayCoverBridge>"
    COMMAND /usr/bin/codesign --force --sign - "$<TARGET_FILE:ZZZPlayCoverBridge>"
    VERBATIM
)

# macOS 宿主机 CoreAudio Process Tap 原生音频捕获库（供 Python 声音闪避检测使用）
add_library(ZZZAudioTap SHARED
    plugin/audio/AudioTap.mm
)
target_include_directories(ZZZAudioTap PRIVATE plugin/audio)
target_compile_features(ZZZAudioTap PRIVATE cxx_std_20)
target_compile_options(ZZZAudioTap PRIVATE
    -arch arm64
    -mmacosx-version-min=14.2
    -isysroot "${ZZZ_SDK}"
    -fobjc-arc
    -Wall -Wextra -Werror
)
target_link_options(ZZZAudioTap PRIVATE
    -arch arm64
    -mmacosx-version-min=14.2
    -isysroot "${ZZZ_SDK}"
    "SHELL:-framework Foundation"
    "SHELL:-framework CoreAudio"
    "SHELL:-framework AudioToolbox"
)
set_target_properties(ZZZAudioTap PROPERTIES
    OSX_ARCHITECTURES arm64
    INSTALL_NAME_DIR "@rpath"
)
add_custom_command(TARGET ZZZAudioTap POST_BUILD
    COMMAND /usr/bin/codesign --force --sign - "$<TARGET_FILE:ZZZAudioTap>"
    VERBATIM
)

include(CTest)
if(BUILD_TESTING)
    add_executable(gamepad_state_test
        tests/cpp/gamepad_state_test.cpp
        plugin/src/GamepadState.cpp
    )
    target_include_directories(gamepad_state_test PRIVATE plugin/src)
    target_compile_features(gamepad_state_test PRIVATE cxx_std_20)
    target_compile_options(gamepad_state_test PRIVATE -isysroot "${ZZZ_SDK}" -Wall -Wextra -Werror -UNDEBUG)
    target_link_options(gamepad_state_test PRIVATE -isysroot "${ZZZ_SDK}")
    set_target_properties(gamepad_state_test PROPERTIES OSX_ARCHITECTURES arm64)
    add_test(NAME gamepad_state COMMAND gamepad_state_test)

    add_executable(window_geometry_test
        tests/cpp/window_geometry_test.cpp
        plugin/src/WindowGeometry.cpp
    )
    target_include_directories(window_geometry_test PRIVATE plugin/src)
    target_compile_features(window_geometry_test PRIVATE cxx_std_20)
    target_compile_options(window_geometry_test PRIVATE -isysroot "${ZZZ_SDK}" -Wall -Wextra -Werror -UNDEBUG)
    target_link_options(window_geometry_test PRIVATE -isysroot "${ZZZ_SDK}")
    set_target_properties(window_geometry_test PROPERTIES OSX_ARCHITECTURES arm64)
    add_test(NAME window_geometry COMMAND window_geometry_test)

    add_executable(key_mapping_test
        tests/cpp/key_mapping_test.cpp
        plugin/src/KeyMapping.cpp
    )
    target_include_directories(key_mapping_test PRIVATE plugin/src)
    target_compile_features(key_mapping_test PRIVATE cxx_std_20)
    target_compile_options(key_mapping_test PRIVATE -isysroot "${ZZZ_SDK}" -Wall -Wextra -Werror -UNDEBUG)
    target_link_options(key_mapping_test PRIVATE -isysroot "${ZZZ_SDK}")
    set_target_properties(key_mapping_test PROPERTIES OSX_ARCHITECTURES arm64)
    add_test(NAME key_mapping COMMAND key_mapping_test)

    add_executable(virtual_gamepad_test
        tests/cpp/virtual_gamepad_test.mm
        plugin/src/GamepadState.cpp
        plugin/src/VirtualGamepad.mm
    )
    target_include_directories(virtual_gamepad_test PRIVATE plugin/src)
    configure_catalyst(virtual_gamepad_test)
    target_compile_options(virtual_gamepad_test PRIVATE -UNDEBUG)
    add_test(NAME virtual_gamepad COMMAND virtual_gamepad_test)

    add_executable(bridge_server_test
        tests/cpp/server_test.mm
        plugin/src/GamepadState.cpp
        plugin/src/WindowGeometry.cpp
        plugin/src/KeyMapping.cpp
        plugin/src/VirtualGamepad.mm
        plugin/src/WindowController.mm
        plugin/src/DesktopInput.mm
        plugin/src/Server.mm
    )
    target_include_directories(bridge_server_test PRIVATE plugin/src)
    target_compile_definitions(bridge_server_test PRIVATE ZZZ_ENABLE_UNIDESK=0)
    configure_catalyst(bridge_server_test)
    target_compile_options(bridge_server_test PRIVATE -UNDEBUG)
    add_test(NAME bridge_server COMMAND bridge_server_test)
    set_tests_properties(bridge_server PROPERTIES TIMEOUT 15)

    add_executable(plugin_dlopen_test
        tests/cpp/plugin_dlopen_test.mm
    )
    configure_catalyst(plugin_dlopen_test)
    add_dependencies(plugin_dlopen_test ZZZPlayCoverBridge)
    add_test(NAME plugin_dlopen COMMAND plugin_dlopen_test "$<TARGET_FILE:ZZZPlayCoverBridge>")
    set_tests_properties(plugin_dlopen PROPERTIES TIMEOUT 15)

    add_executable(touch_and_pointer_test
        tests/cpp/touch_and_pointer_test.mm
        "${UNIDESK_DIR}/src/input/UnityView+Swizzling.mm"
        "${UNIDESK_DIR}/src/input/cursor.mm"
        "${UNIDESK_DIR}/src/input/input_manager.cpp"
        "${UNIDESK_DIR}/src/input/handler/input_system_input_handler.cpp"
        "${UNIDESK_DIR}/src/input/handler/legacy_input_handler.cpp"
        "${UNIDESK_DIR}/src/input/handler/mouse_to_touch_input_handler.cpp"
        "${UNIDESK_DIR}/src/input/source/input_source.cpp"
        "${UNIDESK_DIR}/src/input/source/keyboard_input_source.mm"
        "${UNIDESK_DIR}/src/input/source/mouse_input_source.mm"
        "${UNIDESK_DIR}/src/input/source/mouse_position_provider.mm"
        "${UNIDESK_DIR}/src/input/source/mouse_scroll_input_source.mm"
        "${UNIDESK_DIR}/src/settings/plugin_settings.mm"
        "${UNIDESK_DIR}/src/utils/assemble_utils.cpp"
        "${UNIDESK_DIR}/src/utils/log.mm"
        "${UNIDESK_DIR}/src/utils/memory_utils.cpp"
        "${UNIDESK_DIR}/src/utils/platform_utils.mm"
        "${UNIDESK_DIR}/src/utils/task_utils.cpp"
        "${UNIDESK_DIR}/src/utils/unity_utils.cpp"
    )
    target_include_directories(touch_and_pointer_test PRIVATE
        "${UNIDESK_DIR}/include"
        "${UNIDESK_DIR}/src"
    )
    configure_catalyst(touch_and_pointer_test)
    target_compile_options(touch_and_pointer_test PRIVATE
        -Wno-unused-parameter
        -Wno-sign-compare
        -Wno-frame-address
        -UNDEBUG
    )
    add_test(NAME touch_and_pointer COMMAND touch_and_pointer_test)
    set_tests_properties(touch_and_pointer PROPERTIES TIMEOUT 15)

    add_executable(input_system_retry_test
        tests/cpp/input_system_retry_test.mm
        "${UNIDESK_DIR}/src/input/UnityView+Swizzling.mm"
        "${UNIDESK_DIR}/src/input/cursor.mm"
        "${UNIDESK_DIR}/src/input/input_manager.cpp"
        "${UNIDESK_DIR}/src/input/handler/input_system_input_handler.cpp"
        "${UNIDESK_DIR}/src/input/handler/legacy_input_handler.cpp"
        "${UNIDESK_DIR}/src/input/source/input_source.cpp"
        "${UNIDESK_DIR}/src/input/source/keyboard_input_source.mm"
        "${UNIDESK_DIR}/src/input/source/mouse_input_source.mm"
        "${UNIDESK_DIR}/src/input/source/mouse_position_provider.mm"
        "${UNIDESK_DIR}/src/input/source/mouse_scroll_input_source.mm"
        "${UNIDESK_DIR}/src/settings/plugin_settings.mm"
        "${UNIDESK_DIR}/src/utils/assemble_utils.cpp"
        "${UNIDESK_DIR}/src/utils/log.mm"
        "${UNIDESK_DIR}/src/utils/memory_utils.cpp"
        "${UNIDESK_DIR}/src/utils/platform_utils.mm"
        "${UNIDESK_DIR}/src/utils/task_utils.cpp"
        "${UNIDESK_DIR}/src/utils/unity_utils.cpp"
    )
    target_include_directories(input_system_retry_test PRIVATE
        "${UNIDESK_DIR}/include"
        "${UNIDESK_DIR}/src"
    )
    configure_catalyst(input_system_retry_test)
    target_compile_options(input_system_retry_test PRIVATE
        -Wno-unused-parameter
        -Wno-sign-compare
        -UNDEBUG
    )
    add_test(NAME input_system_retry COMMAND input_system_retry_test)
    set_tests_properties(input_system_retry PROPERTIES TIMEOUT 15)

    add_executable(audio_tap_test
        tests/cpp/audio_tap_test.mm
        plugin/audio/AudioTap.mm
    )
    target_include_directories(audio_tap_test PRIVATE plugin/audio)
    target_compile_features(audio_tap_test PRIVATE cxx_std_20)
    target_compile_options(audio_tap_test PRIVATE
        -arch arm64
        -mmacosx-version-min=14.2
        -isysroot "${ZZZ_SDK}"
        -fobjc-arc
        -Wall -Wextra -Werror
        -UNDEBUG
    )
    target_link_options(audio_tap_test PRIVATE
        -arch arm64
        -mmacosx-version-min=14.2
        -isysroot "${ZZZ_SDK}"
        "SHELL:-framework Foundation"
        "SHELL:-framework CoreAudio"
        "SHELL:-framework AudioToolbox"
    )
    set_target_properties(audio_tap_test PROPERTIES OSX_ARCHITECTURES arm64)
    add_test(NAME audio_tap COMMAND audio_tap_test)
    set_tests_properties(audio_tap PROPERTIES TIMEOUT 15)
endif()
