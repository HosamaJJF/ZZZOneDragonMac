#include "input/UnityView+Swizzling.h"

#include <dispatch/dispatch.h>

#import <UIKit/UIKit.h>
#import <objc/message.h>
#import <objc/runtime.h>

#include "input/cursor.h"

using namespace unideskinput;

@implementation NSObject (UnityViewSwizzling)

- (void)swizzleInstanceMethod:(SEL)origSelector withMethod:(SEL)newSelector {
  Class cls = [self class];
  // If current class doesn't exist selector, then get super
  Method originalMethod = class_getInstanceMethod(cls, origSelector);
  Method swizzledMethod = class_getInstanceMethod(cls, newSelector);

  // Add selector if it doesn't exist, implement append with method
  if (class_addMethod(cls,
          origSelector,
          method_getImplementation(swizzledMethod),
          method_getTypeEncoding(swizzledMethod))) {
    // Replace class instance method, added if selector not exist
    // For class cluster, it always adds new selector here
    class_replaceMethod(cls,
        newSelector,
        method_getImplementation(originalMethod),
        method_getTypeEncoding(originalMethod));
  } else {
    // SwizzleMethod maybe belongs to super
    class_replaceMethod(cls,
        newSelector,
        class_replaceMethod(cls,
            origSelector,
            method_getImplementation(swizzledMethod),
            method_getTypeEncoding(swizzledMethod)),
        method_getTypeEncoding(originalMethod));
  }
}

static NSArray* keyCommandsReplacement;

static NSArray* createKeyCommandsReplacement() {
  NSString* baseLayout = @"1234567890-=qwertyuiop[]asdfghjkl;'\\`zxcvbnm,./!@#$%^&*()_+{}:\"|<>?~ \t\r\b\\";
  NSString* numpadLayout = @"1234567890-=*+/.\r";
  NSString* upperCaseLetters = @"QWERTYUIOPASDFGHJKLZXCVBNM";

  NSMutableArray* commands = [NSMutableArray array];

  void (^addKey)(NSString* keyName, UIKeyModifierFlags modifierFlags) = ^(NSString* keyName, UIKeyModifierFlags modifierFlags) {
    UIKeyCommand* command = [UIKeyCommand keyCommandWithInput:keyName modifierFlags:modifierFlags action:@selector(UnideskInput_UnityView_handleCommand:)];
    [commands addObject:command];
  };

  for (NSInteger i = 0; i < baseLayout.length; ++i) {
    NSString* input = [baseLayout substringWithRange:NSMakeRange(i, 1)];
    addKey(input, kNilOptions);
  }
  for (NSInteger i = 0; i < numpadLayout.length; ++i) {
    NSString* input = [numpadLayout substringWithRange:NSMakeRange(i, 1)];
    addKey(input, UIKeyModifierNumericPad);
  }
  for (NSInteger i = 0; i < upperCaseLetters.length; ++i) {
    NSString* input = [upperCaseLetters substringWithRange:NSMakeRange(i, 1)];
    addKey(input, UIKeyModifierShift);
  }

  // pageUp, pageDown
  addKey(UIKeyInputPageUp, kNilOptions);
  addKey(UIKeyInputPageDown, kNilOptions);

  // up, down, left, right, esc
  addKey(UIKeyInputUpArrow, kNilOptions);
  addKey(UIKeyInputDownArrow, kNilOptions);
  addKey(UIKeyInputLeftArrow, kNilOptions);
  addKey(UIKeyInputRightArrow, kNilOptions);
  addKey(UIKeyInputEscape, kNilOptions);

  // F1-F12
  addKey(UIKeyInputF1, kNilOptions);
  addKey(UIKeyInputF2, kNilOptions);
  addKey(UIKeyInputF3, kNilOptions);
  addKey(UIKeyInputF4, kNilOptions);
  addKey(UIKeyInputF5, kNilOptions);
  addKey(UIKeyInputF6, kNilOptions);
  addKey(UIKeyInputF7, kNilOptions);
  addKey(UIKeyInputF8, kNilOptions);
  addKey(UIKeyInputF9, kNilOptions);
  addKey(UIKeyInputF10, kNilOptions);
  addKey(UIKeyInputF11, kNilOptions);
  addKey(UIKeyInputF12, kNilOptions);

  // caps Lock, shift, control, option, command
  addKey(@"", UIKeyModifierAlphaShift);
  addKey(@"", UIKeyModifierShift);
  addKey(@"", UIKeyModifierControl);
  addKey(@"", UIKeyModifierAlternate);
  addKey(@"", UIKeyModifierCommand);

  return commands;
}

