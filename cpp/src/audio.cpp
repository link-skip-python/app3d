#include "easy3d/audio.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <stdexcept>
#include <string>

namespace easy3d::audio {
namespace {

constexpr double kPi = 3.14159265358979323846;
constexpr double kLn1000 = 6.907755278982137;   // a 60 dB fall

struct Rng {
    std::uint64_t s;
    explicit Rng(std::uint32_t seed) : s(0x9E3779B97F4A7C15ull ^ (static_cast<std::uint64_t>(seed) * 0xD1B54A32D192ED03ull)) {
        next();
    }
    std::uint64_t next() {
        s ^= s << 13;
        s ^= s >> 7;
        s ^= s << 17;
        return s;
    }
    double uniform() { return static_cast<double>(next() >> 11) * (1.0 / 9007199254740992.0); }
    double noise() { return 2.0 * uniform() - 1.0; }
};

// Topology-preserving state-variable filter (Simper / Cytomic): low and band outputs.
struct Svf {
    double ic1 = 0, ic2 = 0;
    void run(double x, double fc, double k, int rate, double* low, double* band) {
        const double g = std::tan(kPi * std::clamp(fc, 10.0, 0.45 * rate) / rate);
        const double a1 = 1.0 / (1.0 + g * (g + k)), a2 = g * a1, a3 = g * a2;
        const double v3 = x - ic2;
        const double v1 = a1 * ic1 + a2 * v3;
        const double v2 = ic2 + a2 * ic1 + a3 * v3;
        ic1 = 2 * v1 - ic1;
        ic2 = 2 * v2 - ic2;
        *low = v2;
        *band = v1;
    }
};

double decay(double t, double t60) { return t60 > 0 ? std::exp(-kLn1000 * t / t60) : 0.0; }

}  // namespace

std::vector<float> synthesize(const SynthParams& p, int rate) {
    const std::size_t n = static_cast<std::size_t>(std::max(0.0, p.duration) * rate);
    std::vector<double> out(n, 0.0);
    if (n == 0) return {};
    Rng rng(p.seed);
    const double pitch = std::max(0.01, p.pitch);
    const double nyq = 0.45 * rate;

    if (p.noise > 0) {   // noise burst through a closing low-pass
        Svf f;
        const double fc0 = 200.0 * std::pow(80.0, std::clamp(p.brightness, 0.0, 1.0)) * pitch;
        const double k = 2.0 - 1.9 * std::clamp(p.resonance, 0.0, 1.0);
        for (std::size_t i = 0; i < n; ++i) {
            const double t = static_cast<double>(i) / rate;
            const double env = std::min(1.0, t / std::max(1e-5, p.noise_attack)) * decay(t, p.noise_decay);
            double low, band;
            f.run(rng.noise(), fc0 * (0.25 + 0.75 * env), k, rate, &low, &band);
            out[i] += p.noise * env * low;
        }
    }
    if (p.punch > 0) {   // a thump falling in pitch
        double ph = 0;
        for (std::size_t i = 0; i < n; ++i) {
            const double t = static_cast<double>(i) / rate;
            const double f = p.punch_freq * pitch * (1.0 + 3.0 * std::exp(-t / 0.03));
            ph += 2 * kPi * f / rate;
            out[i] += p.punch * std::min(1.0, t / 0.0005) * decay(t, p.punch_decay) * std::sin(ph);
        }
    }
    if (!p.modes.empty()) {   // struck resonances, plus the strike's click
        for (const Mode& m : p.modes) {
            const double f = m.freq * pitch;
            if (f >= nyq || m.amp == 0) continue;
            const double w = 2 * kPi * f / rate;
            // decaying sine by recurrence: cheap and exact
            const double r = std::exp(-kLn1000 / (std::max(1e-4, m.t60) * rate));
            double s1 = 0, s2 = 0;
            const double c = 2 * r * std::cos(w);
            const double amp = m.amp * std::sin(w);   // r^i sin((i + 1) w) per unit amplitude
            for (std::size_t i = 0; i < n; ++i) {
                const double s0 = (i == 0 ? 1.0 : 0.0) + c * s1 - r * r * s2;
                s2 = s1;
                s1 = s0;
                out[i] += amp * s0;
                if (r < 1 && i > 64 && std::abs(s0) < 1e-7 && std::abs(s2) < 1e-7) break;
            }
        }
        double prev = 0;
        const std::size_t tick = std::min(n, static_cast<std::size_t>(0.004 * rate));
        for (std::size_t i = 0; i < tick; ++i) {
            const double x = rng.noise() * decay(static_cast<double>(i) / rate, 0.003);
            out[i] += p.click * (x - prev);   // high-passed
            prev = x;
        }
    }
    if (p.sweep > 0) {   // a gliding whine
        double ph = 0;
        const double dur = std::max(1e-3, p.duration);
        for (std::size_t i = 0; i < n; ++i) {
            const double t = static_cast<double>(i) / rate, u = t / dur;
            const double f = p.sweep_from * pitch * std::pow(p.sweep_to / std::max(1.0, p.sweep_from), u) *
                             (1.0 + p.vibrato * std::sin(2 * kPi * 31.0 * t));
            ph += 2 * kPi * std::min(f, nyq) / rate;
            const double env = std::min(1.0, t / 0.004) * (1 - u) * (1 - u);
            out[i] += p.sweep * env * std::sin(ph);
        }
    }
    if (p.whoosh > 0) {   // swelling band-passed air
        Svf f;
        const double dur = std::max(1e-3, p.duration);
        for (std::size_t i = 0; i < n; ++i) {
            const double u = static_cast<double>(i) / rate / dur;
            const double s = std::sin(kPi * u);
            double low, band;
            f.run(rng.noise(), 300.0 * pitch * std::pow(12.0, s), 0.7, rate, &low, &band);
            out[i] += p.whoosh * s * s * band * 1.6;
        }
    }
    if (p.crackle > 0) {   // sparse dying clicks
        double env = 0;
        const double dur = std::max(1e-3, p.duration);
        for (std::size_t i = 0; i < n; ++i) {
            const double t = static_cast<double>(i) / rate;
            if (rng.uniform() < p.crackle_rate * std::exp(-3.0 * t / dur) / rate)
                env += (0.3 + 0.7 * rng.uniform()) * (1.0 - 0.7 * t / dur);
            env *= std::exp(-1.0 / (0.0015 * rate));
            out[i] += p.crackle * env * rng.noise();
        }
    }
    if (p.shards > 0) {   // many little pings
        for (int s = 0; s < p.shard_count; ++s) {
            const double u = rng.uniform(), v = rng.uniform();
            const double start = p.shard_spread * u * u;
            const double f = p.shard_freq * pitch * (0.5 + 1.5 * v);
            if (f >= nyq) continue;
            const double t60 = 0.04 + 0.2 * rng.uniform();
            const double amp = p.shards * (0.3 + 0.7 * rng.uniform()) * (1.0 - 0.6 * u);
            const double ph0 = rng.uniform() * 2 * kPi;
            const std::size_t i0 = static_cast<std::size_t>(start * rate);
            const std::size_t i1 = std::min(n, i0 + static_cast<std::size_t>(t60 * rate));
            for (std::size_t i = i0; i < i1; ++i) {
                const double t = static_cast<double>(i - i0) / rate;
                out[i] += amp * decay(t, t60) * std::sin(ph0 + 2 * kPi * f * t) * std::min(1.0, t / 0.0004);
            }
        }
    }

    // level: peak at 0.9 x gain, after optional saturation; fade the last 5 ms
    double peak = 0;
    for (double x : out) peak = std::max(peak, std::abs(x));
    std::vector<float> res(n, 0.0f);
    if (peak <= 1e-12) return res;
    const double drive = 1.0 + 6.0 * std::max(0.0, p.drive);
    const double norm = p.drive > 0 ? 1.0 / std::tanh(drive) : 1.0;
    const std::size_t fade = std::min(n, static_cast<std::size_t>(0.005 * rate));
    for (std::size_t i = 0; i < n; ++i) {
        double x = out[i] / peak;
        if (p.drive > 0) x = std::tanh(x * drive) * norm;
        if (i >= n - fade) x *= static_cast<double>(n - i) / fade;
        res[i] = static_cast<float>(0.9 * p.gain * x);
    }
    return res;
}

// -- reverb ------------------------------------------------------------------------------------------
Reverb::Reverb(int rate, double room, double damping, double wet, double width) {
    static const int combs[8] = {1116, 1188, 1277, 1356, 1422, 1491, 1557, 1617};
    static const int alls[4] = {556, 441, 341, 225};
    const double s = rate / 44100.0;
    for (int k = 0; k < 8; ++k) {
        combL_[k].buf.assign(static_cast<std::size_t>(combs[k] * s) + 1, 0.0f);
        combR_[k].buf.assign(static_cast<std::size_t>((combs[k] + 23) * s) + 1, 0.0f);
    }
    for (int k = 0; k < 4; ++k) {
        apL_[k].buf.assign(static_cast<std::size_t>(alls[k] * s) + 1, 0.0f);
        apR_[k].buf.assign(static_cast<std::size_t>((alls[k] + 23) * s) + 1, 0.0f);
    }
    feedback_ = static_cast<float>(std::clamp(room, 0.0, 1.0) * 0.28 + 0.7);
    damp_ = static_cast<float>(std::clamp(damping, 0.0, 1.0) * 0.4);
    const double w = std::clamp(width, 0.0, 1.0), v = std::max(0.0, wet) * 3.0;
    wet1_ = static_cast<float>(v * (w / 2 + 0.5));
    wet2_ = static_cast<float>(v * ((1 - w) / 2));
}

void Reverb::process(const float* in, float* left, float* right, std::size_t n) {
    auto comb = [this](Comb& c, float x) {
        const float y = c.buf[c.i];
        c.store = y * (1 - damp_) + c.store * damp_;
        c.buf[c.i] = x + c.store * feedback_;
        if (++c.i >= c.buf.size()) c.i = 0;
        return y;
    };
    auto allpass = [](Allpass& a, float x) {
        const float b = a.buf[a.i];
        a.buf[a.i] = x + b * 0.5f;
        if (++a.i >= a.buf.size()) a.i = 0;
        return b - x;
    };
    for (std::size_t i = 0; i < n; ++i) {
        const float x = in[i] * 0.015f * 2.0f;
        float l = 0, r = 0;
        for (int k = 0; k < 8; ++k) {
            l += comb(combL_[k], x);
            r += comb(combR_[k], x);
        }
        for (int k = 0; k < 4; ++k) {
            l = allpass(apL_[k], l);
            r = allpass(apR_[k], r);
        }
        left[i] += l * wet1_ + r * wet2_;
        right[i] += r * wet1_ + l * wet2_;
    }
}

// -- mixer -------------------------------------------------------------------------------------------
Mixer::Mixer(int rate) : rate_(std::max(8000, rate)) {}

int Mixer::add_sound(std::vector<float> mono) {
    sounds_.push_back(std::move(mono));
    return static_cast<int>(sounds_.size()) - 1;
}

int Mixer::synth(const SynthParams& p) { return add_sound(synthesize(p, rate_)); }

int Mixer::add_pcm(const std::string& data, int channels, int rate, int width, bool is_float) {
    if (channels < 1 || rate < 1 || width < 1 || width > 4 || (is_float && width != 4))
        throw std::invalid_argument("add_pcm: unsupported format");
    const std::size_t frame = static_cast<std::size_t>(channels) * static_cast<std::size_t>(width);
    const std::size_t frames = data.size() / frame;
    const auto* b = reinterpret_cast<const unsigned char*>(data.data());
    std::vector<float> mono(frames, 0.0f);
    for (std::size_t f = 0; f < frames; ++f) {
        double sum = 0;
        for (int c = 0; c < channels; ++c) {
            const unsigned char* q = b + f * frame + static_cast<std::size_t>(c) * width;
            double v = 0;
            if (is_float) {
                float x;
                std::memcpy(&x, q, 4);
                v = x;
            } else if (width == 1) {
                v = (q[0] - 128.0) / 128.0;
            } else if (width == 2) {
                v = static_cast<std::int16_t>(q[0] | (q[1] << 8)) / 32768.0;
            } else if (width == 3) {
                std::int32_t x = q[0] | (q[1] << 8) | (q[2] << 16);
                if (x & 0x800000) x -= 0x1000000;
                v = x / 8388608.0;
            } else {
                const std::int32_t x = static_cast<std::int32_t>(static_cast<std::uint32_t>(q[0]) | (static_cast<std::uint32_t>(q[1]) << 8) |
                                                                 (static_cast<std::uint32_t>(q[2]) << 16) | (static_cast<std::uint32_t>(q[3]) << 24));
                v = x / 2147483648.0;
            }
            sum += v;
        }
        mono[f] = static_cast<float>(sum / channels);
    }
    if (rate != rate_ && frames > 1) {   // cubic Hermite resampling
        const double step = static_cast<double>(rate) / rate_;
        const std::size_t m = static_cast<std::size_t>((frames - 1) / step) + 1;
        std::vector<float> out(m);
        auto at = [&](long long i) { return mono[static_cast<std::size_t>(std::clamp<long long>(i, 0, static_cast<long long>(frames) - 1))]; };
        for (std::size_t j = 0; j < m; ++j) {
            const double x = j * step;
            const long long i = static_cast<long long>(x);
            const double t = x - i;
            const double y0 = at(i - 1), y1 = at(i), y2 = at(i + 1), y3 = at(i + 2);
            const double c1 = 0.5 * (y2 - y0), c2 = y0 - 2.5 * y1 + 2 * y2 - 0.5 * y3, c3 = 0.5 * (y3 - y0) + 1.5 * (y1 - y2);
            out[j] = static_cast<float>(((c3 * t + c2) * t + c1) * t + y1);
        }
        mono.swap(out);
    }
    return add_sound(std::move(mono));
}

int Mixer::add_bus(double room, double damping, double wet, double width) {
    buses_.push_back({room, damping, wet, width});
    return static_cast<int>(buses_.size()) - 1;
}

void Mixer::add_event(int sound, double time, double x, double y, double z, double gain, double pitch, int bus,
                      double send, bool spatial) {
    if (sound < 0 || sound >= sound_count()) throw std::out_of_range("add_event: no such sound");
    if (bus >= static_cast<int>(buses_.size())) throw std::out_of_range("add_event: no such bus");
    events_.push_back({sound, time, x, y, z, gain, std::max(0.01, pitch), send, bus, spatial});
}

void Mixer::set_listener(const std::vector<double>& times, const std::vector<double>& positions,
                         const std::vector<double>& rights) {
    if (positions.size() != times.size() * 3 || rights.size() != times.size() * 3)
        throw std::invalid_argument("set_listener: 3 numbers per time for positions and rights");
    lt_ = times;
    lp_ = positions;
    lr_ = rights;
}

void Mixer::listener_at(double t, double* pos, double* right) const {
    if (lt_.empty()) {
        pos[0] = pos[1] = pos[2] = 0;
        right[0] = 1, right[1] = right[2] = 0;
        return;
    }
    std::size_t k = static_cast<std::size_t>(std::upper_bound(lt_.begin(), lt_.end(), t) - lt_.begin());
    std::size_t a = k == 0 ? 0 : k - 1, b = std::min(k, lt_.size() - 1);
    const double u = (b == a || lt_[b] <= lt_[a]) ? 0.0 : std::clamp((t - lt_[a]) / (lt_[b] - lt_[a]), 0.0, 1.0);
    double len = 0;
    for (int c = 0; c < 3; ++c) {
        pos[c] = lp_[3 * a + c] + (lp_[3 * b + c] - lp_[3 * a + c]) * u;
        right[c] = lr_[3 * a + c] + (lr_[3 * b + c] - lr_[3 * a + c]) * u;
        len += right[c] * right[c];
    }
    len = std::sqrt(len);
    if (len > 1e-9)
        for (int c = 0; c < 3; ++c) right[c] /= len;
    else
        right[0] = 1, right[1] = right[2] = 0;
}

std::vector<float> Mixer::render(double duration) const {
    const std::size_t n = static_cast<std::size_t>(std::max(0.0, duration) * rate_);
    std::vector<float> out(2 * n, 0.0f);
    std::vector<std::vector<float>> bus_in(buses_.size(), std::vector<float>(n, 0.0f));
    constexpr std::size_t kBlock = 64;

    struct Spot {
        double delay, gain, left, right, lp;
    };
    for (const Event& e : events_) {
        const std::vector<float>& s = sounds_[static_cast<std::size_t>(e.sound)];
        if (s.empty()) continue;
        const double len = static_cast<double>(s.size());
        auto spot = [&](double t) {
            Spot r{0.0, e.gain, 1.0, 1.0, 1.0};
            if (!e.spatial) return r;
            double lp[3], rt[3];
            listener_at(t, lp, rt);
            const double dx = e.x - lp[0], dy = e.y - lp[1], dz = e.z - lp[2];
            const double d = std::sqrt(dx * dx + dy * dy + dz * dz);
            r.delay = d / std::max(1.0, speed_of_sound);
            r.gain = e.gain * ref_distance / std::max(ref_distance, d);
            const double pan = d > 1e-6 ? std::clamp((dx * rt[0] + dy * rt[1] + dz * rt[2]) / d, -1.0, 1.0) : 0.0;
            r.left = std::sqrt(1.0 - 0.8 * pan);
            r.right = std::sqrt(1.0 + 0.8 * pan);
            const double fc = 20000.0 / (1.0 + air_absorption * d / 40.0);
            r.lp = 1.0 - std::exp(-2 * kPi * std::min(fc, 0.45 * rate_) / rate_);
            return r;
        };
        // first output sample: the event's time plus its delay then
        const Spot first = spot(e.time);
        long long j = static_cast<long long>(std::floor((e.time + first.delay) * rate_));
        j = std::max<long long>(j, 0);
        double y = 0;   // air low-pass state
        const double send_scale = e.bus >= 0 ? e.send : 0.0;
        while (j < static_cast<long long>(n)) {
            const double t0 = static_cast<double>(j) / rate_, t1 = static_cast<double>(j + kBlock) / rate_;
            const Spot a = spot(t0), b = spot(t1);
            bool done = false;
            for (std::size_t q = 0; q < kBlock && j < static_cast<long long>(n); ++q, ++j) {
                const double u = static_cast<double>(q) / kBlock;
                const double t = static_cast<double>(j) / rate_;
                const double delay = a.delay + (b.delay - a.delay) * u;
                const double src = (t - e.time - delay) * rate_ * e.pitch;
                if (src >= len) {
                    done = true;
                    break;
                }
                if (src < 0) continue;
                const std::size_t i = static_cast<std::size_t>(src);
                const double f = src - static_cast<double>(i);
                const double x = s[i] + (i + 1 < s.size() ? (s[i + 1] - s[i]) * f : -s[i] * f);
                y += a.lp * (x - y);
                const double g = a.gain + (b.gain - a.gain) * u;
                const double v = (e.spatial ? y : x) * g;
                out[2 * static_cast<std::size_t>(j)] += static_cast<float>(v * (a.left + (b.left - a.left) * u));
                out[2 * static_cast<std::size_t>(j) + 1] += static_cast<float>(v * (a.right + (b.right - a.right) * u));
                if (send_scale > 0) {   // rooms carry far sounds better than the direct path does
                    const double near = e.spatial ? std::sqrt(std::max(1e-9, g / std::max(1e-9, e.gain))) : 1.0;
                    bus_in[static_cast<std::size_t>(e.bus)][static_cast<std::size_t>(j)] +=
                        static_cast<float>((e.spatial ? y : x) * e.gain * near * send_scale);
                }
            }
            if (done) break;
        }
    }
    if (!buses_.empty()) {
        std::vector<float> l(n), r(n);
        for (std::size_t k = 0; k < buses_.size(); ++k) {
            std::fill(l.begin(), l.end(), 0.0f);
            std::fill(r.begin(), r.end(), 0.0f);
            Reverb rv(rate_, buses_[k].room, buses_[k].damping, buses_[k].wet, buses_[k].width);
            rv.process(bus_in[k].data(), l.data(), r.data(), n);
            for (std::size_t i = 0; i < n; ++i) {
                out[2 * i] += l[i];
                out[2 * i + 1] += r[i];
            }
        }
    }
    if (master != 1.0)
        for (float& v : out) v = static_cast<float>(v * master);
    return out;
}

std::string Mixer::render_pcm16(double duration, double* peak, bool normalize) const {
    const std::vector<float> f = render(duration);
    std::string pcm(f.size() * 2, '\0');
    double pk = 0;
    for (float v : f) pk = std::max(pk, static_cast<double>(std::abs(v)));
    const double scale = normalize && pk > 1.0 ? 0.98 / pk : 1.0;
    for (std::size_t i = 0; i < f.size(); ++i) {
        double x = f[i] * scale;
        const double ax = std::abs(x);
        if (ax > 0.8) x = std::copysign(0.8 + 0.2 * std::tanh((ax - 0.8) / 0.2), x);   // soft limit
        const auto v = static_cast<std::int16_t>(std::lround(std::clamp(x, -1.0, 1.0) * 32767.0));
        pcm[2 * i] = static_cast<char>(v & 0xff);
        pcm[2 * i + 1] = static_cast<char>((v >> 8) & 0xff);
    }
    if (peak) *peak = pk;
    return pcm;
}

// -- Sound node graph ------------------------------------------------------------------------
namespace {

// PolyBLEP: subtracts the step a naive saw / square makes at a wrap, so they do not alias
double poly_blep(double t, double dt) {
    if (t < dt) {
        t /= dt;
        return t + t - t * t - 1.0;
    }
    if (t > 1.0 - dt) {
        t = (t - 1.0) / dt;
        return t * t + t + t + 1.0;
    }
    return 0.0;
}

struct GraphRng {
    std::uint32_t s;
    explicit GraphRng(std::uint32_t seed) : s(seed * 2654435761u + 0x9E3779B9u) { if (!s) s = 1; }
    double next() {   // -1 .. 1
        s ^= s << 13;
        s ^= s >> 17;
        s ^= s << 5;
        return s * (2.0 / 4294967295.0) - 1.0;
    }
};

}  // namespace

std::vector<float> render_graph(const std::vector<GraphNode>& nodes, double duration, int rate, double impulse) {
    if (rate <= 0) throw std::invalid_argument("rate must be positive");
    const std::size_t n = static_cast<std::size_t>(std::clamp(duration, 0.0, 600.0) * rate);
    std::vector<std::array<std::vector<float>, 2>> outs(nodes.size());
    std::vector<float> result;
    const double inv_rate = 1.0 / rate;

    for (std::size_t ni = 0; ni < nodes.size(); ++ni) {
        const GraphNode& node = nodes[ni];
        // every input as a full signal (constants filled in)
        std::vector<std::vector<float>> in(node.inputs.size());
        for (std::size_t k = 0; k < node.inputs.size(); ++k) {
            const GraphInput& gi = node.inputs[k];
            if (gi.node >= 0) {
                if (static_cast<std::size_t>(gi.node) >= ni)
                    throw std::invalid_argument("sound graph nodes must come after the nodes they read");
                const auto& src = outs[static_cast<std::size_t>(gi.node)][gi.socket == 1 ? 1 : 0];
                in[k] = src.empty() ? std::vector<float>(n, 0.0f) : src;
            } else {
                in[k].assign(n, static_cast<float>(gi.value));
            }
        }
        auto inp = [&](std::size_t k, std::size_t i, double fallback) -> double {
            return k < in.size() ? in[k][i] : fallback;
        };
        std::vector<float>& out = outs[ni][0];
        out.assign(n, 0.0f);
        const std::string& kind = node.kind;

        if (kind == "oscillator") {           // Frequency, Amplitude
            double phase = 0.0;
            for (std::size_t i = 0; i < n; ++i) {
                const double f = std::clamp(inp(0, i, 440.0), 0.0, rate * 0.49);
                const double dt = f * inv_rate;
                double v;
                if (node.mode == "SQUARE") {
                    v = (phase < 0.5 ? 1.0 : -1.0) + poly_blep(phase, dt) - poly_blep(std::fmod(phase + 0.5, 1.0), dt);
                } else if (node.mode == "SAW") {
                    v = 2.0 * phase - 1.0 - poly_blep(phase, dt);
                } else if (node.mode == "TRIANGLE") {
                    v = 1.0 - 4.0 * std::abs(phase - 0.5);
                } else {
                    v = std::sin(2.0 * kPi * phase);
                }
                out[i] = static_cast<float>(v * inp(1, i, 1.0));
                phase += dt;
                phase -= std::floor(phase);
            }
        } else if (kind == "noise") {         // Amplitude
            GraphRng rng(node.seed);
            double b0 = 0, b1 = 0, b2 = 0, b3 = 0, b4 = 0, b5 = 0, b6 = 0, brown = 0;
            for (std::size_t i = 0; i < n; ++i) {
                const double w = rng.next();
                double v = w;
                if (node.mode == "PINK") {     // Paul Kellet's refined filter
                    b0 = 0.99886 * b0 + w * 0.0555179;
                    b1 = 0.99332 * b1 + w * 0.0750759;
                    b2 = 0.96900 * b2 + w * 0.1538520;
                    b3 = 0.86650 * b3 + w * 0.3104856;
                    b4 = 0.55000 * b4 + w * 0.5329522;
                    b5 = -0.7616 * b5 - w * 0.0168980;
                    v = (b0 + b1 + b2 + b3 + b4 + b5 + b6 + w * 0.5362) * 0.11;
                    b6 = w * 0.115926;
                } else if (node.mode == "BROWN") {
                    brown = (brown + 0.02 * w) * 0.998;
                    v = brown * 3.5;
                }
                out[i] = static_cast<float>(v * inp(0, i, 1.0));
            }
        } else if (kind == "envelope") {      // Audio, Attack, Decay, Sustain, Release
            const double hold = std::max(0.0, node.hold);
            double level = 0.0, at_release = -1.0;
            for (std::size_t i = 0; i < n; ++i) {
                const double t = i * inv_rate;
                const double a = std::max(1e-4, inp(1, i, 0.01));
                const double d = std::max(1e-4, inp(2, i, 0.2));
                const double s = std::clamp(inp(3, i, 0.5), 0.0, 1.0);
                const double r = std::max(1e-4, inp(4, i, 0.3));
                if (t < hold) {
                    // attack ramps up; decay falls exponentially (60 dB over `d`) to the sustain
                    level = t < a ? t / a : s + (1.0 - s) * std::exp(-6.9 * (t - a) / d);
                } else {
                    if (at_release < 0.0) at_release = level;
                    level = at_release * std::exp(-6.9 * (t - hold) / r);
                }
                out[i] = static_cast<float>(inp(0, i, 1.0) * level);
            }
        } else if (kind == "filter") {        // Audio, Cutoff, Resonance (Simper's TPT state variable filter)
            double ic1 = 0.0, ic2 = 0.0;
            for (std::size_t i = 0; i < n; ++i) {
                const double fc = std::clamp(inp(1, i, 1000.0), 10.0, rate * 0.45);
                // damping 2 (no resonance) .. 2e-4 (Q 5000: a struck bell rings for seconds)
                const double k = std::max(2e-4, 2.0 * (1.0 - std::clamp(inp(2, i, 0.2), 0.0, 1.0)));
                const double g = std::tan(kPi * fc * inv_rate);
                const double a1 = 1.0 / (1.0 + g * (g + k)), a2 = g * a1, a3 = g * a2;
                const double v0 = inp(0, i, 0.0);
                const double v3 = v0 - ic2;
                const double v1 = a1 * ic1 + a2 * v3;
                const double v2 = ic2 + a2 * ic1 + a3 * v3;
                ic1 = 2.0 * v1 - ic1;
                ic2 = 2.0 * v2 - ic2;
                double v = v2;
                if (node.mode == "HIGHPASS") v = v0 - k * v1 - v2;
                else if (node.mode == "BANDPASS") v = v1;
                out[i] = static_cast<float>(v);
            }
        } else if (kind == "mix") {           // A, B, Fac
            for (std::size_t i = 0; i < n; ++i) {
                const double f = std::clamp(inp(2, i, 0.5), 0.0, 1.0);
                out[i] = static_cast<float>(inp(0, i, 0.0) * (1.0 - f) + inp(1, i, 0.0) * f);
            }
        } else if (kind == "math") {          // A, B
            for (std::size_t i = 0; i < n; ++i) {
                const double a = inp(0, i, 0.0), b = inp(1, i, 0.0);
                double v;
                if (node.mode == "ADD") v = a + b;
                else if (node.mode == "SUBTRACT") v = a - b;
                else if (node.mode == "DIVIDE") v = std::abs(b) > 1e-9 ? a / b : 0.0;
                else if (node.mode == "MINIMUM") v = std::min(a, b);
                else if (node.mode == "MAXIMUM") v = std::max(a, b);
                else if (node.mode == "ABSOLUTE") v = std::abs(a);
                else if (node.mode == "MULTIPLY_ADD") v = a * b + inp(2, i, 0.0);
                else v = a * b;
                out[i] = static_cast<float>(v);
            }
        } else if (kind == "delay") {         // Audio, Time, Feedback, Mix: an echo
            const std::size_t cap = static_cast<std::size_t>(4.0 * rate) + 2;
            std::vector<float> buf(cap, 0.0f);
            std::size_t w = 0;
            for (std::size_t i = 0; i < n; ++i) {
                const double d = std::clamp(inp(1, i, 0.25), inv_rate, 4.0) * rate;
                const double fb = std::clamp(inp(2, i, 0.4), 0.0, 0.95);
                const double wet = std::clamp(inp(3, i, 0.5), 0.0, 1.0);
                double rp = static_cast<double>(w) - d;
                while (rp < 0) rp += static_cast<double>(cap);
                const std::size_t r0 = static_cast<std::size_t>(rp) % cap, r1 = (r0 + 1) % cap;
                const double fr = rp - std::floor(rp);
                const double echo = buf[r0] * (1.0 - fr) + buf[r1] * fr;
                const double x = inp(0, i, 0.0);
                buf[w] = static_cast<float>(x + echo * fb);
                w = (w + 1) % cap;
                out[i] = static_cast<float>(x + echo * wet);
            }
        } else if (kind == "distortion") {    // Audio, Drive
            for (std::size_t i = 0; i < n; ++i) {
                const double drive = 1.0 + 24.0 * std::clamp(inp(1, i, 0.3), 0.0, 1.0);
                const double x = inp(0, i, 0.0) * drive;
                double v;
                if (node.mode == "HARD") v = std::clamp(x, -1.0, 1.0);
                else if (node.mode == "FOLD") v = std::sin(x * kPi * 0.5);
                else v = std::tanh(x) / std::tanh(drive);
                out[i] = static_cast<float>(v);
            }
        } else if (kind == "event") {         // -> Trigger (a one-sample click at the start), Impulse
            if (n) out[0] = 1.0f;
            outs[ni][1].assign(n, static_cast<float>(impulse));
        } else if (kind == "output") {        // Audio
            result = in.empty() ? std::vector<float>(n, 0.0f) : in[0];
            if (node.mode == "NORMALIZE") {
                float peak = 0.0f;
                for (float v : result) peak = std::max(peak, std::abs(v));
                if (peak > 1e-9f)
                    for (float& v : result) v *= 0.9f / peak;
            }
            for (float& v : result) v = std::isfinite(v) ? std::clamp(v, -1.0f, 1.0f) : 0.0f;
            return result;
        } else {
            throw std::invalid_argument("unknown sound node " + kind);
        }
    }
    result = nodes.empty() ? std::vector<float>(n, 0.0f) : outs.back()[0];
    for (float& v : result) v = std::isfinite(v) ? std::clamp(v, -1.0f, 1.0f) : 0.0f;
    return result;
}

}  // namespace easy3d::audio
