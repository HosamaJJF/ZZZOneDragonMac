#include "AudioTap.h"

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <memory>
#include <poll.h>
#include <string>
#include <unistd.h>
#include <vector>

#import <AudioToolbox/AudioToolbox.h>
#import <CoreAudio/AudioHardware.h>
#import <CoreAudio/AudioHardwareTapping.h>
#import <CoreAudio/CATapDescription.h>
#import <Foundation/Foundation.h>

namespace zzzaudio
{
namespace
{

constexpr uint32_t kRingCapacityFrames = 65536; // 2^16 (~1.36s @ 48kHz)
constexpr uint32_t kRingMask = kRingCapacityFrames - 1;
constexpr OSStatus kNeedMoreInputStatus = 0x6E646174; // 'ndat'

void WriteError(char* buf, int32_t len, const std::string& msg)
{
    if (!buf || len <= 0) return;
    std::snprintf(buf, static_cast<size_t>(len), "%s", msg.c_str());
}

std::string FormatOSStatus(OSStatus st)
{
    char fourcc[5] = {};
    const uint32_t u = static_cast<uint32_t>(st);
    fourcc[0] = static_cast<char>((u >> 24) & 0xFF);
    fourcc[1] = static_cast<char>((u >> 16) & 0xFF);
    fourcc[2] = static_cast<char>((u >> 8) & 0xFF);
    fourcc[3] = static_cast<char>(u & 0xFF);
    bool printable = true;
    for (int i = 0; i < 4; ++i) {
        if (fourcc[i] < 0x20 || fourcc[i] > 0x7E) {
            printable = false;
            break;
        }
    }
    char out[64];
    if (printable) {
        std::snprintf(out, sizeof(out), "%d ('%s')", static_cast<int>(st), fourcc);
    } else {
        std::snprintf(out, sizeof(out), "%d", static_cast<int>(st));
    }
    return std::string(out);
}

AudioStreamBasicDescription MakeFloatInterleavedASBD(double sample_rate, uint32_t channels)
{
    AudioStreamBasicDescription asbd {};
    asbd.mSampleRate = sample_rate;
    asbd.mFormatID = kAudioFormatLinearPCM;
    asbd.mFormatFlags = kAudioFormatFlagIsFloat | kAudioFormatFlagIsPacked;
    asbd.mBitsPerChannel = 32;
    asbd.mChannelsPerFrame = channels;
    asbd.mBytesPerFrame = sizeof(float) * channels;
    asbd.mFramesPerPacket = 1;
    asbd.mBytesPerPacket = asbd.mBytesPerFrame;
    return asbd;
}

} // namespace

struct AudioResamplePipe::Impl
{
    double src_sample_rate = 48000.0;
    uint32_t src_channels = 2;
    double dst_sample_rate = 32000.0;
    uint32_t dst_channels = 2;

    std::vector<float> ring;
    std::atomic<uint64_t> write_pos { 0 };
    std::atomic<uint64_t> read_pos { 0 };

    int wake_pipe[2] { -1, -1 };
    std::atomic<bool> wake_pending { false };

    AudioConverterRef converter = nullptr;
    std::vector<float> converter_input_scratch;
    bool bypass_converter = false;
    bool valid = false;

