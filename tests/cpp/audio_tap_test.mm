#include "AudioTap.h"

#include <cassert>
#include <cmath>
#include <cstdio>
#include <vector>

namespace
{

double GoertzelMagnitude(const std::vector<float>& mono, double sample_rate, double target_hz)
{
    const double omega = 2.0 * M_PI * target_hz / sample_rate;
    const double coeff = 2.0 * std::cos(omega);
    double s0 = 0.0;
    double s1 = 0.0;
    double s2 = 0.0;
    for (float x : mono) {
        s0 = static_cast<double>(x) + coeff * s1 - s2;
        s2 = s1;
        s1 = s0;
    }
    return std::sqrt(s1 * s1 + s2 * s2 - coeff * s1 * s2) / static_cast<double>(mono.size());
}

} // namespace

int main()
{
    assert(zzz_audio_tap_is_supported() == 1);

    // 1. 测试 48kHz 双声道 -> 32kHz 双声道连续流式重采样（2000Hz 正弦波）
    {
        zzzaudio::AudioResamplePipe pipe(48000.0, 2, 32000.0, 2);
        assert(pipe.isValid());

        constexpr uint32_t kTotalSrcFrames = 12000; // 0.25s @ 48kHz
        constexpr uint32_t kChunkFrames = 512;
        std::vector<float> dst_interleaved;
        std::vector<float> out_chunk(2048 * 2);

        uint32_t produced = 0;
        while (produced < kTotalSrcFrames) {
            const uint32_t n = std::min(kChunkFrames, kTotalSrcFrames - produced);
            std::vector<float> chunk(static_cast<size_t>(n) * 2);
            for (uint32_t i = 0; i < n; ++i) {
                const double t = static_cast<double>(produced + i) / 48000.0;
                const float val = static_cast<float>(0.8 * std::sin(2.0 * M_PI * 2000.0 * t));
                chunk[static_cast<size_t>(i) * 2] = val;
                chunk[static_cast<size_t>(i) * 2 + 1] = val;
            }
            assert(pipe.pushInterleaved(chunk.data(), n) == n);
            produced += n;

            while (true) {
                const uint32_t got = pipe.pullResampled(out_chunk.data(), 2048);
                if (got == 0) break;
                dst_interleaved.insert(dst_interleaved.end(),
                                       out_chunk.begin(),
                                       out_chunk.begin() + static_cast<ptrdiff_t>(got * 2));
            }
        }

        const size_t dst_frames = dst_interleaved.size() / 2;
        assert(dst_frames > 7500 && dst_frames <= 8100);

        std::vector<float> mono(dst_frames);
        for (size_t i = 0; i < dst_frames; ++i) {
            const float l = dst_interleaved[i * 2];
            const float r = dst_interleaved[i * 2 + 1];
            assert(std::isfinite(l) && std::isfinite(r));
            assert(std::fabs(l - r) < 1e-4f);
            mono[i] = 0.5f * (l + r);
        }

        const double mag_2000 = GoertzelMagnitude(mono, 32000.0, 2000.0);
        const double mag_500 = GoertzelMagnitude(mono, 32000.0, 500.0);
        assert(mag_2000 > 0.35);
        assert(mag_500 < 0.02);
        std::printf("audio_tap_test 48k->32k OK: frames=%zu mag_2000=%.3f mag_500=%.4f\n",
                    dst_frames, mag_2000, mag_500);
    }

    // 2. 测试 44.1kHz 单声道 -> 32kHz 双声道复制映射
    {
        zzzaudio::AudioResamplePipe pipe(44100.0, 1, 32000.0, 2);
        assert(pipe.isValid());

        std::vector<float> src(4410);
        for (size_t i = 0; i < src.size(); ++i) {
            const double t = static_cast<double>(i) / 44100.0;
            src[i] = static_cast<float>(0.6 * std::sin(2.0 * M_PI * 1500.0 * t));
        }
        assert(pipe.pushInterleaved(src.data(), static_cast<uint32_t>(src.size())) == src.size());

        std::vector<float> out(4096 * 2);
        const uint32_t got = pipe.pullResampled(out.data(), 4096);
        assert(got > 3000 && got <= 3300);
        for (uint32_t i = 100; i < got - 100; ++i) {
            assert(std::fabs(out[i * 2] - out[i * 2 + 1]) < 1e-4f);
        }
        std::printf("audio_tap_test 44.1k mono->32k stereo OK: frames=%u\n", got);
    }

    return 0;
}
