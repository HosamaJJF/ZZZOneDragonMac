cmake_minimum_required(VERSION 3.24)
project(ZZZPlayCoverBridge VERSION 0.1.0 LANGUAGES CXX OBJCXX)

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

add_library(ZZZPlayCoverBridge SHARED
    plugin/src/GamepadState.cpp
    plugin/src/WindowGeometry.cpp
    plugin/src/VirtualGamepad.mm
    plugin/src/WindowController.mm
    plugin/src/Server.mm
    plugin/src/Plugin.mm
)
target_include_directories(ZZZPlayCoverBridge PRIVATE plugin/src)
configure_catalyst(ZZZPlayCoverBridge)

add_custom_command(TARGET ZZZPlayCoverBridge POST_BUILD
    COMMAND /usr/bin/codesign --force --sign - "$<TARGET_FILE:ZZZPlayCoverBridge>"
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
        plugin/src/VirtualGamepad.mm
        plugin/src/WindowController.mm
        plugin/src/Server.mm
    )
    target_include_directories(bridge_server_test PRIVATE plugin/src)
    configure_catalyst(bridge_server_test)
    target_compile_options(bridge_server_test PRIVATE -UNDEBUG)
    add_test(NAME bridge_server COMMAND bridge_server_test)
    set_tests_properties(bridge_server PROPERTIES TIMEOUT 15)
endif()
