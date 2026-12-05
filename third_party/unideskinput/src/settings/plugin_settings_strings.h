#pragma once

namespace unideskinput {

// Display strings of the settings pane.
enum class SettingsString {
  TabTitle,
  KeyboardSource,
  MouseSource,
  ScrollSource,
  CameraHorizontalSensitivity,
  CameraVerticalSensitivity,
  CameraVerticalInverted,
  ScrollSensitivityMouseVisible,
  ScrollSensitivityMouseHidden,
  RestoreDefaults,
  Count,
};

// Input source names are technical and stay the same in every language.
constexpr const char* kSourceGCKeyboard = "GCKeyboard";
constexpr const char* kSourceGCMouse = "GCMouse";
constexpr const char* kSourceAppKit = "AppKit";
constexpr const char* kSourcePanGesture = "PanGesture";

// UTF-8 text for the current system language: Simplified Chinese, Traditional
// Chinese or English.
const char* GetSettingsString(SettingsString string);

}  // namespace unideskinput
