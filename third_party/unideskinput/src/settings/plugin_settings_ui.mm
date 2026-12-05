#include "settings/plugin_settings_ui.h"

#import <CoreGraphics/CoreGraphics.h>
#import <Foundation/Foundation.h>
#import <objc/message.h>
#import <objc/runtime.h>

#include <set>
#include <string>

#include "input/input_manager.h"
#include "settings/plugin_settings_strings.h"
#include "settings/plugin_settings.h"
#include "utils/log.h"
#include "utils/platform_utils.h"

namespace unideskinput {

namespace {

constexpr CGFloat kPageWidth = 500.0;
constexpr CGFloat kPageHeight = 380.0;
constexpr CGFloat kPageMargin = 20.0;
constexpr CGFloat kPageRowHeight = 24.0;
constexpr CGFloat kPageRowGap = 12.0;
constexpr CGFloat kPageGap = 12.0;
constexpr CGFloat kPageValueWidth = 48.0;
constexpr CGFloat kPagePopupWidth = 200.0;
constexpr CGFloat kPageButtonHeight = 32.0;
// arm64 macOS uses the iOS NSTextAlignment values (Right = 2, Center = 1).
constexpr NSInteger kTextAlignmentRight = 2;

id ObjectOfClass(const char* name) {
  return static_cast<id>(objc_getClass(name));
}

id Send0(id object, const char* selector) {
  return ((id (*)(id, SEL))objc_msgSend)(object, sel_registerName(selector));
}

void SendVoid0(id object, const char* selector) {
  ((void (*)(id, SEL))objc_msgSend)(object, sel_registerName(selector));
}

void SendVoid1(id object, const char* selector, id argument) {
  ((void (*)(id, SEL, id))objc_msgSend)(object, sel_registerName(selector), argument);
}

void SendVoidInteger1(id object, const char* selector, NSInteger argument) {
  ((void (*)(id, SEL, NSInteger))objc_msgSend)(object, sel_registerName(selector), argument);
}

void SendVoidDouble1(id object, const char* selector, double argument) {
  ((void (*)(id, SEL, double))objc_msgSend)(object, sel_registerName(selector), argument);
}

void SendVoidBool1(id object, const char* selector, BOOL argument) {
  ((void (*)(id, SEL, BOOL))objc_msgSend)(object, sel_registerName(selector), argument);
}

void SendVoidRect1(id object, const char* selector, CGRect argument) {
  ((void (*)(id, SEL, CGRect))objc_msgSend)(object, sel_registerName(selector), argument);
}

CGRect SendRect0(id object, const char* selector) {
  return ((CGRect (*)(id, SEL))objc_msgSend)(object, sel_registerName(selector));
}

double SendDouble0(id object, const char* selector) {
  return ((double (*)(id, SEL))objc_msgSend)(object, sel_registerName(selector));
}

NSInteger SendInteger0(id object, const char* selector) {
  return ((NSInteger (*)(id, SEL))objc_msgSend)(object, sel_registerName(selector));
}

bool Responds(id object, const char* selector) {
  return object != nil &&
      ((BOOL (*)(id, SEL, SEL))objc_msgSend)(object, sel_registerName("respondsToSelector:"),
          sel_registerName(selector));
}

std::string Utf8(id value) {
  if (value == nil) {
    return std::string();
  }
  if (Responds(value, "UTF8String")) {
    const char* text = ((const char* (*)(id, SEL))objc_msgSend)(value,
        sel_registerName("UTF8String"));
    return text != nullptr ? std::string(text) : std::string();
  }
  return std::string();
}

std::string ClassName(id object) {
  if (object == nil) {
    return "-";
  }
  return Utf8(NSStringFromClass([object class]));
}

void AddSubview(id view, id subview) {
  SendVoid1(view, "addSubview:", subview);
}

NSString* Text(const char* utf8) {
  return [NSString stringWithUTF8String:utf8];
}

NSString* Text(SettingsString string) {
  return Text(GetSettingsString(string));
}

id MakeLabel(NSString* text, CGRect frame) {
  id label = ((id (*)(id, SEL, id))objc_msgSend)(ObjectOfClass("NSTextField"),
      sel_registerName("labelWithString:"), text);
  SendVoidRect1(label, "setFrame:", frame);
  return label;
}

id MakeSlider(CGRect frame, double value, id target, SEL action) {
  id slider = ((id (*)(id, SEL, double, double, double, id, SEL))objc_msgSend)(
      ObjectOfClass("NSSlider"), sel_registerName("sliderWithValue:minValue:maxValue:target:action:"),
      value, PluginSettingsStore::kMinSensitivity, PluginSettingsStore::kMaxSensitivity,
      target, action);
  SendVoidRect1(slider, "setFrame:", frame);
  SendVoidBool1(slider, "setContinuous:", YES);
  return slider;
}

id MakeCheckbox(NSString* title, CGRect frame, id target, SEL action) {
  id checkbox = ((id (*)(id, SEL, id, id, SEL))objc_msgSend)(ObjectOfClass("NSButton"),
      sel_registerName("checkboxWithTitle:target:action:"), title, target, action);
  SendVoidRect1(checkbox, "setFrame:", frame);
  return checkbox;
}

id MakeButton(NSString* title, CGRect frame, id target, SEL action) {
  id button = ((id (*)(id, SEL, id, id, SEL))objc_msgSend)(ObjectOfClass("NSButton"),
      sel_registerName("buttonWithTitle:target:action:"), title, target, action);
  SendVoidRect1(button, "setFrame:", frame);
  return button;
}

id MakePopUpButton(NSArray<NSString*>* items, CGRect frame, id target, SEL action) {
  id popup = ((id (*)(id, SEL, CGRect, BOOL))objc_msgSend)(
      Send0(ObjectOfClass("NSPopUpButton"), "alloc"),
      sel_registerName("initWithFrame:pullsDown:"), frame, NO);
  SendVoid1(popup, "addItemsWithTitles:", items);
  SendVoid1(popup, "setTarget:", target);
  ((void (*)(id, SEL, SEL))objc_msgSend)(popup, sel_registerName("setAction:"), action);
  return popup;
}

struct RowLayout {
  CGFloat y;
  CGFloat label_width;
  CGFloat slider_x;
  CGFloat slider_width;
  CGFloat value_x;
};

// The label hugs the widest title, the gap stays fixed and the slider takes the
// rest, so the row stretches with the pane instead of leaving a hole.
void AddSliderRow(id page, NSString* title, const RowLayout& layout, id target,
    SEL action, id __strong* slider, id __strong* value_label) {
  id label = MakeLabel(title,
      CGRectMake(kPageMargin, layout.y, layout.label_width, kPageRowHeight));
  SendVoidInteger1(label, "setAlignment:", kTextAlignmentRight);
  SendVoidInteger1(label, "setAutoresizingMask:", 12);

  *slider = MakeSlider(
      CGRectMake(layout.slider_x, layout.y, layout.slider_width, kPageRowHeight), 1.0,
      target, action);
  SendVoidInteger1(*slider, "setAutoresizingMask:", 10);

  *value_label = MakeLabel(@"",
      CGRectMake(layout.value_x, layout.y, kPageValueWidth, kPageRowHeight));
  SendVoidInteger1(*value_label, "setAlignment:", kTextAlignmentRight);
  SendVoidInteger1(*value_label, "setAutoresizingMask:", 9);

  AddSubview(page, label);
  AddSubview(page, *slider);
  AddSubview(page, *value_label);
}

void AddPopupRow(id page, NSString* title, NSArray<NSString*>* items,
    const RowLayout& layout, id target, SEL action, id __strong* popup) {
  id label = MakeLabel(title,
      CGRectMake(kPageMargin, layout.y, layout.label_width, kPageRowHeight));
  SendVoidInteger1(label, "setAlignment:", kTextAlignmentRight);
  SendVoidInteger1(label, "setAutoresizingMask:", 12);

  *popup = MakePopUpButton(items,
      CGRectMake(layout.slider_x, layout.y, kPagePopupWidth, kPageRowHeight), target,
      action);
  SendVoidInteger1(*popup, "setAutoresizingMask:", 8);

  AddSubview(page, label);
  AddSubview(page, *popup);
}

}  // namespace
}  // namespace unideskinput

