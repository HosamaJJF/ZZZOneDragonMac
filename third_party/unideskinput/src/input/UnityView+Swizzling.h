#import <Foundation/Foundation.h>
#import <UIKit/UIKit.h>

@interface NSObject (UnityViewSwizzling)

- (void)swizzleInstanceMethod:(SEL)origSelector withMethod:(SEL)newSelector;

@end

namespace unideskinput {

void HandleUnityViewTouches(
    UIView* view,
    NSSet<UITouch*>* touches,
    UIEvent* event,
    UITouchPhase fallback_phase,
    void (^forward_original)(NSSet<UITouch*>*));

void ResetDirectTouchTrackingForTest();

}  // namespace unideskinput
