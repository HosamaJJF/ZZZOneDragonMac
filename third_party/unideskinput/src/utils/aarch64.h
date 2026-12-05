#pragma once

#include <cstdint>
#include <cstring>
#include <vector>

namespace unideskinput::aarch64 {

// Wildcard for the register parameters below.
inline constexpr int kAny = -1;

inline bool IsB(uint32_t inst) {
  return (inst & 0xFC000000) == 0x14000000;
}

inline bool IsBl(uint32_t inst) {
  return (inst & 0xFC000000) == 0x94000000;
}

inline bool IsAdd(uint32_t inst, int rd = kAny, int rn = kAny) {
  return (inst & 0xFF800000) == 0x91000000 &&
      (rn == kAny || ((inst >> 5) & 0x1F) == rn) &&
      (rd == kAny || (inst & 0x1F) == rd);
}

inline bool IsAdrp(uint32_t inst, int rd = kAny) {
  return (inst & 0x9F000000) == 0x90000000 &&
      (rd == kAny || (inst & 0x1F) == rd);
}

inline bool IsAdr(uint32_t inst, int rd = kAny) {
  return (inst & 0x9F000000) == 0x10000000 &&
      (rd == kAny || (inst & 0x1F) == rd);
}

// LDR (immediate), Unsigned offset
inline bool IsLdr(uint32_t inst, int rt = kAny, int rn = kAny) {
  return (inst & 0xFFC00000) == 0xF9400000 &&
      (rn == kAny || ((inst >> 5) & 0x1F) == rn) &&
      (rt == kAny || (inst & 0x1F) == rt);
}

inline bool IsAdrpLdr(uint32_t* p, int rd = kAny) {
  return IsAdrp(*p, rd) && IsLdr(*(p + 1), kAny, rd);
}

inline bool IsAdrl(uint32_t* p, int rd = kAny) {
  return IsAdrp(*p, rd) && IsAdd(*(p + 1), rd, rd);
}

inline bool IsStpPreIndex(uint32_t inst, int rt = kAny, int rt2 = kAny, int rn = kAny) {
  return (inst & 0xFFC00000) == 0xA9800000 &&
      (rt2 == kAny || ((inst >> 10) & 0x1F) == rt2) &&
      (rn == kAny || ((inst >> 5) & 0x1F) == rn) &&
      (rt == kAny || (inst & 0x1F) == rt);
}

inline bool IsRet(uint32_t inst) {
  return inst == 0xD65F03C0;
}

inline bool IsTbnz(uint32_t inst) {
  return (inst & 0x7F000000) == 0x37000000;
}

inline uintptr_t GetTbnzTarget(uint32_t* p) {
  uint32_t inst = *p;
  int32_t imm14 = (inst >> 5) & 0x3FFF;

  // Sign extend 14-bit immediate
  if (imm14 & 0x2000)
    imm14 |= ~0x3FFF;

  uintptr_t pc = reinterpret_cast<uintptr_t>(p);
  return pc + (imm14 << 2);
}

inline uint32_t SetTbnzTarget(uint32_t* p, uintptr_t target) {
  uintptr_t pc = reinterpret_cast<uintptr_t>(p);
  int32_t imm14 = (int32_t)((target - pc) / 4);

  uint32_t inst = *p;
  uint32_t new_inst = (inst & ~(0x3FFFu << 5)) | (((uint32_t)imm14 & 0x3FFFu) << 5);
  return new_inst;
}

inline uint32_t* GetBranchTarget(uint32_t* p) {
  uint32_t inst = *p;
  int64_t imm26 = inst & 0x03FFFFFF;

  // Sign-extend imm26
  if (imm26 & 0x02000000)
    imm26 |= ~0x03FFFFFFLL;

  uintptr_t pc = reinterpret_cast<uintptr_t>(p);
  uintptr_t target = pc + (imm26 << 2);
  return reinterpret_cast<uint32_t*>(target);
}

inline uintptr_t GetAdrTarget(uint32_t* p) {
  uint32_t inst = *p;
  uint64_t immlo = (inst >> 29) & 0x3;
  uint64_t immhi = (inst >> 5) & 0x7FFFF;
  int64_t imm21 = (immhi << 2) | immlo;

  // Sign extend 21-bit immediate
  if (imm21 & (1LL << 20))
    imm21 |= ~((1LL << 21) - 1);

  uintptr_t pc = reinterpret_cast<uintptr_t>(p);
  return pc + imm21;
}

inline uintptr_t GetAdrpTarget(uint32_t* p) {
  uint32_t inst = *p;
  uint64_t immlo = (inst >> 29) & 0x3;
  uint64_t immhi = (inst >> 5) & 0x7FFFF;
  int64_t imm21 = (immhi << 2) | immlo;

  // Sign extend 21-bit immediate
  if (imm21 & (1LL << 20))
    imm21 |= ~((1LL << 21) - 1);

  uintptr_t pc = reinterpret_cast<uintptr_t>(p);
  return (pc & ~0xFFFULL) + (imm21 << 12);
}

inline uint32_t GetAddImmediate(uint32_t inst) {
  uint32_t imm12 = (inst >> 10) & 0xFFF;
  uint32_t shift = (inst >> 22) & 0x1;

  if (shift)
    imm12 <<= 12;

  return imm12;
}

inline uint32_t GetLdrImmediate(uint32_t inst) {
  uint32_t imm12 = (inst >> 10) & 0xFFF;
  uint32_t size = (inst >> 30) & 0x3;
  return imm12 << size;
}

inline void* GetAdrlTarget(uint32_t* p) {
  uintptr_t page = GetAdrpTarget(p);
  uint32_t pageoff = GetAddImmediate(*(p + 1));
  return reinterpret_cast<void*>(page + pageoff);
}

inline const char* GetAdrlString(uint32_t* p) {
  void* target = GetAdrlTarget(p);
  return reinterpret_cast<const char*>(target);
}

inline void* GetAdrpLdrTarget(uint32_t* p) {
  uintptr_t page = GetAdrpTarget(p);
  uint32_t pageoff = GetLdrImmediate(*(p + 1));
  return reinterpret_cast<void*>(page + pageoff);
}

// Returns the ADRL instruction whose string argument starts with prefix.
inline uint32_t* FindAdrlString(uint32_t* p, const char* prefix) {
  const size_t prefix_length = strlen(prefix);

  while (!IsRet(*p)) {
    if (IsAdrl(p)) {
      const char* target = GetAdrlString(p);
      if (strncmp(target, prefix, prefix_length) == 0) {
        return p;
      }
    }
    p++;
  }

  return nullptr;
}

// Encodes "BL target" at addr, or 0 when the target is out of branch range.
inline uint32_t BuildBl(void* addr, void* target) {
  const intptr_t offset = reinterpret_cast<intptr_t>(target) - reinterpret_cast<intptr_t>(addr);

  if (offset % 4 != 0) return 0;

  const int32_t imm26 = static_cast<int32_t>(offset / 4);
  if (imm26 < -(1LL << 25) || imm26 > (1LL << 25) - 1) return 0;

  return 0x94000000 | imm26;
}

// Encodes "ADRP rd, addr; ADD rd, rd, target" as a {adrp, add} pair.
inline std::vector<uint32_t> BuildAdrpAdd(int rd, intptr_t addr, intptr_t target) {
  const int64_t from_page = addr & ~0xFFFull;
  const int64_t to_page = target & ~0xFFFull;
  const int64_t pages = (to_page - from_page) / 4096;

  const uint32_t u = static_cast<uint32_t>(pages);
  const uint32_t immlo = pages & 0x3u;
  const uint32_t immhi = (u >> 2) & 0x7FFFFu;

  const uint32_t adrp = 0x90000000u | (immlo << 29) | (immhi << 5) | rd;
  const uint32_t add = 0x91000000u | (static_cast<uint32_t>(target) & 0xFFFu) << 10 | (rd << 5) | rd;

  return {adrp, add};
}

// Encodes "BR rn".
inline uint32_t BuildBr(int rn) {
  return 0xD61F0000u | (static_cast<uint32_t>(rn) << 5);
}

}  // namespace unideskinput::aarch64