using namespace unideskinput;

@interface UnideskInputSettingsPageController : NSObject
+ (instancetype)sharedController;
- (id)createPageViewWithFrame:(CGRect)frame;
- (void)syncControls;
- (void)saveNow;
- (void)keyboardSourceChanged:(id)sender;
- (void)mouseSourceChanged:(id)sender;
- (void)scrollSourceChanged:(id)sender;
- (void)horizontalSliderChanged:(id)sender;
- (void)verticalSliderChanged:(id)sender;
- (void)scrollVisibleSliderChanged:(id)sender;
- (void)scrollHiddenSliderChanged:(id)sender;
- (void)invertedCheckboxChanged:(id)sender;
- (void)resetDefaults:(id)sender;
@end

@implementation UnideskInputSettingsPageController {
  id keyboard_source_popup_;
  id mouse_source_popup_;
  id mouse_scroll_source_popup_;
  id horizontal_slider_;
  id vertical_slider_;
  id scroll_visible_slider_;
  id scroll_hidden_slider_;
  id inverted_checkbox_;
  id horizontal_value_label_;
  id vertical_value_label_;
  id scroll_visible_value_label_;
  id scroll_hidden_value_label_;
  int save_generation_;
}

+ (instancetype)sharedController {
  static UnideskInputSettingsPageController* controller = nil;
  if (controller == nil) {
    controller = [[UnideskInputSettingsPageController alloc] init];
  }
  return controller;
}