static bool hasFirstResponderInHierarchy(UIView* view) {
  if (view.isFirstResponder) {
    return true;
  }

  for (UIView* subview in view.subviews) {
    if (hasFirstResponderInHierarchy(subview)) {
      return true;
    }
  }

  return false;
}

static bool isTextInputKeyboardVisible() {
  Class keyboard_delegate_class = objc_getClass("KeyboardDelegate");
  if (keyboard_delegate_class == nullptr) {
    return false;
  }

  id keyboard_delegate = ((id (*)(id, SEL))objc_msgSend)(keyboard_delegate_class, sel_registerName("Instance"));
  if (keyboard_delegate == nil) {
    return false;
  }

  NSUInteger status = ((NSUInteger (*)(id, SEL))objc_msgSend)(keyboard_delegate, sel_registerName("status"));
  return status == 0;
}

- (NSArray*)UnideskInput_UnityView_keyCommands {
  if (isTextInputKeyboardVisible() || hasFirstResponderInHierarchy((UIView*)self)) {
    return nil;
  }
  if (keyCommandsReplacement == nil) {
    keyCommandsReplacement = createKeyCommandsReplacement();
  }
  return keyCommandsReplacement;
}

- (void)UnideskInput_UnityView_handleCommand:(id)command {
}

- (void)UnideskInput_UnityView_touchesBegan:(NSSet*)touches withEvent:(UIEvent*)event {
}

- (void)UnideskInput_UnityView_touchesEnded:(NSSet*)touches withEvent:(UIEvent*)event {
}

- (void)UnideskInput_UnityView_touchesCancelled:(NSSet*)touches withEvent:(UIEvent*)event {
}

- (void)UnideskInput_UnityView_touchesMoved:(NSSet*)touches withEvent:(UIEvent*)event {
}

- (BOOL)UnideskInput_UnityView_prefersPointerLocked {
  return !Cursor::IsVisible();
}

@end

__attribute__((visibility("hidden")))
@interface UnityViewSwizzleLoader : NSObject
@end

@implementation UnityViewSwizzleLoader

+ (void)load {
  // Wait for UnityView to be loaded
  dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
    Class cls;

    while ((cls = objc_getClass("UnityView")) == nil) {
      [NSThread sleepForTimeInterval:0.1];
    }

    dispatch_async(dispatch_get_main_queue(), ^{
      [self swizzle];
    });
  });
}

+ (void)swizzle {
  // Disable legacy keyboard handler and the alert sound of unhandled keys.
  [objc_getClass("UnityView") swizzleInstanceMethod:sel_getUid("keyCommands") withMethod:@selector(UnideskInput_UnityView_keyCommands)];

  // Disable touch inputs
  [objc_getClass("UnityView") swizzleInstanceMethod:@selector(touchesBegan:withEvent:) withMethod:@selector(UnideskInput_UnityView_touchesBegan:withEvent:)];
  [objc_getClass("UnityView") swizzleInstanceMethod:@selector(touchesEnded:withEvent:) withMethod:@selector(UnideskInput_UnityView_touchesEnded:withEvent:)];
  [objc_getClass("UnityView") swizzleInstanceMethod:@selector(touchesCancelled:withEvent:) withMethod:@selector(UnideskInput_UnityView_touchesCancelled:withEvent:)];
  [objc_getClass("UnityView") swizzleInstanceMethod:@selector(touchesMoved:withEvent:) withMethod:@selector(UnideskInput_UnityView_touchesMoved:withEvent:)];

  // Supports iOS pointer lock
  [objc_getClass("UnityViewControllerBase") swizzleInstanceMethod:@selector(prefersPointerLocked) withMethod:@selector(UnideskInput_UnityView_prefersPointerLocked)];
}

@end
