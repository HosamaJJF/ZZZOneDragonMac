#pragma once

#include <mach/mach.h>

#include <cstddef>
#include <cstdint>

namespace unideskinput {

class MemoryUtils {
 public:
  static void WriteMemory(void* address, uint8_t* data, size_t length);
  static bool GetPageProt(void* address, vm_prot_t* prot);
  static bool SetPageProt(void* address, vm_prot_t prot);
};

}  // namespace unideskinput