- (id)createPageViewWithFrame:(CGRect)frame {
  id page = ((id (*)(id, SEL, CGRect))objc_msgSend)(
      Send0(ObjectOfClass("NSView"), "alloc"), sel_registerName("initWithFrame:"), frame);
  SendVoidInteger1(page, "setAutoresizingMask:", 18);

  NSArray<NSString*>* titles = @[
    Text(SettingsString::KeyboardSource),
    Text(SettingsString::MouseSource),
    Text(SettingsString::ScrollSource),
    Text(SettingsString::CameraHorizontalSensitivity),
    Text(SettingsString::CameraVerticalSensitivity),
    Text(SettingsString::ScrollSensitivityMouseVisible),
    Text(SettingsString::ScrollSensitivityMouseHidden),
  ];
  CGFloat label_width = 0.0;
  for (NSString* title in titles) {
    id label = MakeLabel(title, CGRectZero);
    SendVoid0(label, "sizeToFit");
    CGFloat width = SendRect0(label, "frame").size.width;
    if (width > label_width) {
      label_width = width;
    }
  }

  const CGFloat page_width = frame.size.width;
  RowLayout layout = {
      frame.size.height - kPageMargin - kPageRowHeight,
      label_width,
      kPageMargin + label_width + kPageGap,
      0.0,
      page_width - kPageMargin - kPageValueWidth,
  };
  layout.slider_width = layout.value_x - kPageGap - layout.slider_x;

  AddPopupRow(page, Text(SettingsString::KeyboardSource),
      @[ Text(kSourceGCKeyboard), Text(kSourceAppKit) ],
      layout, self, sel_registerName("keyboardSourceChanged:"), &keyboard_source_popup_);
  layout.y -= kPageRowHeight + kPageRowGap;
  AddPopupRow(page, Text(SettingsString::MouseSource),
      @[ Text(kSourceGCMouse), Text(kSourceAppKit) ], layout,
      self, sel_registerName("mouseSourceChanged:"), &mouse_source_popup_);
  layout.y -= kPageRowHeight + kPageRowGap;
  AddPopupRow(page, Text(SettingsString::ScrollSource),
      @[ Text(kSourceGCMouse), Text(kSourceAppKit), Text(kSourcePanGesture) ],
      layout, self, sel_registerName("scrollSourceChanged:"),
      &mouse_scroll_source_popup_);
  layout.y -= kPageRowHeight + kPageRowGap;

  AddSliderRow(page, Text(SettingsString::CameraHorizontalSensitivity), layout, self,
      sel_registerName("horizontalSliderChanged:"), &horizontal_slider_,
      &horizontal_value_label_);
  layout.y -= kPageRowHeight + kPageRowGap;
  AddSliderRow(page, Text(SettingsString::CameraVerticalSensitivity), layout, self,
      sel_registerName("verticalSliderChanged:"), &vertical_slider_,
      &vertical_value_label_);
  layout.y -= kPageRowHeight + kPageRowGap;

  id checkbox_label = MakeLabel(Text(SettingsString::CameraVerticalInverted),
      CGRectMake(kPageMargin, layout.y, layout.label_width, kPageRowHeight));
  SendVoidInteger1(checkbox_label, "setAlignment:", kTextAlignmentRight);
  SendVoidInteger1(checkbox_label, "setAutoresizingMask:", 12);
  inverted_checkbox_ = MakeCheckbox(@"",
      CGRectMake(layout.slider_x, layout.y, 180.0, kPageRowHeight), self,
      sel_registerName("invertedCheckboxChanged:"));
  SendVoidInteger1(inverted_checkbox_, "setAutoresizingMask:", 8);
  AddSubview(page, checkbox_label);
  AddSubview(page, inverted_checkbox_);
  layout.y -= kPageRowHeight + kPageRowGap;

  AddSliderRow(page, Text(SettingsString::ScrollSensitivityMouseVisible), layout, self,
      sel_registerName("scrollVisibleSliderChanged:"), &scroll_visible_slider_,
      &scroll_visible_value_label_);
  layout.y -= kPageRowHeight + kPageRowGap;
  AddSliderRow(page, Text(SettingsString::ScrollSensitivityMouseHidden), layout, self,
      sel_registerName("scrollHiddenSliderChanged:"), &scroll_hidden_slider_,
      &scroll_hidden_value_label_);

  const CGFloat reset_width = 110.0;
  id reset_button = MakeButton(Text(SettingsString::RestoreDefaults),
      CGRectMake((page_width - reset_width) / 2.0, kPageMargin, reset_width,
          kPageButtonHeight),
      self, sel_registerName("resetDefaults:"));
  SendVoidInteger1(reset_button, "setAutoresizingMask:", 37);
  AddSubview(page, reset_button);

  [self syncControls];
  return page;
}

