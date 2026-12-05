#include "utils/memory_utils.h"

#include <libkern/OSCacheControl.h>
#include <mach/mach.h>
#include <unistd.h>

#include <cstring>

namespace unideskinput {

static void WriteMemoryByRange(intptr_t begin, intptr_t end,
    const uint8_t* data) {
  void* address = reinterpret_cast<void*>(begin);

  vm_prot_t orig_prot;
  if (!MemoryUtils::GetPageProt(address, &orig_prot)) {
    return;
  }

  if (!MemoryUtils::SetPageProt(address,
          VM_PROT_READ | VM_PROT_WRITE | VM_PROT_COPY)) {
    return;
  }

  memcpy(address, data, end - begin);

  MemoryUtils::SetPageProt(address, orig_prot);
}

void MemoryUtils::WriteMemory(void* address, uint8_t* data, size_t length) {
  if (address == nullptr || data == nullptr || length == 0) {
    return;
  }

  const intptr_t begin = reinterpret_cast<intptr_t>(address);
  const intptr_t end = begin + static_cast<intptr_t>(length);
  const intptr_t page_size = static_cast<intptr_t>(getpagesize());

  // A write may span more than two pages, so patch it page by page.
  for (intptr_t chunk_begin = begin; chunk_begin < end;) {
    const intptr_t page_end = (chunk_begin / page_size + 1) * page_size;
    const intptr_t chunk_end = end < page_end ? end : page_end;
    WriteMemoryByRange(chunk_begin, chunk_end, data + (chunk_begin - begin));
    chunk_begin = chunk_end;
  }

  // The instruction cache is not coherent with the data cache on arm64, so
  // discard the stale instructions after the new ones are in place.
  sys_icache_invalidate(address, length);
}

bool MemoryUtils::GetPageProt(void* address, vm_prot_t* prot) {
  vm_address_t addr = reinterpret_cast<vm_address_t>(address);
  vm_size_t size = 0;
  vm_region_basic_info_data_64_t info{};
  mach_msg_type_number_t info_count = VM_REGION_BASIC_INFO_COUNT_64;
  mach_port_t object_name = MACH_PORT_NULL;

  kern_return_t kr = vm_region_64(
      mach_task_self(),
      &addr,
      &size,
      VM_REGION_BASIC_INFO_64,
      reinterpret_cast<vm_region_info_t>(&info),
      &info_count,
      &object_name);

  if (kr != KERN_SUCCESS) {
    return false;
  }

  *prot = info.protection;
  return true;
}

bool MemoryUtils::SetPageProt(void* address, vm_prot_t prot) {
  vm_size_t page_size = static_cast<vm_size_t>(getpagesize());
  vm_address_t page =
      reinterpret_cast<vm_address_t>(address) & ~(page_size - 1);

  kern_return_t kr = vm_protect(
      mach_task_self(),
      page,
      page_size,
      false,
      prot);
  return kr == KERN_SUCCESS;
}

}  // namespace unideskinput
