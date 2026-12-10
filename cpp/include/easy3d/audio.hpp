// Sound (src/easy3d/audio): a procedural sound-effect synthesizer, Freeverb-style reverb and a
// spatial mixer that renders a scene's sounds as heard from a moving listener (the camera).
#pragma once

#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace easy3d::audio {

// A struck or ringing object: a decaying sine at `freq` Hz, `t60` seconds to fall 60 dB.
struct Mode {
    double freq = 440.0;
    double t60 = 0.3;
    double amp = 1.0;
};

// Every sound effect is a mix of a few layers; presets (audio/synth.py) fill in the ones they use.
struct SynthParams {
    double duration = 1.0;      // s
    double pitch = 1.0;         // scales every frequency
    double gain = 1.0;
    // noise burst: white noise through a resonant low-pass that closes as it decays
    double noise = 0.0;
    double noise_attack = 0.001;
    double noise_decay = 0.2;   // s to fall 60 dB
    double brightness = 0.6;    // 0..1: low-pass cutoff (≈ 200 Hz .. 16 kHz)
    double resonance = 0.2;     // 0..1
    // punch: a body thump, a sine falling from 4 x punch_freq to punch_freq
    double punch = 0.0;
    double punch_freq = 60.0;
    double punch_decay = 0.12;
    // modes: struck resonances (metal rings, wood knocks, glass pings), excited by a click
    std::vector<Mode> modes;
    double click = 0.3;         // how sharp the strike is (adds a short noise tick)
    // sweep: a tone gliding from sweep_from to sweep_to Hz (a ricochet's whine)
    double sweep = 0.0;
    double sweep_from = 2400.0;
    double sweep_to = 800.0;
    double vibrato = 0.0;       // depth, fraction of the frequency
    // whoosh: noise through a band-pass that sweeps up then down, swelling in the middle
    double whoosh = 0.0;
    // crackle: sparse random clicks dying away (debris, embers)
    double crackle = 0.0;
    double crackle_rate = 60.0; // clicks per second at the start
    // shards: many short high pings at random moments (breaking glass, falling debris)
    double shards = 0.0;
    int shard_count = 24;
    double shard_freq = 3500.0;
    double shard_spread = 0.5;  // s over which they fall
    double drive = 0.0;         // soft saturation (gunshots, explosions)
    std::uint32_t seed = 1;
};

// Mono samples in [-1, 1] at `rate` Hz.
std::vector<float> synthesize(const SynthParams& p, int rate);

// Freeverb (Jezar's public-domain design): 8 parallel low-pass combs and 4 all-passes per side.
class Reverb {
public:
    Reverb(int rate, double room, double damping, double wet, double width);
    void process(const float* in, float* left, float* right, std::size_t n);   // adds into left / right

private:
    struct Comb {
        std::vector<float> buf;
        std::size_t i = 0;
        float store = 0;
    };
    struct Allpass {
        std::vector<float> buf;
        std::size_t i = 0;
    };
    std::array<Comb, 8> combL_, combR_;
    std::array<Allpass, 4> apL_, apR_;
    float feedback_, damp_, wet1_, wet2_;
};

// Renders sounds placed in time and space as heard by a listener following a path. Sounds are
// mono buffers; an event plays one from a time at a point (or flat, non-spatial: music, voice).
// Spatial events are delayed by distance / 343 m/s (so a far explosion is heard late, and a
// moving listener hears Doppler), fall off with distance, lose treble in the air, and are
// panned by direction. Reverb buses (rooms, reverb zones) take a send from each event.
class Mixer {
public:
    explicit Mixer(int rate = 48000);

    int add_sound(std::vector<float> mono);
    int synth(const SynthParams& p);
    // PCM from a file: little-endian, 8 (unsigned), 16, 24 or 32-bit integers, or 32-bit float
    // (width 4, is_float), any channel count (mixed to mono), resampled to the mixer's rate
    int add_pcm(const std::string& data, int channels, int rate, int width, bool is_float);
    const std::vector<float>& sound(int id) const { return sounds_.at(static_cast<std::size_t>(id)); }
    int sound_count() const { return static_cast<int>(sounds_.size()); }

    int add_bus(double room, double damping, double wet, double width);
    void add_event(int sound, double time, double x, double y, double z, double gain, double pitch, int bus,
                   double send, bool spatial);
    // Listener samples: times (s), positions xyz and right-hand unit vectors xyz.
    void set_listener(const std::vector<double>& times, const std::vector<double>& positions,
                      const std::vector<double>& rights);

    double ref_distance = 2.0;     // m at which a sound plays at its own level
    double speed_of_sound = 343.0;
    double air_absorption = 1.0;   // 0 = none
    double master = 1.0;

    // Interleaved stereo float of `duration` seconds.
    std::vector<float> render(double duration) const;
    // The same as 16-bit little-endian PCM, soft-limited; peak is the loudest sample before it.
    // normalize: a mix louder than full scale is first turned down to peak at 0.98.
    std::string render_pcm16(double duration, double* peak = nullptr, bool normalize = false) const;
    int rate() const { return rate_; }

private:
    struct Event {
        int sound;
        double time, x, y, z, gain, pitch, send;
        int bus;
        bool spatial;
    };
    struct Bus {
        double room, damping, wet, width;
    };
    void listener_at(double t, double* pos, double* right) const;

    int rate_;
    std::vector<std::vector<float>> sounds_;
    std::vector<Event> events_;
    std::vector<Bus> buses_;
    std::vector<double> lt_, lp_, lr_;
};

// -- Sound node graph (the SOUND node tree, audio/sound_graph.py) ---------------------------
// Nodes come in dependency order; an input is a constant or the output `socket` of an earlier
// node, sampled per sample (so any signal can modulate any parameter: FM, filter sweeps...).
struct GraphInput {
    int node = -1;      // < 0: constant `value`
    int socket = 0;
    double value = 0.0;
};

struct GraphNode {
    std::string kind;   // oscillator noise envelope filter mix math delay distortion event output
    std::vector<GraphInput> inputs;
    std::string mode;   // waveform / noise colour / filter type / math operation
    double hold = 0.25; // envelope: s the gate stays open before the release
    std::uint32_t seed = 1;
};

// Mono samples of node `output`'s first input (or of the last node) for `duration` s.
// impulse: the strength the Simulation Event node reports (a hit's speed, 0..1).
std::vector<float> render_graph(const std::vector<GraphNode>& nodes, double duration, int rate, double impulse);

}  // namespace easy3d::audio