- (void)syncControls {
  const PluginSettings& settings =
      PluginSettingsStore::GetInstance().Get();

  SendVoidInteger1(keyboard_source_popup_, "selectItemAtIndex:",
      static_cast<NSInteger>(settings.keyboard_source));
  SendVoidInteger1(mouse_source_popup_, "selectItemAtIndex:",
      static_cast<NSInteger>(settings.mouse_source));
  SendVoidInteger1(mouse_scroll_source_popup_, "selectItemAtIndex:",
      static_cast<NSInteger>(settings.mouse_scroll_source));
  SendVoidDouble1(horizontal_slider_, "setDoubleValue:",
      settings.camera_horizontal_sensitivity);
  SendVoidDouble1(vertical_slider_, "setDoubleValue:",
      settings.camera_vertical_sensitivity);
  SendVoidDouble1(scroll_visible_slider_, "setDoubleValue:",
      settings.scroll_sensitivity_mouse_visible);
  SendVoidDouble1(scroll_hidden_slider_, "setDoubleValue:",
      settings.scroll_sensitivity_mouse_hidden);
  SendVoidInteger1(inverted_checkbox_, "setState:",
      settings.camera_vertical_inverted ? 1 : 0);

  [self refreshValueLabels];
}

- (void)refreshValueLabels {
  const PluginSettings& settings =
      PluginSettingsStore::GetInstance().Get();

  SendVoid1(horizontal_value_label_, "setStringValue:",
      [NSString stringWithFormat:@"%.2f", settings.camera_horizontal_sensitivity]);
  SendVoid1(vertical_value_label_, "setStringValue:",
      [NSString stringWithFormat:@"%.2f", settings.camera_vertical_sensitivity]);
  SendVoid1(scroll_visible_value_label_, "setStringValue:",
      [NSString stringWithFormat:@"%.2f", settings.scroll_sensitivity_mouse_visible]);
  SendVoid1(scroll_hidden_value_label_, "setStringValue:",
      [NSString stringWithFormat:@"%.2f", settings.scroll_sensitivity_mouse_hidden]);
}

