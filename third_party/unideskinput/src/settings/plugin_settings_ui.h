#pragma once

namespace unideskinput {

// Adds the keyboard and mouse settings pane to the macOS settings window that
// the app opens from its own settings menu item, using the private NSPreferences
// API the window is built on.
class PluginSettingsUi {
 public:
  // Watches the windows and adds the pane as soon as the settings window
  // appears.
  static void Initialize();
};

}  // namespace unideskinput