    static OSStatus ConverterInputProc(AudioConverterRef /*inAudioConverter*/,
                                       UInt32* ioNumberDataPackets,
                                       AudioBufferList* ioData,
                                       AudioStreamPacketDescription** /*outDataPacketDescription*/,
                                       void* inUserData)
    {
        auto* self = static_cast<Impl*>(inUserData);
        const uint64_t r = self->read_pos.load(std::memory_order_relaxed);
        const uint64_t w = self->write_pos.load(std::memory_order_acquire);
        const uint64_t avail = (w >= r) ? (w - r) : 0;
        if (avail == 0) {
            *ioNumberDataPackets = 0;
            ioData->mBuffers[0].mData = nullptr;
            ioData->mBuffers[0].mDataByteSize = 0;
            return kNeedMoreInputStatus;
        }

        const uint32_t max_scratch_frames =
            static_cast<uint32_t>(self->converter_input_scratch.size() / self->src_channels);
        const uint32_t want = std::min<uint32_t>(
            *ioNumberDataPackets,
            std::min<uint32_t>(static_cast<uint32_t>(avail), max_scratch_frames));
        if (want == 0) {
            *ioNumberDataPackets = 0;
            ioData->mBuffers[0].mData = nullptr;
            ioData->mBuffers[0].mDataByteSize = 0;
            return kNeedMoreInputStatus;
        }

        const uint32_t start = static_cast<uint32_t>(r & kRingMask);
        const uint32_t first = std::min<uint32_t>(want, kRingCapacityFrames - start);
        const uint32_t second = want - first;

        std::memcpy(self->converter_input_scratch.data(),
                    &self->ring[static_cast<size_t>(start) * self->src_channels],
                    static_cast<size_t>(first) * self->src_channels * sizeof(float));
        if (second > 0) {
            std::memcpy(&self->converter_input_scratch[static_cast<size_t>(first) * self->src_channels],
                        self->ring.data(),
                        static_cast<size_t>(second) * self->src_channels * sizeof(float));
        }

        self->read_pos.store(r + want, std::memory_order_release);

        *ioNumberDataPackets = want;
        ioData->mNumberBuffers = 1;
        ioData->mBuffers[0].mNumberChannels = self->src_channels;
        ioData->mBuffers[0].mData = self->converter_input_scratch.data();
        ioData->mBuffers[0].mDataByteSize = want * self->src_channels * sizeof(float);
        return noErr;
    }

    void signalWake()
    {
        if (wake_pipe[1] < 0) return;
        if (!wake_pending.exchange(true, std::memory_order_acq_rel)) {
            const uint8_t byte = 1;
            const ssize_t ignored = write(wake_pipe[1], &byte, 1);
            (void)ignored;
        }
    }

