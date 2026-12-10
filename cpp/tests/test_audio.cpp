// Sound: the effect synthesizer, reverb and the spatial mixer.
#include <catch_amalgamated.hpp>

#include <cmath>
#include <cstring>

#include "easy3d/audio.hpp"

using namespace easy3d::audio;
using Catch::Approx;

namespace {
double rms(const std::vector<float>& v, std::size_t a, std::size_t b, std::size_t stride = 1, std::size_t off = 0) {
    double s = 0;
    std::size_t n = 0;
    for (std::size_t i = a; i < b; ++i, ++n) s += double(v[i * stride + off]) * v[i * stride + off];
    return n ? std::sqrt(s / n) : 0.0;
}

// the strongest frequency between lo and hi Hz (a coarse DFT scan)
double peak_freq(const std::vector<float>& v, int rate, double lo, double hi) {
    double best = 0, best_f = 0;
    const std::size_t n = std::min<std::size_t>(v.size(), 8192);
    for (double f = lo; f <= hi; f += 5) {
        double re = 0, im = 0;
        for (std::size_t i = 0; i < n; ++i) {
            re += v[i] * std::cos(2 * 3.14159265358979 * f * i / rate);
            im += v[i] * std::sin(2 * 3.14159265358979 * f * i / rate);
        }
        if (re * re + im * im > best) best = re * re + im * im, best_f = f;
    }
    return best_f;
}
}  // namespace

TEST_CASE("audio: synth layers are deterministic, levelled and shaped", "[audio]") {
    SynthParams p;
    p.duration = 0.5;
    p.noise = 1.0;
    p.noise_decay = 0.1;
    p.punch = 0.6;
    p.seed = 7;
    const auto a = synthesize(p, 48000), b = synthesize(p, 48000);
    REQUIRE(a.size() == 24000);
    CHECK(a == b);
    float peak = 0;
    for (float x : a) peak = std::max(peak, std::abs(x));
    CHECK(peak == Approx(0.9).margin(1e-4));
    CHECK(rms(a, 0, 2400) > 20 * rms(a, 19000, 23000));   // it dies away
    p.seed = 8;
    CHECK(synthesize(p, 48000) != a);

    SynthParams bell;   // one ringing mode: its pitch, scaled by `pitch`
    bell.duration = 0.4;
    bell.modes = {{660.0, 1.0, 1.0}};
    bell.click = 0;
    CHECK(peak_freq(synthesize(bell, 48000), 48000, 300, 1500) == Approx(660).margin(6));
    bell.pitch = 1.5;
    CHECK(peak_freq(synthesize(bell, 48000), 48000, 300, 1500) == Approx(990).margin(6));
    // t60: a mode falls 60 dB in its t60
    bell.pitch = 1;
    bell.modes = {{500.0, 0.2, 1.0}};
    bell.duration = 0.5;
    const auto ring = synthesize(bell, 48000);
    const double early = rms(ring, 0, 960), late = rms(ring, 9600, 10560);   // 0..20 ms vs 200..220 ms
    CHECK(20 * std::log10(early / late) == Approx(60).margin(4));
}

TEST_CASE("audio: reverb leaves a decaying stereo tail", "[audio]") {
    Reverb rv(48000, 0.8, 0.3, 0.5, 1.0);
    std::vector<float> in(96000, 0.0f), l(96000, 0.0f), r(96000, 0.0f);
    in[0] = 1.0f;
    rv.process(in.data(), l.data(), r.data(), in.size());
    CHECK(rms(l, 4800, 9600) > 1e-4);
    CHECK(rms(l, 4800, 9600) > 3 * rms(l, 72000, 96000));
    CHECK(l != r);   // decorrelated sides
}

TEST_CASE("audio: mixer delays, attenuates and pans by position", "[audio]") {
    Mixer mx(48000);
    std::vector<float> click(480, 0.0f);
    for (std::size_t i = 0; i < click.size(); ++i) click[i] = std::sin(i * 0.2f);
    const int s = mx.add_sound(click);
    mx.speed_of_sound = 343.0;
    mx.set_listener({0.0}, {0, 0, 0}, {1, 0, 0});
    mx.add_event(s, 0.1, 343.0, 0, 0, 1.0, 1.0, -1, 0.0, true);    // 343 m to the right: heard 1 s later
    mx.add_event(s, 0.1, 0, 0, 0, 1.0, 1.0, -1, 0.0, false);       // flat, at 0.1 s
    const auto out = mx.render(1.5);
    auto first = [&](std::size_t from) {
        for (std::size_t i = from; i < out.size() / 2; ++i)
            if (std::abs(out[2 * i]) > 1e-6 || std::abs(out[2 * i + 1]) > 1e-6) return i;
        return out.size();
    };
    const std::size_t a = first(0);
    CHECK(a == Approx(4800).margin(2));
    const std::size_t b = first(4800 + 1000);
    CHECK(b == Approx(48000 + 4800).margin(4));
    // far: quieter, and louder in the right ear
    const double near_l = rms(out, 4800, 5280, 2, 0);
    const double far_l = rms(out, b, b + 480, 2, 0), far_r = rms(out, b, b + 480, 2, 1);
    CHECK(far_r > 2 * far_l);
    CHECK(far_r < 0.05 * near_l);
}

TEST_CASE("audio: PCM decoding, resampling and buses", "[audio]") {
    Mixer mx(48000);
    // 16-bit stereo at 24 kHz: a 1 kHz tone on the left, silence on the right -> mono, 48 kHz
    std::string pcm;
    for (int i = 0; i < 2400; ++i) {
        const auto v = static_cast<std::int16_t>(std::lround(16000 * std::sin(2 * 3.14159265358979 * 1000 * i / 24000.0)));
        pcm += static_cast<char>(v & 0xff);
        pcm += static_cast<char>((v >> 8) & 0xff);
        pcm += '\0';
        pcm += '\0';
    }
    const int s = mx.add_pcm(pcm, 2, 24000, 2, false);
    const auto& mono = mx.sound(s);
    CHECK(mono.size() == Approx(4800).margin(2));
    CHECK(peak_freq(mono, 48000, 500, 1500) == Approx(1000).margin(6));
    CHECK(rms(mono, 0, mono.size()) == Approx(16000.0 / 32768 / 2 / std::sqrt(2.0)).epsilon(0.02));
    // a reverb bus keeps ringing after the dry sound stops
    const int bus = mx.add_bus(0.8, 0.2, 0.5, 1.0);
    mx.add_event(s, 0.0, 0, 0, 0, 1.0, 1.0, bus, 1.0, false);
    const auto out = mx.render(1.0);
    CHECK(rms(out, 9600, 24000, 2, 0) > 1e-3);   // 0.2 .. 0.5 s: only the reverb
    double peak = 0;
    const std::string bytes = mx.render_pcm16(1.0, &peak);
    CHECK(bytes.size() == 48000 * 4);
    CHECK(peak > 0.2);
}
