#pragma once

#include <cstdint>
#include <string>

namespace il2cpp::core::UnityEngine {

struct Vector2 {
  float x, y;
};

struct Vector3 {
  float x, y, z;
};

enum TouchPhase {
  Began = 0,
  Moved = 1,
  Stationary = 2,
  Ended = 3,
  Canceled = 4,
};

struct Touch {
  int m_FingerId;
  Vector2 m_Position;
  Vector2 m_RawPosition;
  Vector2 m_PositionDelta;
  float m_TimeDelta;
  int m_TapCount;
  int m_Phase;
  int m_Type;
  float m_Pressure;
  float m_maximumPossiblePressure;
  float m_Radius;
  float m_RadiusVariance;
  float m_AltitudeAngle;
  float m_AzimuthAngle;
};

// Use packed to prevent compiler aligning it with 8 bytes
struct InputEvent {
  int32_t type;
  uint16_t sizeInBytes;
  uint16_t deviceId;
  double time;
  int32_t eventId;
} __attribute__((packed));

struct InputEventPtr {
  InputEvent* m_EventPtr;
};

struct StateEvent {
  InputEvent baseEvent;
  int32_t stateFormat;
  uint8_t stateData[1];
};

struct MouseState {
  static constexpr int kMaxMouseButtonCount = 5;
  float positon[2];
  float delta[2];
  float scroll[2];
  uint16_t buttons;
  uint16_t display_index;
  uint16_t click_count;

  void SetButton(int button, bool state) {
    uint32_t bit = 1U << button;
    if (state)
      buttons |= (uint16_t)bit;
    else
      buttons &= (uint16_t)~bit;
  }
};

struct KeyboardState {
  static constexpr int kMaxKeyCount = 106;
  uint8_t keys[(kMaxKeyCount + 7) / 8];

  void SetKey(int key, bool state) {
    int byteOffset = key >> 3;
    int bitOffset = key & 7;
    if (state)
      keys[byteOffset] |= (uint8_t)(1U << bitOffset);
    else
      keys[byteOffset] &= (uint8_t)~(1U << bitOffset);
  }
};

enum class RuntimePlatform {
  OSXPlayer = 1,
  WindowsPlayer = 2,
  IPhonePlayer = 8,
  Android = 11,
  LinuxPlayer = 13,
};

}  // namespace il2cpp::core::UnityEngine

namespace il2cpp::core {

// Interface the upper layers talk to. Implement it directly when a game needs
// its own IL2CPP plumbing; the shipped game runtimes derive from
// Il2CppRuntimeBase instead.
class Il2CppRuntime {
 public:
  virtual ~Il2CppRuntime() = default;
  virtual bool Connect() = 0;
  virtual bool IsReady() = 0;
  virtual bool CanResolveInternalCalls() const = 0;
  virtual void* GetMethodPointer_UnityEngine_Input_GetMousePresent() = 0;
  virtual void* GetMethodPointer_UnityEngine_Input_GetMousePosition() = 0;
  virtual void* GetMethodPointer_UnityEngine_Input_GetMouseScrollDelta() = 0;
  virtual void* GetMethodPointer_UnityEngine_Input_GetAxis() = 0;
  virtual void* GetMethodPointer_UnityEngine_Input_GetAxisRaw() = 0;
  virtual void* GetMethodPointer_UnityEngine_Input_GetTouchCount() = 0;
  virtual void* GetMethodPointer_UnityEngine_Input_GetTouch() = 0;
  virtual void* GetMethodPointer_UnityEngine_Cursor_SetVisible() = 0;
  virtual void* GetMethodPointer_UnityEngine_Cursor_SetLockState() = 0;
  virtual void* GetMethodPointer_UnityEngine_Cursor_GetVisible() = 0;
  virtual void* GetMethodPointer_UnityEngine_Cursor_GetLockState() = 0;
  virtual void* UnityEngine_InputSystem_AddDevice(const char* layout) = 0;
  virtual void UnityEngine_StateEvent_From(void* device,
      UnityEngine::InputEventPtr* event_ptr) = 0;
  virtual void UnityEngine_InputSystem_QueueEvent(
      UnityEngine::InputEventPtr event_ptr) = 0;
  virtual int UnityEngine_Screen_GetWidth() = 0;
  virtual int UnityEngine_Screen_GetHeight() = 0;
  virtual void* Il2CppString_New(const char* str) = 0;
  virtual int Il2CppString_GetLength(void* str) = 0;
  virtual char16_t* Il2CppString_GetChars(void* str) = 0;
};

// Default implementation over the il2cpp_* entry points.
class Il2CppRuntimeBase : public Il2CppRuntime {
 public:
  explicit Il2CppRuntimeBase(std::string unity_library_path);
  bool Connect() override;
  bool IsReady() override;
  intptr_t GetBaseAddress();
  bool CanResolveInternalCalls() const override;
  void* GetMethodPointer_UnityEngine_Input_GetMousePresent() override;
  void* GetMethodPointer_UnityEngine_Input_GetMousePosition() override;
  void* GetMethodPointer_UnityEngine_Input_GetMouseScrollDelta() override;
  void* GetMethodPointer_UnityEngine_Input_GetAxis() override;
  void* GetMethodPointer_UnityEngine_Input_GetAxisRaw() override;
  void* GetMethodPointer_UnityEngine_Input_GetTouchCount() override;
  void* GetMethodPointer_UnityEngine_Input_GetTouch() override;
  void* GetMethodPointer_UnityEngine_Cursor_SetVisible() override;
  void* GetMethodPointer_UnityEngine_Cursor_SetLockState() override;
  void* GetMethodPointer_UnityEngine_Cursor_GetVisible() override;
  void* GetMethodPointer_UnityEngine_Cursor_GetLockState() override;
  void* UnityEngine_InputSystem_AddDevice(const char* layout) override;
  void UnityEngine_StateEvent_From(void* device,
      UnityEngine::InputEventPtr* event_ptr) override;
  void UnityEngine_InputSystem_QueueEvent(
      UnityEngine::InputEventPtr event_ptr) override;
  int UnityEngine_Screen_GetWidth() override;
  int UnityEngine_Screen_GetHeight() override;
  void* Il2CppString_New(const char* str) override;
  int Il2CppString_GetLength(void* str) override;
  char16_t* Il2CppString_GetChars(void* str) override;

 private:
  std::string unity_library_path_;
};

}  // namespace il2cpp::core