    void drainWake()
    {
        if (wake_pipe[0] < 0) return;
        uint8_t buf[64];
        while (read(wake_pipe[0], buf, sizeof(buf)) > 0) {
        }
        wake_pending.store(false, std::memory_order_release);
    }
};

AudioResamplePipe::AudioResamplePipe(double src_sample_rate,
                                     uint32_t src_channels,
                                     double dst_sample_rate,
                                     uint32_t dst_channels)
    : impl_(new Impl())
{
    if (src_sample_rate <= 0.0 || dst_sample_rate <= 0.0 || src_channels == 0 || dst_channels == 0) {
        return;
    }
    impl_->src_sample_rate = src_sample_rate;
    impl_->src_channels = src_channels;
    impl_->dst_sample_rate = dst_sample_rate;
    impl_->dst_channels = dst_channels;
    impl_->ring.assign(static_cast<size_t>(kRingCapacityFrames) * src_channels, 0.0f);
    impl_->converter_input_scratch.assign(static_cast<size_t>(4096) * src_channels, 0.0f);

    if (pipe(impl_->wake_pipe) == 0) {
        fcntl(impl_->wake_pipe[0], F_SETFL, O_NONBLOCK);
        fcntl(impl_->wake_pipe[1], F_SETFL, O_NONBLOCK);
    }

    if (std::fabs(src_sample_rate - dst_sample_rate) < 1e-3 && src_channels == dst_channels) {
        impl_->bypass_converter = true;
        impl_->valid = true;
        return;
    }

    const AudioStreamBasicDescription in_asbd = MakeFloatInterleavedASBD(src_sample_rate, src_channels);
    const AudioStreamBasicDescription out_asbd = MakeFloatInterleavedASBD(dst_sample_rate, dst_channels);
    const OSStatus st = AudioConverterNew(&in_asbd, &out_asbd, &impl_->converter);
    if (st != noErr || !impl_->converter) {
        return;
    }

    // 单声道扩双声道时复制到左右两个声道，避免右声道静音导致均幅减半。
    if (src_channels == 1 && dst_channels == 2) {
        SInt32 channel_map[2] = { 0, 0 };
        AudioConverterSetProperty(impl_->converter,
                                  kAudioConverterChannelMap,
                                  sizeof(channel_map),
                                  channel_map);
    }
    impl_->valid = true;
}

AudioResamplePipe::~AudioResamplePipe()
{
    if (!impl_) return;
    if (impl_->converter) {
        AudioConverterDispose(impl_->converter);
        impl_->converter = nullptr;
    }
    if (impl_->wake_pipe[0] >= 0) close(impl_->wake_pipe[0]);
    if (impl_->wake_pipe[1] >= 0) close(impl_->wake_pipe[1]);
    delete impl_;
    impl_ = nullptr;
}

bool AudioResamplePipe::isValid() const
{
    return impl_ && impl_->valid;
}

uint32_t AudioResamplePipe::pushInterleaved(const float* data, uint32_t frame_count)
{
    if (!impl_ || !impl_->valid || !data || frame_count == 0) return 0;

    const uint64_t w = impl_->write_pos.load(std::memory_order_relaxed);
    const uint64_t r = impl_->read_pos.load(std::memory_order_acquire);
    const uint64_t used = (w >= r) ? (w - r) : 0;
    const uint64_t free_frames = (used < kRingCapacityFrames) ? (kRingCapacityFrames - used) : 0;
    const uint32_t to_write = static_cast<uint32_t>(std::min<uint64_t>(frame_count, free_frames));
    if (to_write == 0) return 0;

    const uint32_t start = static_cast<uint32_t>(w & kRingMask);
    const uint32_t first = std::min<uint32_t>(to_write, kRingCapacityFrames - start);
    const uint32_t second = to_write - first;

    std::memcpy(&impl_->ring[static_cast<size_t>(start) * impl_->src_channels],
                data,
                static_cast<size_t>(first) * impl_->src_channels * sizeof(float));
    if (second > 0) {
        std::memcpy(impl_->ring.data(),
                    &data[static_cast<size_t>(first) * impl_->src_channels],
                    static_cast<size_t>(second) * impl_->src_channels * sizeof(float));
    }

    impl_->write_pos.store(w + to_write, std::memory_order_release);
    impl_->signalWake();
    return to_write;
}

uint32_t AudioResamplePipe::pullResampled(float* out_buf, uint32_t max_frames)
{
    if (!impl_ || !impl_->valid || !out_buf || max_frames == 0) return 0;

    if (impl_->bypass_converter) {
        const uint64_t r = impl_->read_pos.load(std::memory_order_relaxed);
        const uint64_t w = impl_->write_pos.load(std::memory_order_acquire);
        const uint64_t avail = (w >= r) ? (w - r) : 0;
        const uint32_t to_read = static_cast<uint32_t>(std::min<uint64_t>(avail, max_frames));
        if (to_read == 0) return 0;

        const uint32_t start = static_cast<uint32_t>(r & kRingMask);
        const uint32_t first = std::min<uint32_t>(to_read, kRingCapacityFrames - start);
        const uint32_t second = to_read - first;

        std::memcpy(out_buf,
                    &impl_->ring[static_cast<size_t>(start) * impl_->src_channels],
                    static_cast<size_t>(first) * impl_->src_channels * sizeof(float));
        if (second > 0) {
            std::memcpy(&out_buf[static_cast<size_t>(first) * impl_->src_channels],
                        impl_->ring.data(),
                        static_cast<size_t>(second) * impl_->src_channels * sizeof(float));
        }
        impl_->read_pos.store(r + to_read, std::memory_order_release);
        return to_read;
    }

    AudioBufferList out_abl {};
    out_abl.mNumberBuffers = 1;
    out_abl.mBuffers[0].mNumberChannels = impl_->dst_channels;
    out_abl.mBuffers[0].mData = out_buf;
    out_abl.mBuffers[0].mDataByteSize = max_frames * impl_->dst_channels * sizeof(float);

    UInt32 io_packets = max_frames;
    const OSStatus st = AudioConverterFillComplexBuffer(
        impl_->converter,
        &Impl::ConverterInputProc,
        impl_,
        &io_packets,
        &out_abl,
        nullptr);
    if (st != noErr && st != kNeedMoreInputStatus) {
        return 0;
    }
    return io_packets;
}

uint32_t AudioResamplePipe::waitAndPullResampled(float* out_buf, uint32_t max_frames, int32_t timeout_ms)
{
    if (!impl_ || !impl_->valid) return 0;
    if (availableSourceFrames() == 0 && timeout_ms > 0 && impl_->wake_pipe[0] >= 0) {
        impl_->drainWake();
        if (availableSourceFrames() == 0) {
            pollfd pfd {};
            pfd.fd = impl_->wake_pipe[0];
            pfd.events = POLLIN;
            const int rc = poll(&pfd, 1, timeout_ms);
            if (rc > 0) {
                impl_->drainWake();
            }
        }
    }
    return pullResampled(out_buf, max_frames);
}

uint32_t AudioResamplePipe::availableSourceFrames() const
{
    if (!impl_) return 0;
    const uint64_t r = impl_->read_pos.load(std::memory_order_relaxed);
    const uint64_t w = impl_->write_pos.load(std::memory_order_acquire);
    return (w >= r) ? static_cast<uint32_t>(w - r) : 0;
}

double AudioResamplePipe::sourceSampleRate() const
{
    return impl_ ? impl_->src_sample_rate : 0.0;
}

uint32_t AudioResamplePipe::sourceChannels() const
{
    return impl_ ? impl_->src_channels : 0;
}

} // namespace zzzaudio

