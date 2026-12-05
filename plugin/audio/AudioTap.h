#pragma once

#include <cstdint>

#ifdef __cplusplus
extern "C" {
#endif

// 检测当前 macOS 版本是否支持 CoreAudio Process Tap（要求 macOS 14.2+）。
int zzz_audio_tap_is_supported(void);

// 按目标 PID 启动单进程音频捕获并实时重采样为 interleaved float32 PCM。
// 成功返回非空句柄；失败返回 NULL 并将 UTF-8 错误说明写入 error_buf。
void* zzz_audio_tap_open(
    int32_t pid,
    int32_t target_sample_rate,
    int32_t target_channels,
    char* error_buf,
    int32_t error_buf_len);

// 从音频捕获流读取最多 max_frames 帧（每帧 target_channels 个 float32）。
// 没有新数据时最多阻塞 timeout_ms 毫秒。返回读取到的帧数（>=0），失败返回 -1。
int32_t zzz_audio_tap_read(
    void* handle,
    float* out_buf,
    int32_t max_frames,
    int32_t timeout_ms,
    char* error_buf,
    int32_t error_buf_len);

// 返回底层 CoreAudio Tap 的原始采样率（Hz），用于诊断日志。
int32_t zzz_audio_tap_get_source_sample_rate(void* handle);

// 返回底层 CoreAudio Tap 的原始声道数。
int32_t zzz_audio_tap_get_source_channels(void* handle);

// 停止音频捕获并释放全部 CoreAudio / AudioConverter 资源。
void zzz_audio_tap_close(void* handle);

#ifdef __cplusplus
} // extern "C"

namespace zzzaudio
{

// 供宿主机单测使用的无锁环形缓冲 + AudioConverter 流式重采样管线。
class AudioResamplePipe
{
public:
    AudioResamplePipe(double src_sample_rate,
                      uint32_t src_channels,
                      double dst_sample_rate,
                      uint32_t dst_channels);
    ~AudioResamplePipe();

    AudioResamplePipe(const AudioResamplePipe&) = delete;
    AudioResamplePipe& operator=(const AudioResamplePipe&) = delete;

    bool isValid() const;

    // 生产者（可从实时音频回调调用，无锁、无堆分配）推入 interleaved float32 帧。
    uint32_t pushInterleaved(const float* data, uint32_t frame_count);

    // 消费者读取并重采样到目标格式（非阻塞，返回已写入的帧数）。
    uint32_t pullResampled(float* out_buf, uint32_t max_frames);

    // 等待新数据到达（最多 timeout_ms 毫秒），随后读取重采样结果。
    uint32_t waitAndPullResampled(float* out_buf, uint32_t max_frames, int32_t timeout_ms);

    uint32_t availableSourceFrames() const;
    double sourceSampleRate() const;
    uint32_t sourceChannels() const;

private:
    struct Impl;
    Impl* impl_;
};

} // namespace zzzaudio
#endif
