#import <Foundation/Foundation.h>

@interface NSObject (UnityViewSwizzling)

- (void)swizzleInstanceMethod:(SEL)origSelector withMethod:(SEL)newSelector;

@end