namespace
{

struct ProcessTapSession
{
    AudioObjectID tap_id = kAudioObjectUnknown;
    AudioObjectID aggregate_id = kAudioObjectUnknown;
    AudioDeviceIOProcID io_proc_id = nullptr;
    bool io_started = false;
    AudioStreamBasicDescription tap_asbd {};
    std::unique_ptr<zzzaudio::AudioResamplePipe> pipe;
    std::vector<float> callback_scratch; // 仅在打开时预分配，回调中零分配。
};

AudioObjectID ResolveProcessAudioObject(pid_t pid)
{
    AudioObjectPropertyAddress translate_addr {
        kAudioHardwarePropertyTranslatePIDToProcessObject,
        kAudioObjectPropertyScopeGlobal,
        kAudioObjectPropertyElementMain,
    };
    AudioObjectID process_obj = kAudioObjectUnknown;
    UInt32 out_size = sizeof(process_obj);
    const OSStatus st = AudioObjectGetPropertyData(
        kAudioObjectSystemObject, &translate_addr, sizeof(pid), &pid, &out_size, &process_obj);
    if (st == noErr && process_obj != kAudioObjectUnknown) {
        return process_obj;
    }

    // 兜底：遍历系统 AudioObject 进程列表按 PID 匹配。
    AudioObjectPropertyAddress list_addr {
        kAudioHardwarePropertyProcessObjectList,
        kAudioObjectPropertyScopeGlobal,
        kAudioObjectPropertyElementMain,
    };
    UInt32 list_bytes = 0;
    if (AudioObjectGetPropertyDataSize(kAudioObjectSystemObject, &list_addr, 0, nullptr, &list_bytes) != noErr
        || list_bytes < sizeof(AudioObjectID)) {
        return kAudioObjectUnknown;
    }
    std::vector<AudioObjectID> objs(list_bytes / sizeof(AudioObjectID));
    if (AudioObjectGetPropertyData(kAudioObjectSystemObject, &list_addr, 0, nullptr, &list_bytes, objs.data()) != noErr) {
        return kAudioObjectUnknown;
    }

    AudioObjectPropertyAddress pid_addr {
        kAudioProcessPropertyPID,
        kAudioObjectPropertyScopeGlobal,
        kAudioObjectPropertyElementMain,
    };
    for (AudioObjectID candidate : objs) {
        pid_t candidate_pid = 0;
        UInt32 sz = sizeof(candidate_pid);
        if (AudioObjectGetPropertyData(candidate, &pid_addr, 0, nullptr, &sz, &candidate_pid) == noErr
            && candidate_pid == pid) {
            return candidate;
        }
    }
    return kAudioObjectUnknown;
}

NSString* CopyDefaultOutputDeviceUID()
{
    AudioObjectPropertyAddress default_addr {
        kAudioHardwarePropertyDefaultOutputDevice,
        kAudioObjectPropertyScopeGlobal,
        kAudioObjectPropertyElementMain,
    };
    AudioObjectID dev_id = kAudioObjectUnknown;
    UInt32 sz = sizeof(dev_id);
    if (AudioObjectGetPropertyData(kAudioObjectSystemObject, &default_addr, 0, nullptr, &sz, &dev_id) != noErr
        || dev_id == kAudioObjectUnknown) {
        return nil;
    }

    AudioObjectPropertyAddress uid_addr {
        kAudioDevicePropertyDeviceUID,
        kAudioObjectPropertyScopeGlobal,
        kAudioObjectPropertyElementMain,
    };
    CFStringRef uid_cf = nullptr;
    sz = sizeof(uid_cf);
    if (AudioObjectGetPropertyData(dev_id, &uid_addr, 0, nullptr, &sz, &uid_cf) != noErr || !uid_cf) {
        return nil;
    }
    return CFBridgingRelease(uid_cf);
}

OSStatus TapIOProc(AudioObjectID /*inDevice*/,
                   const AudioTimeStamp* /*inNow*/,
                   const AudioBufferList* inInputData,
                   const AudioTimeStamp* /*inInputTime*/,
                   AudioBufferList* /*outOutputData*/,
                   const AudioTimeStamp* /*inOutputTime*/,
                   void* inClientData)
{
    auto* session = static_cast<ProcessTapSession*>(inClientData);
    if (!session || !session->pipe || !inInputData || inInputData->mNumberBuffers == 0) {
        return noErr;
    }

    const uint32_t channels = session->tap_asbd.mChannelsPerFrame;
    if (channels == 0) return noErr;

    const bool is_float = (session->tap_asbd.mFormatFlags & kAudioFormatFlagIsFloat) != 0;
    const bool is_non_interleaved = (session->tap_asbd.mFormatFlags & kAudioFormatFlagIsNonInterleaved) != 0;

    if (is_float && !is_non_interleaved) {
        const AudioBuffer& buf = inInputData->mBuffers[0];
        if (!buf.mData || buf.mDataByteSize == 0) return noErr;
        const uint32_t frames = buf.mDataByteSize / (sizeof(float) * channels);
        session->pipe->pushInterleaved(static_cast<const float*>(buf.mData), frames);
        return noErr;
    }

    if (is_float && is_non_interleaved && inInputData->mNumberBuffers >= channels) {
        const AudioBuffer& b0 = inInputData->mBuffers[0];
        if (!b0.mData || b0.mDataByteSize == 0) return noErr;
        const uint32_t total_frames = b0.mDataByteSize / sizeof(float);
        const uint32_t max_chunk = static_cast<uint32_t>(session->callback_scratch.size() / channels);
        if (max_chunk == 0) return noErr;

        uint32_t offset = 0;
        while (offset < total_frames) {
            const uint32_t chunk = std::min<uint32_t>(max_chunk, total_frames - offset);
            for (uint32_t ch = 0; ch < channels; ++ch) {
                const float* src = static_cast<const float*>(inInputData->mBuffers[ch].mData);
                if (!src) {
                    for (uint32_t f = 0; f < chunk; ++f) {
                        session->callback_scratch[static_cast<size_t>(f) * channels + ch] = 0.0f;
                    }
                } else {
                    for (uint32_t f = 0; f < chunk; ++f) {
                        session->callback_scratch[static_cast<size_t>(f) * channels + ch] = src[offset + f];
                    }
                }
            }
            session->pipe->pushInterleaved(session->callback_scratch.data(), chunk);
            offset += chunk;
        }
        return noErr;
    }

    return noErr;
}

void DestroySession(ProcessTapSession* session)
{
    if (!session) return;
    if (session->io_started && session->aggregate_id != kAudioObjectUnknown && session->io_proc_id) {
        AudioDeviceStop(session->aggregate_id, session->io_proc_id);
        session->io_started = false;
    }
    if (session->io_proc_id && session->aggregate_id != kAudioObjectUnknown) {
        AudioDeviceDestroyIOProcID(session->aggregate_id, session->io_proc_id);
        session->io_proc_id = nullptr;
    }
    if (session->aggregate_id != kAudioObjectUnknown) {
        AudioHardwareDestroyAggregateDevice(session->aggregate_id);
        session->aggregate_id = kAudioObjectUnknown;
    }
    if (session->tap_id != kAudioObjectUnknown) {
        if (@available(macOS 14.2, *)) {
            AudioHardwareDestroyProcessTap(session->tap_id);
        }
        session->tap_id = kAudioObjectUnknown;
    }
    delete session;
}

} // namespace