- (void)scheduleSave {
  save_generation_++;
  int generation = save_generation_;
  dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.5 * NSEC_PER_SEC)),
      dispatch_get_main_queue(), ^{
        if (generation == self->save_generation_) {
          [self saveNow];
        }
      });
}

- (void)saveNow {
  PluginSettingsStore::GetInstance().Save();
}

- (void)keyboardSourceChanged:(id)sender {
  KeyboardSource source = static_cast<KeyboardSource>(SendInteger0(
      sender, "indexOfSelectedItem"));
  PluginSettingsStore::GetInstance().SetKeyboardSource(source);
  InputManager::GetInstance().SetKeyboardSource(source);
  [self saveNow];
}

- (void)mouseSourceChanged:(id)sender {
  MouseSource source = static_cast<MouseSource>(SendInteger0(
      sender, "indexOfSelectedItem"));
  PluginSettingsStore::GetInstance().SetMouseSource(source);
  InputManager::GetInstance().SetMouseSource(source);
  [self saveNow];
}

- (void)scrollSourceChanged:(id)sender {
  MouseScrollSource source = static_cast<MouseScrollSource>(SendInteger0(
      sender, "indexOfSelectedItem"));
  PluginSettingsStore::GetInstance().SetMouseScrollSource(source);
  InputManager::GetInstance().SetMouseScrollSource(source);
  [self saveNow];
}

- (void)horizontalSliderChanged:(id)sender {
  PluginSettingsStore::GetInstance().SetCameraHorizontalSensitivity(
      (float)SendDouble0(sender, "doubleValue"));
  [self refreshValueLabels];
  [self scheduleSave];
}

- (void)verticalSliderChanged:(id)sender {
  PluginSettingsStore::GetInstance().SetCameraVerticalSensitivity(
      (float)SendDouble0(sender, "doubleValue"));
  [self refreshValueLabels];
  [self scheduleSave];
}

- (void)scrollVisibleSliderChanged:(id)sender {
  PluginSettingsStore::GetInstance().SetScrollSensitivityMouseVisible(
      (float)SendDouble0(sender, "doubleValue"));
  [self refreshValueLabels];
  [self scheduleSave];
}

- (void)scrollHiddenSliderChanged:(id)sender {
  PluginSettingsStore::GetInstance().SetScrollSensitivityMouseHidden(
      (float)SendDouble0(sender, "doubleValue"));
  [self refreshValueLabels];
  [self scheduleSave];
}

- (void)invertedCheckboxChanged:(id)sender {
  bool inverted = SendInteger0(sender, "state") == 1;
  PluginSettingsStore::GetInstance().SetCameraVerticalInverted(inverted);
  [self saveNow];
}

- (void)resetDefaults:(id)sender {
  PluginSettingsStore::GetInstance().ResetToDefaults();
  const PluginSettings& settings = PluginSettingsStore::GetInstance().Get();
  InputManager::GetInstance().SetKeyboardSource(settings.keyboard_source);
  InputManager::GetInstance().SetMouseSource(settings.mouse_source);
  InputManager::GetInstance().SetMouseScrollSource(settings.mouse_scroll_source);
  [self syncControls];
  [self saveNow];
}

@end

// The module NSPreferences expects for a pane; the system asks it for the view,
// the icon and the pane size, and drives the tab switching itself.
@interface UnideskInputPreferencesModule : NSObject
+ (instancetype)sharedModule;
@end

@implementation UnideskInputPreferencesModule {
  id view_;
}

+ (instancetype)sharedModule {
  static UnideskInputPreferencesModule* module = nil;
  if (module == nil) {
    module = [[UnideskInputPreferencesModule alloc] init];
  }
  return module;
}

// Identity and appearance.

- (id)imageForPreferenceNamed:(id)sender {
  if (!Responds(ObjectOfClass("NSImage"),
          "imageWithSystemSymbolName:accessibilityDescription:")) {
    return nil;
  }
  return ((id (*)(id, SEL, id, id))objc_msgSend)(
      ObjectOfClass("NSImage"),
      sel_registerName("imageWithSystemSymbolName:accessibilityDescription:"), @"keyboard",
      Text(SettingsString::TabTitle));
}

