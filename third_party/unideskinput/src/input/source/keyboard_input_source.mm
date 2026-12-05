#include "input/source/keyboard_input_source.h"

#import <Foundation/Foundation.h>
#import <GameController/GameController.h>
#import <objc/message.h>

#include "utils/platform_utils.h"

namespace unideskinput {

// NSEvent constants, spelled out because the public target builds against the
// iphoneos SDK, which has no AppKit headers.
static constexpr uint64_t kNSEventTypeKeyDown = 10;
static constexpr uint64_t kNSEventTypeKeyUp = 11;
static constexpr uint64_t kNSEventTypeFlagsChanged = 12;
static constexpr uint64_t kNSEventMaskKeyDown = 0x400;
static constexpr uint64_t kNSEventMaskKeyUp = 0x800;
static constexpr uint64_t kNSEventMaskFlagsChanged = 0x1000;
static constexpr uint32_t kNSEventModifierFlagCapsLock = 0x10000;
static constexpr uint32_t kNSEventModifierFlagShift = 0x20000;
static constexpr uint32_t kNSEventModifierFlagControl = 0x40000;
static constexpr uint32_t kNSEventModifierFlagOption = 0x80000;
static constexpr uint32_t kNSEventModifierFlagCommand = 0x100000;

static KeyCode TranslateGCKeyCode(GCKeyCode keyCode) {
  KeyCode code = KeyCode::None;

  if (keyCode == GCKeyCodeKeyA)
    code = KeyCode::A;
  else if (keyCode == GCKeyCodeKeyB)
    code = KeyCode::B;
  else if (keyCode == GCKeyCodeKeyC)
    code = KeyCode::C;
  else if (keyCode == GCKeyCodeKeyD)
    code = KeyCode::D;
  else if (keyCode == GCKeyCodeKeyE)
    code = KeyCode::E;
  else if (keyCode == GCKeyCodeKeyF)
    code = KeyCode::F;
  else if (keyCode == GCKeyCodeKeyG)
    code = KeyCode::G;
  else if (keyCode == GCKeyCodeKeyH)
    code = KeyCode::H;
  else if (keyCode == GCKeyCodeKeyI)
    code = KeyCode::I;
  else if (keyCode == GCKeyCodeKeyJ)
    code = KeyCode::J;
  else if (keyCode == GCKeyCodeKeyK)
    code = KeyCode::K;
  else if (keyCode == GCKeyCodeKeyL)
    code = KeyCode::L;
  else if (keyCode == GCKeyCodeKeyM)
    code = KeyCode::M;
  else if (keyCode == GCKeyCodeKeyN)
    code = KeyCode::N;
  else if (keyCode == GCKeyCodeKeyO)
    code = KeyCode::O;
  else if (keyCode == GCKeyCodeKeyP)
    code = KeyCode::P;
  else if (keyCode == GCKeyCodeKeyQ)
    code = KeyCode::Q;
  else if (keyCode == GCKeyCodeKeyR)
    code = KeyCode::R;
  else if (keyCode == GCKeyCodeKeyS)
    code = KeyCode::S;
  else if (keyCode == GCKeyCodeKeyT)
    code = KeyCode::T;
  else if (keyCode == GCKeyCodeKeyU)
    code = KeyCode::U;
  else if (keyCode == GCKeyCodeKeyV)
    code = KeyCode::V;
  else if (keyCode == GCKeyCodeKeyW)
    code = KeyCode::W;
  else if (keyCode == GCKeyCodeKeyX)
    code = KeyCode::X;
  else if (keyCode == GCKeyCodeKeyY)
    code = KeyCode::Y;
  else if (keyCode == GCKeyCodeKeyZ)
    code = KeyCode::Z;
  else if (keyCode == GCKeyCodeOne)
    code = KeyCode::Alpha1;
  else if (keyCode == GCKeyCodeTwo)
    code = KeyCode::Alpha2;
  else if (keyCode == GCKeyCodeThree)
    code = KeyCode::Alpha3;
  else if (keyCode == GCKeyCodeFour)
    code = KeyCode::Alpha4;
  else if (keyCode == GCKeyCodeFive)
    code = KeyCode::Alpha5;
  else if (keyCode == GCKeyCodeSix)
    code = KeyCode::Alpha6;
  else if (keyCode == GCKeyCodeSeven)
    code = KeyCode::Alpha7;
  else if (keyCode == GCKeyCodeEight)
    code = KeyCode::Alpha8;
  else if (keyCode == GCKeyCodeNine)
    code = KeyCode::Alpha9;
  else if (keyCode == GCKeyCodeZero)
    code = KeyCode::Alpha0;
  else if (keyCode == GCKeyCodeReturnOrEnter)
    code = KeyCode::Return;
  else if (keyCode == GCKeyCodeEscape)
    code = KeyCode::Escape;
  else if (keyCode == GCKeyCodeDeleteOrBackspace)
    code = KeyCode::Backspace;
  else if (keyCode == GCKeyCodeTab)
    code = KeyCode::Tab;
  else if (keyCode == GCKeyCodeSpacebar)
    code = KeyCode::Space;
  else if (keyCode == GCKeyCodeHyphen)
    code = KeyCode::Minus;
  else if (keyCode == GCKeyCodeEqualSign)
    code = KeyCode::Equals;
  else if (keyCode == GCKeyCodeOpenBracket)
    code = KeyCode::LeftBracket;
  else if (keyCode == GCKeyCodeCloseBracket)
    code = KeyCode::RightBracket;
  else if (keyCode == GCKeyCodeBackslash)
    code = KeyCode::Backslash;
  else if (keyCode == GCKeyCodeSemicolon)
    code = KeyCode::Semicolon;
  else if (keyCode == GCKeyCodeQuote)
    code = KeyCode::Quote;
  else if (keyCode == GCKeyCodeGraveAccentAndTilde)
    code = KeyCode::BackQuote;
  else if (keyCode == GCKeyCodeComma)
    code = KeyCode::Comma;
  else if (keyCode == GCKeyCodePeriod)
    code = KeyCode::Period;
  else if (keyCode == GCKeyCodeSlash)
    code = KeyCode::Slash;
  else if (keyCode == GCKeyCodeCapsLock)
    code = KeyCode::CapsLock;
  else if (keyCode == GCKeyCodeLeftShift)
    code = KeyCode::LeftShift;
  else if (keyCode == GCKeyCodeRightShift)
    code = KeyCode::RightShift;
  else if (keyCode == GCKeyCodeLeftControl)
    code = KeyCode::LeftControl;
  else if (keyCode == GCKeyCodeRightControl)
    code = KeyCode::RightControl;
  else if (keyCode == GCKeyCodeLeftAlt)
    code = KeyCode::LeftAlt;
  else if (keyCode == GCKeyCodeRightAlt)
    code = KeyCode::RightAlt;
  else if (keyCode == GCKeyCodeLeftGUI)
    code = KeyCode::LeftCommand;
  else if (keyCode == GCKeyCodeRightGUI)
    code = KeyCode::RightCommand;
  else if (keyCode == GCKeyCodeUpArrow)
    code = KeyCode::UpArrow;
  else if (keyCode == GCKeyCodeDownArrow)
    code = KeyCode::DownArrow;
  else if (keyCode == GCKeyCodeRightArrow)
    code = KeyCode::RightArrow;
  else if (keyCode == GCKeyCodeLeftArrow)
    code = KeyCode::LeftArrow;
  else if (keyCode == GCKeyCodePageUp)
    code = KeyCode::PageUp;
  else if (keyCode == GCKeyCodePageDown)
    code = KeyCode::PageDown;
  else if (keyCode == GCKeyCodeHome)
    code = KeyCode::Home;
  else if (keyCode == GCKeyCodeEnd)
    code = KeyCode::End;
  else if (keyCode == GCKeyCodeInsert)
    code = KeyCode::Insert;
  else if (keyCode == GCKeyCodeDeleteForward)
    code = KeyCode::Delete;
  else if (keyCode == GCKeyCodeKeypadNumLock)
    code = KeyCode::Numlock;
  else if (keyCode == GCKeyCodeF1)
    code = KeyCode::F1;
  else if (keyCode == GCKeyCodeF2)
    code = KeyCode::F2;
  else if (keyCode == GCKeyCodeF3)
    code = KeyCode::F3;
  else if (keyCode == GCKeyCodeF4)
    code = KeyCode::F4;
  else if (keyCode == GCKeyCodeF5)
    code = KeyCode::F5;
  else if (keyCode == GCKeyCodeF6)
    code = KeyCode::F6;
  else if (keyCode == GCKeyCodeF7)
    code = KeyCode::F7;
  else if (keyCode == GCKeyCodeF8)
    code = KeyCode::F8;
  else if (keyCode == GCKeyCodeF9)
    code = KeyCode::F9;
  else if (keyCode == GCKeyCodeF10)
    code = KeyCode::F10;
  else if (keyCode == GCKeyCodeF11)
    code = KeyCode::F11;
  else if (keyCode == GCKeyCodeF12)
    code = KeyCode::F12;

  return code;
}

// macOS virtual key codes (HIToolbox/Events.h). Keys without a Unity KeyCode
// name, such as the keypad and the volume keys, stay unmapped.
static KeyCode TranslateAppKitKeyCode(unsigned short key_code) {
  switch (key_code) {
    case 0x00:
      return KeyCode::A;
    case 0x01:
      return KeyCode::S;
    case 0x02:
      return KeyCode::D;
    case 0x03:
      return KeyCode::F;
    case 0x04:
      return KeyCode::H;
    case 0x05:
      return KeyCode::G;
    case 0x06:
      return KeyCode::Z;
    case 0x07:
      return KeyCode::X;
    case 0x08:
      return KeyCode::C;
    case 0x09:
      return KeyCode::V;
    case 0x0B:
      return KeyCode::B;
    case 0x0C:
      return KeyCode::Q;
    case 0x0D:
      return KeyCode::W;
    case 0x0E:
      return KeyCode::E;
    case 0x0F:
      return KeyCode::R;
    case 0x10:
      return KeyCode::Y;
    case 0x11:
      return KeyCode::T;
    case 0x12:
      return KeyCode::Alpha1;
    case 0x13:
      return KeyCode::Alpha2;
    case 0x14:
      return KeyCode::Alpha3;
    case 0x15:
      return KeyCode::Alpha4;
    case 0x16:
      return KeyCode::Alpha6;
    case 0x17:
      return KeyCode::Alpha5;
    case 0x18:
      return KeyCode::Equals;
    case 0x19:
      return KeyCode::Alpha9;
    case 0x1A:
      return KeyCode::Alpha7;
    case 0x1B:
      return KeyCode::Minus;
    case 0x1C:
      return KeyCode::Alpha8;
    case 0x1D:
      return KeyCode::Alpha0;
    case 0x1E:
      return KeyCode::RightBracket;
    case 0x1F:
      return KeyCode::O;
    case 0x20:
      return KeyCode::U;
    case 0x21:
      return KeyCode::LeftBracket;
    case 0x22:
      return KeyCode::I;
    case 0x23:
      return KeyCode::P;
    case 0x24:
      return KeyCode::Return;
    case 0x25:
      return KeyCode::L;
    case 0x26:
      return KeyCode::J;
    case 0x27:
      return KeyCode::Quote;
    case 0x28:
      return KeyCode::K;
    case 0x29:
      return KeyCode::Semicolon;
    case 0x2A:
      return KeyCode::Backslash;
    case 0x2B:
      return KeyCode::Comma;
    case 0x2C:
      return KeyCode::Slash;
    case 0x2D:
      return KeyCode::N;
    case 0x2E:
      return KeyCode::M;
    case 0x2F:
      return KeyCode::Period;
    case 0x30:
      return KeyCode::Tab;
    case 0x31:
      return KeyCode::Space;
    case 0x32:
      return KeyCode::BackQuote;
    case 0x33:
      return KeyCode::Backspace;
    case 0x35:
      return KeyCode::Escape;
    case 0x60:
      return KeyCode::F5;
    case 0x61:
      return KeyCode::F6;
    case 0x62:
      return KeyCode::F7;
    case 0x63:
      return KeyCode::F3;
    case 0x64:
      return KeyCode::F8;
    case 0x65:
      return KeyCode::F9;
    case 0x67:
      return KeyCode::F11;
    case 0x69:
      return KeyCode::F13;
    case 0x6B:
      return KeyCode::F14;
    case 0x6D:
      return KeyCode::F10;
    case 0x6F:
      return KeyCode::F12;
    case 0x71:
      return KeyCode::F15;
    case 0x76:
      return KeyCode::F4;
    case 0x78:
      return KeyCode::F2;
    case 0x7A:
      return KeyCode::F1;
    case 0x72:
      return KeyCode::Help;
    case 0x73:
      return KeyCode::Home;
    case 0x74:
      return KeyCode::PageUp;
    case 0x75:
      return KeyCode::Delete;
    case 0x77:
      return KeyCode::End;
    case 0x79:
      return KeyCode::PageDown;
    case 0x7B:
      return KeyCode::LeftArrow;
    case 0x7C:
      return KeyCode::RightArrow;
    case 0x7D:
      return KeyCode::DownArrow;
    case 0x7E:
      return KeyCode::UpArrow;
    default:
      return KeyCode::None;
  }
}

// A flagsChanged event names the modifier that changed, but only the flag mask
// tells whether it went down or up.
static KeyCode TranslateAppKitModifierKeyCode(unsigned short key_code,
    uint32_t modifier_flags, bool* pressed) {
  KeyCode code = KeyCode::None;
  uint32_t mask = 0;

  switch (key_code) {
    case 0x36:
      code = KeyCode::RightCommand;
      mask = kNSEventModifierFlagCommand;
      break;
    case 0x37:
      code = KeyCode::LeftCommand;
      mask = kNSEventModifierFlagCommand;
      break;
    case 0x38:
      code = KeyCode::LeftShift;
      mask = kNSEventModifierFlagShift;
      break;
    case 0x39:
      code = KeyCode::CapsLock;
      mask = kNSEventModifierFlagCapsLock;
      break;
    case 0x3A:
      code = KeyCode::LeftAlt;
      mask = kNSEventModifierFlagOption;
      break;
    case 0x3B:
      code = KeyCode::LeftControl;
      mask = kNSEventModifierFlagControl;
      break;
    case 0x3C:
      code = KeyCode::RightShift;
      mask = kNSEventModifierFlagShift;
      break;
    case 0x3D:
      code = KeyCode::RightAlt;
      mask = kNSEventModifierFlagOption;
      break;
    case 0x3E:
      code = KeyCode::RightControl;
      mask = kNSEventModifierFlagControl;
      break;
    default:
      return KeyCode::None;
  }

  *pressed = (modifier_flags & mask) != 0;
  return code;
}

struct KeyboardInputSource::State {
  KeyboardSource source = KeyboardSource::GCKeyboard;
  id keyboard_connect_observer = nil;
  id event_monitor = nil;
};

KeyboardInputSource::KeyboardInputSource(KeyboardSource source)
    : state_(std::make_unique<State>()) {
  SetSource(source);
}

KeyboardInputSource::~KeyboardInputSource() {
  Teardown();
}

void KeyboardInputSource::SetSource(KeyboardSource source) {
  Teardown();
  state_->source = source;

  if (source == KeyboardSource::GCKeyboard) {
    SetupGameController();
  } else {
    SetupAppKit();
  }
}

KeyboardSource KeyboardInputSource::GetSource() const {
  return state_->source;
}

void KeyboardInputSource::Teardown() {
  if (state_->keyboard_connect_observer != nil) {
    [[NSNotificationCenter defaultCenter] removeObserver:state_->keyboard_connect_observer];
    state_->keyboard_connect_observer = nil;
  }

  if (GCKeyboard.coalescedKeyboard != nil) {
    GCKeyboard.coalescedKeyboard.keyboardInput.keyChangedHandler = nil;
  }

  if (state_->event_monitor != nil) {
    Class cls = NSClassFromString(@"NSEvent");
    SEL remove_selector = NSSelectorFromString(@"removeMonitor:");
    if (cls != nil && [cls respondsToSelector:remove_selector]) {
      ((void (*)(id, SEL, id))objc_msgSend)(cls, remove_selector, state_->event_monitor);
    }
    state_->event_monitor = nil;
  }
}

void KeyboardInputSource::SetupGameController() {
  auto attach = [this](GCKeyboard* keyboard) {
    keyboard.keyboardInput.keyChangedHandler = ^(GCKeyboardInput* input, GCControllerButtonInput* key, GCKeyCode gcKeyCode, BOOL pressed) {
      NotifyKeyChanged(TranslateGCKeyCode(gcKeyCode), pressed);
    };
  };

  if (GCKeyboard.coalescedKeyboard != nil) {
    attach(GCKeyboard.coalescedKeyboard);
  }

  // Kept so it can be removed when the source switches or the owner goes away.
  state_->keyboard_connect_observer =
      [[NSNotificationCenter defaultCenter] addObserverForName:GCKeyboardDidConnectNotification
                                                        object:nil
                                                         queue:[NSOperationQueue mainQueue]
                                                    usingBlock:^(NSNotification* notification) {
                                                      if ([notification.object isKindOfClass:[GCKeyboard class]]) {
                                                        attach((GCKeyboard*)notification.object);
                                                      }
                                                    }];
}

void KeyboardInputSource::SetupAppKit() {
  // The NSEvent stream only exists on macOS; everywhere else the GameController
  // keyboard is the only mechanism.
  if (!PlatformUtils::IsMac()) {
    return;
  }

  Class cls = NSClassFromString(@"NSEvent");
  if (cls == nil) {
    return;
  }

  SEL add_selector = NSSelectorFromString(@"addLocalMonitorForEventsMatchingMask:handler:");
  if (![cls respondsToSelector:add_selector]) {
    return;
  }

  SEL sel_type = sel_registerName("type");
  SEL sel_key_code = sel_registerName("keyCode");
  SEL sel_modifier_flags = sel_registerName("modifierFlags");

  uint64_t mask = kNSEventMaskKeyDown | kNSEventMaskKeyUp | kNSEventMaskFlagsChanged;
  auto add_monitor = reinterpret_cast<id (*)(id, SEL, uint64_t, id)>(objc_msgSend);
  state_->event_monitor = add_monitor(cls, add_selector, mask, ^NSObject*(NSObject* event) {
    NSUInteger type = ((NSUInteger (*)(id, SEL))objc_msgSend)(event, sel_type);
    unsigned short key_code = ((unsigned short (*)(id, SEL))objc_msgSend)(event, sel_key_code);

    if (type == kNSEventTypeFlagsChanged) {
      uint32_t modifier_flags = (uint32_t)((NSUInteger (*)(id, SEL))objc_msgSend)(event, sel_modifier_flags);
      bool pressed = false;
      KeyCode code = TranslateAppKitModifierKeyCode(key_code, modifier_flags, &pressed);
      if (code != KeyCode::None) {
        NotifyKeyChanged(code, pressed);
      }
    } else if (type == kNSEventTypeKeyDown || type == kNSEventTypeKeyUp) {
      KeyCode code = TranslateAppKitKeyCode(key_code);
      if (code != KeyCode::None) {
        NotifyKeyChanged(code, type == kNSEventTypeKeyDown);
      }
    }

    return event;
  });
}

}  // namespace unideskinput