extern "C" {

int zzz_audio_tap_is_supported(void)
{
    if (@available(macOS 14.2, *)) {
        return 1;
    }
    return 0;
}

void* zzz_audio_tap_open(
    int32_t pid,
    int32_t target_sample_rate,
    int32_t target_channels,
    char* error_buf,
    int32_t error_buf_len)
{
    @autoreleasepool {
        if (@available(macOS 14.2, *)) {
            if (pid <= 0 || target_sample_rate <= 0 || target_channels <= 0 || target_channels > 2) {
                zzzaudio::WriteError(error_buf, error_buf_len, "无效的音频捕获参数");
                return nullptr;
            }

            const AudioObjectID process_obj = ResolveProcessAudioObject(static_cast<pid_t>(pid));
            if (process_obj == kAudioObjectUnknown) {
                zzzaudio::WriteError(
                    error_buf,
                    error_buf_len,
                    "未找到目标进程的 CoreAudio 音频对象（pid=" + std::to_string(pid) + "），请确认游戏已进入有声音的画面");
                return nullptr;
            }

            CATapDescription* tap_desc = (target_channels == 1)
                ? [[CATapDescription alloc] initMonoMixdownOfProcesses:@[ @(process_obj) ]]
                : [[CATapDescription alloc] initStereoMixdownOfProcesses:@[ @(process_obj) ]];
            tap_desc.name = @"ZZZOneDragonMac AudioTap";
            tap_desc.privateTap = YES;
            tap_desc.muteBehavior = CATapUnmuted;

            auto* session = new ProcessTapSession();
            OSStatus st = AudioHardwareCreateProcessTap(tap_desc, &session->tap_id);
            if (st != noErr || session->tap_id == kAudioObjectUnknown) {
                zzzaudio::WriteError(
                    error_buf,
                    error_buf_len,
                    "AudioHardwareCreateProcessTap 失败: " + zzzaudio::FormatOSStatus(st)
                        + "（请在 系统设置 → 隐私与安全性 → 录屏与系统录音 中授权「仅系统音频录制」）");
                DestroySession(session);
                return nullptr;
            }

            AudioObjectPropertyAddress fmt_addr {
                kAudioTapPropertyFormat,
                kAudioObjectPropertyScopeGlobal,
                kAudioObjectPropertyElementMain,
            };
            UInt32 fmt_size = sizeof(session->tap_asbd);
            st = AudioObjectGetPropertyData(session->tap_id, &fmt_addr, 0, nullptr, &fmt_size, &session->tap_asbd);
            if (st != noErr || session->tap_asbd.mSampleRate <= 0.0 || session->tap_asbd.mChannelsPerFrame == 0) {
                zzzaudio::WriteError(
                    error_buf,
                    error_buf_len,
                    "读取 Tap 音频格式失败: " + zzzaudio::FormatOSStatus(st));
                DestroySession(session);
                return nullptr;
            }

            session->callback_scratch.assign(
                static_cast<size_t>(4096) * session->tap_asbd.mChannelsPerFrame, 0.0f);
            session->pipe = std::make_unique<zzzaudio::AudioResamplePipe>(
                session->tap_asbd.mSampleRate,
                session->tap_asbd.mChannelsPerFrame,
                static_cast<double>(target_sample_rate),
                static_cast<uint32_t>(target_channels));
            if (!session->pipe->isValid()) {
                zzzaudio::WriteError(error_buf, error_buf_len, "初始化 AudioConverter 重采样管线失败");
                DestroySession(session);
                return nullptr;
            }

            NSString* tap_uid = tap_desc.UUID.UUIDString;
            NSString* agg_uid = [NSString stringWithFormat:@"com.zzzonemac.audiotap.%@", NSUUID.UUID.UUIDString];

            NSMutableDictionary* agg_desc = [@{
                @kAudioAggregateDeviceNameKey: @"ZZZOneDragonMac Tap Device",
                @kAudioAggregateDeviceUIDKey: agg_uid,
                @kAudioAggregateDeviceIsPrivateKey: @YES,
                @kAudioAggregateDeviceIsStackedKey: @NO,
                @kAudioAggregateDeviceTapAutoStartKey: @YES,
                @kAudioAggregateDeviceTapListKey: @[
                    @{
                        @kAudioSubTapDriftCompensationKey: @YES,
                        @kAudioSubTapUIDKey: tap_uid,
                    },
                ],
            } mutableCopy];

            // 优先使用纯 Tap 聚合设备；若创建或启动失败则回退到挂载默认输出设备作为时钟源。
            st = AudioHardwareCreateAggregateDevice((__bridge CFDictionaryRef)agg_desc, &session->aggregate_id);
            if (st != noErr || session->aggregate_id == kAudioObjectUnknown) {
                NSString* output_uid = CopyDefaultOutputDeviceUID();
                if (output_uid.length > 0) {
                    agg_desc[@kAudioAggregateDeviceMainSubDeviceKey] = output_uid;
                    agg_desc[@kAudioAggregateDeviceSubDeviceListKey] = @[
                        @{ @kAudioSubDeviceUIDKey: output_uid },
                    ];
                    st = AudioHardwareCreateAggregateDevice((__bridge CFDictionaryRef)agg_desc, &session->aggregate_id);
                }
            }
            if (st != noErr || session->aggregate_id == kAudioObjectUnknown) {
                zzzaudio::WriteError(
                    error_buf,
                    error_buf_len,
                    "AudioHardwareCreateAggregateDevice 失败: " + zzzaudio::FormatOSStatus(st));
                DestroySession(session);
                return nullptr;
            }

            st = AudioDeviceCreateIOProcID(session->aggregate_id, TapIOProc, session, &session->io_proc_id);
            if (st != noErr || !session->io_proc_id) {
                zzzaudio::WriteError(
                    error_buf,
                    error_buf_len,
                    "AudioDeviceCreateIOProcID 失败: " + zzzaudio::FormatOSStatus(st));
                DestroySession(session);
                return nullptr;
            }

            st = AudioDeviceStart(session->aggregate_id, session->io_proc_id);
            if (st != noErr) {
                zzzaudio::WriteError(
                    error_buf,
                    error_buf_len,
                    "AudioDeviceStart 失败: " + zzzaudio::FormatOSStatus(st));
                DestroySession(session);
                return nullptr;
            }
            session->io_started = true;
            return session;
        }

        zzzaudio::WriteError(error_buf, error_buf_len, "按进程音频捕获需要 macOS 14.2 及以上版本");
        return nullptr;
    }
}

int32_t zzz_audio_tap_read(
    void* handle,
    float* out_buf,
    int32_t max_frames,
    int32_t timeout_ms,
    char* error_buf,
    int32_t error_buf_len)
{
    auto* session = static_cast<ProcessTapSession*>(handle);
    if (!session || !session->pipe || !out_buf || max_frames <= 0) {
        zzzaudio::WriteError(error_buf, error_buf_len, "无效的音频读取参数或会话已关闭");
        return -1;
    }
    const uint32_t got = session->pipe->waitAndPullResampled(
        out_buf, static_cast<uint32_t>(max_frames), timeout_ms);
    return static_cast<int32_t>(got);
}

int32_t zzz_audio_tap_get_source_sample_rate(void* handle)
{
    auto* session = static_cast<ProcessTapSession*>(handle);
    if (!session || !session->pipe) return 0;
    return static_cast<int32_t>(std::lround(session->pipe->sourceSampleRate()));
}

int32_t zzz_audio_tap_get_source_channels(void* handle)
{
    auto* session = static_cast<ProcessTapSession*>(handle);
    if (!session || !session->pipe) return 0;
    return static_cast<int32_t>(session->pipe->sourceChannels());
}

void zzz_audio_tap_close(void* handle)
{
    @autoreleasepool {
        DestroySession(static_cast<ProcessTapSession*>(handle));
    }
}

} // extern "C"
