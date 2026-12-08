// Procedural SFX synthesis (sound maker). TODO(impl): oscillators, noise, ADSR, filters, reverb.
#include <string>
#include <vector>

namespace easy3d {

std::vector<float> synth_generate(const std::string& /*preset*/, int sample_rate, double duration) {
    // TODO(impl): real DSP. Returns silence of the requested length for now.
    const size_t n = static_cast<size_t>(sample_rate * duration);
    return std::vector<float>(n, 0.0f);
}

}  // namespace easy3d