- (id)viewForPreferenceNamed:(id)sender {
  if (view_ == nil) {
    // The pane is sized to the window width, so the fixed-width settings view
    // sits centred inside it instead of stretching.
    id container = ((id (*)(id, SEL, CGRect))objc_msgSend)(
        Send0(ObjectOfClass("NSView"), "alloc"), sel_registerName("initWithFrame:"),
        CGRectMake(0.0, 0.0, kPageWidth, kPageHeight));
    SendVoidInteger1(container, "setAutoresizingMask:", 18);

    id page = [[UnideskInputSettingsPageController sharedController]
        createPageViewWithFrame:CGRectMake(0.0, 0.0, kPageWidth, kPageHeight)];
    SendVoidInteger1(page, "setAutoresizingMask:", 21);
    SendVoid1(container, "addSubview:", page);

    view_ = container;
    LogInfo("[preferences] preferences view created");
  }
  return view_;
}

- (CGSize)minSize {
  return CGSizeMake(kPageWidth, kPageHeight);
}

- (BOOL)isResizable {
  return NO;
}

- (BOOL)moduleCanBeRemoved {
  return YES;
}

- (BOOL)preferencesWindowShouldClose {
  return YES;
}

// Lifecycle.

- (void)moduleWasInstalled {
}

- (void)initializeFromDefaults {
  [[UnideskInputSettingsPageController sharedController] syncControls];
}

- (void)willBeDisplayed {
}

- (void)didChange {
}

- (BOOL)hasChangesPending {
  return NO;
}

- (void)saveChanges {
}

- (void)moduleWillBeRemoved {
}

@end

namespace unideskinput {

namespace {

bool IsPreferencesWindow(id window) {
  if (window == nil) {
    return false;
  }
  if (Utf8(Send0(window, "frameAutosaveName")) == "Preferences") {
    return true;
  }
  return ClassName(Send0(window, "delegate")) == "UINSPreferences";
}

id FindPreferencesWindow() {
  NSArray* windows = Send0(Send0(ObjectOfClass("NSApplication"), "sharedApplication"),
      "windows");
  for (id window in windows) {
    if (IsPreferencesWindow(window)) {
      return window;
    }
  }
  return nil;
}

void AddPreferencePane(id window) {
  id delegate = Send0(window, "delegate");
  if (delegate == nil) {
    return;
  }

  static std::set<id> handled_delegates;
  if (handled_delegates.count(delegate) > 0) {
    return;
  }

  if (!Responds(delegate, "addPreferenceNamed:owner:")) {
    LogError("[preferences] the window delegate has no addPreferenceNamed:owner:");
    return;
  }
  handled_delegates.insert(delegate);

  @try {
    ((void (*)(id, SEL, id, id))objc_msgSend)(delegate,
        sel_registerName("addPreferenceNamed:owner:"), Text(SettingsString::TabTitle),
        [UnideskInputPreferencesModule sharedModule]);
    LogInfo("[preferences] preference pane added");
  } @catch (NSException* exception) {
    LogError("[preferences] cannot add the preference pane");
    LogError(Utf8(exception.reason).c_str());
  }
}

void HandleWindow(id window) {
  if (!IsPreferencesWindow(window)) {
    return;
  }
  AddPreferencePane(window);
}

}  // namespace

void PluginSettingsUi::Initialize() {
  if (!PlatformUtils::IsMac()) {
    return;
  }

  static bool started = false;
  if (started) {
    return;
  }
  started = true;

  NSNotificationCenter* center = [NSNotificationCenter defaultCenter];
  NSArray<NSString*>* window_names = @[
    @"NSWindowDidBecomeKeyNotification",
    @"NSWindowDidBecomeMainNotification",
    @"NSWindowDidExposeNotification",
  ];
  for (NSString* name in window_names) {
    [center addObserverForName:name
                        object:nil
                         queue:NSOperationQueue.mainQueue
                    usingBlock:^(NSNotification* notification) {
                      HandleWindow(notification.object);
                    }];
  }

  [center addObserverForName:@"NSApplicationDidBecomeActiveNotification"
                      object:nil
                       queue:NSOperationQueue.mainQueue
                  usingBlock:^(NSNotification* notification) {
                    HandleWindow(FindPreferencesWindow());
                  }];
}

}  // namespace unideskinput
