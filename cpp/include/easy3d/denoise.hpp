#pragma once
// Intel Open Image Denoise, loaded at runtime from a folder holding OpenImageDenoise.dll (so the
// app runs without it). Picks the fastest device OIDN finds: CUDA on NVIDIA GPUs, else the CPU.
#include <memory>
#include <string>
#include <vector>

namespace easy3d {

class Denoiser {
public:
    // Throws std::runtime_error if the library cannot be loaded or has no usable device.
    explicit Denoiser(const std::string& folder);
    ~Denoiser();
    Denoiser(const Denoiser&) = delete;
    Denoiser& operator=(const Denoiser&) = delete;

    std::string device() const;   // "CUDA", "CPU"...

    // rgb float images (w * h * 3). albedo / normal may be empty. quality: 0 fast, 1 balanced,
    // 2 high. Returns the denoised colour.
    std::vector<float> denoise(int w, int h, const std::vector<float>& color, const std::vector<float>& albedo,
                               const std::vector<float>& normal, int quality = 2) const;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

}  // namespace easy3d
