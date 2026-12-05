#include "settings/plugin_settings_strings.h"

#import <Foundation/Foundation.h>

#include <cstddef>

namespace unideskinput {

namespace {

// One table per language, in SettingsString order. A new language is a new
// table plus a branch in SelectLanguageStrings(), so the other tables stay
// untouched.

const char* const kSimplifiedChineseStrings[] = {
    "键鼠插件",
    "键盘输入源：",
    "鼠标输入源：",
    "滚轮输入源：",
    "镜头水平灵敏度：",
    "镜头垂直灵敏度：",
    "镜头垂直翻转：",
    "滚轮灵敏度（显示鼠标时）：",
    "滚轮灵敏度（隐藏鼠标时）：",
    "恢复默认",
};

const char* const kTraditionalChineseStrings[] = {
    "鍵鼠插件",
    "鍵盤輸入源：",
    "滑鼠輸入源：",
    "滾輪輸入源：",
    "鏡頭水平靈敏度：",
    "鏡頭垂直靈敏度：",
    "鏡頭垂直翻轉：",
    "滾輪靈敏度（顯示滑鼠時）：",
    "滾輪靈敏度（隱藏滑鼠時）：",
    "恢復預設",
};

const char* const kEnglishStrings[] = {
    "Keyboard & Mouse",
    "Keyboard source:",
    "Mouse source:",
    "Scroll source:",
    "Camera horizontal sensitivity:",
    "Camera vertical sensitivity:",
    "Invert camera vertically:",
    "Scroll sensitivity (mouse visible):",
    "Scroll sensitivity (mouse hidden):",
    "Restore Defaults",
};

constexpr std::size_t kStringCount = static_cast<std::size_t>(SettingsString::Count);

static_assert(sizeof(kSimplifiedChineseStrings) / sizeof(kSimplifiedChineseStrings[0]) ==
        kStringCount,
    "the Simplified Chinese table must cover every SettingsString");
static_assert(sizeof(kTraditionalChineseStrings) / sizeof(kTraditionalChineseStrings[0]) ==
        kStringCount,
    "the Traditional Chinese table must cover every SettingsString");
static_assert(sizeof(kEnglishStrings) / sizeof(kEnglishStrings[0]) == kStringCount,
    "the English table must cover every SettingsString");

const char* const* SelectLanguageStrings() {
  NSString* language = NSLocale.preferredLanguages.firstObject;
  if ([language hasPrefix:@"zh-Hant"] || [language hasPrefix:@"zh-TW"] ||
      [language hasPrefix:@"zh-HK"] || [language hasPrefix:@"zh-MO"]) {
    return kTraditionalChineseStrings;
  }
  if ([language hasPrefix:@"zh"]) {
    return kSimplifiedChineseStrings;
  }
  return kEnglishStrings;
}

}  // namespace

const char* GetSettingsString(SettingsString string) {
  static const char* const* strings = SelectLanguageStrings();
  return strings[static_cast<std::size_t>(string)];
}

}  // namespace unideskinput
