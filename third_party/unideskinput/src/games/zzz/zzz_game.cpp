#include "games/zzz/zzz_game.h"

#include <cstring>
#include <string>
#include <vector>

#include "input/input_manager.h"
#include "input/handler/mouse_to_touch_input_handler.h"
#include "utils/aarch64.h"
#include "utils/assemble_utils.h"
#include "utils/log.h"
#include "utils/memory_utils.h"
#include "utils/platform_utils.h"
#include "utils/unity_utils.h"

namespace unideskinput {

ZZZGame::ZZZGame() {
  SetIsHoyoGame(true);
  SetStartupDelay(0.0f);
  SetIl2CppRuntime(std::make_unique<ZZZIl2CppRuntime>(GetUnityLibraryPath()));
  il2cpp_ = GetIl2CppRuntime<ZZZIl2CppRuntime>();
}

bool ZZZGame::MatchesBundleId(const char* bundle_id) {
  return strcmp(bundle_id, "com.miHoYo.Nap") == 0 ||
      strcmp(bundle_id, "com.HoYoverse.Nap") == 0;
}

void ZZZGame::InitializeInput() {
  InputConfiguration configuration;
  configuration.enable_input_system_input = true;
  configuration.enable_legacy_input = true;
  configuration.enable_legacy_keyboard = false;
  InputManager::GetInstance().Initialize(il2cpp_, configuration);
  InputManager::GetInstance().AddInputHandler(
      std::make_unique<MouseToTouchInputHandler>(
          il2cpp_, GetTouchCallers(), -252));
}

void ZZZGame::InitializePCMode() {
  SetupLayoutPlatformSetting();
  SetupKeyboardBindingSetting();
  LogInfo("zzz: pc mode setup complete");
}

void ZZZGame::SetupLayoutPlatformSetting() {
  void* func = il2cpp_->GetMethodPointer_LayoutPlatformSettingContext_IsShowOnUIInner();
  if (func == nullptr) {
    return;
  }

  if (!PatchLayoutPlatformSetting(func)) {
    LogError("zzz: LayoutPlatformSettingContext.IsShowOnUIInner patch failed!");
  }
}

// TODO: a hook with a trampoline would be simpler here.
bool ZZZGame::PatchLayoutPlatformSetting(void* func) {
  uint32_t* p = reinterpret_cast<uint32_t*>(func);

  int setting_platform_check = 0;
  int layout_platform_check = 0;
  uint32_t* first_tbnz = nullptr;
  uint32_t* second_tbnz = nullptr;

  while (!aarch64::IsRet(*p)) {
    // MOV W0, #0; MOV W1, #1; BL
    if (*p == 0x52800000 && *(p + 1) == 0x52800021 && aarch64::IsBl(*(p + 2))) {
      setting_platform_check++;
      p += 3;
      continue;
    }

    if (setting_platform_check == 2) {
      // MOV X0, X20; BL; TBNZ
      if (*p == 0xAA1403E0 && aarch64::IsBl(*(p + 1)) && aarch64::IsTbnz(*(p + 2))) {
        layout_platform_check++;
        if (layout_platform_check == 1) {
          first_tbnz = p + 2;
        } else if (layout_platform_check == 2) {
          second_tbnz = p + 2;
        }
        p += 3;
        continue;
      }
    }

    p++;
  }

  if (first_tbnz == nullptr || second_tbnz == nullptr) {
    return false;
  }

  // The first TBNZ jumps to "return false" while the second jumps to
  // "return true"; retarget the first to the second's target so it returns true.
  uintptr_t target = aarch64::GetTbnzTarget(second_tbnz);
  uint32_t new_instruction = aarch64::SetTbnzTarget(first_tbnz, target);
  uint8_t data[sizeof(new_instruction)];
  memcpy(data, &new_instruction, sizeof(new_instruction));
  MemoryUtils::WriteMemory(first_tbnz, data, sizeof(data));

  return true;
}

void ZZZGame::SearchByteSequences() {
  if (byte_sequences_searched_) {
    return;
  }
  byte_sequences_searched_ = true;

  std::string path = GetUnityLibraryPath();

  std::vector<std::vector<uint8_t>> patterns;
  patterns.push_back(std::vector<uint8_t>{
      0x9F, 0x0E, 0x00, 0x71, 0xEC, 0x00, 0x00, 0x54,
      0x88, 0x0A, 0x00, 0x51, 0x1F, 0x09, 0x00, 0x71,
      0x82, 0x01, 0x00, 0x54, 0x7F, 0x22, 0x00, 0x71,
      0x81, 0x01, 0x00, 0x54, 0x18, 0x00, 0x00, 0x14});
  patterns.push_back(std::vector<uint8_t>{
      0x8A, 0x01, 0x80, 0x52, 0x28, 0x21, 0x2A, 0x9B, 0x89, 0x1F, 0x80, 0x12});

  std::vector<int> offsets = PlatformUtils::SearchBytesInFile(path.c_str(), patterns);
  keyboard_binding_offset_ = offsets[0];
  input_proxy_offset_ = offsets[1];
}

void ZZZGame::SetupKeyboardBindingSetting() {
  SearchByteSequences();

  int offset = keyboard_binding_offset_;
  if (offset < 0) {
    LogError("zzz: cannot find byte sequence of keyboard binding settings");
    return;
  }

  // Change CMP W19, #8 to MOV X0, #0.
  // Force SystemSettingType == KeyboardBindingSetting(8) to false so the game
  // won't hide keyboard binding settings.
  void* target = reinterpret_cast<void*>(il2cpp_->GetBaseAddress() + offset + 0x14);
  uint8_t instruction[] = {0x00, 0x00, 0x80, 0xD2};
  MemoryUtils::WriteMemory(target, instruction, sizeof(instruction));
}

std::vector<TouchCallerInfo> ZZZGame::GetTouchCallers() {
  SearchByteSequences();

  std::vector<TouchCallerInfo> callers;

  int offset = input_proxy_offset_;
  if (offset >= 0) {
    callers.push_back({il2cpp_->GetBaseAddress() + offset - 0x230, 1024, 0});
  } else {
    LogError("zzz: cannot find byte sequence of input proxy class");
  }

  return callers;
}

}  // namespace unideskinput
