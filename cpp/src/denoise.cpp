#include "easy3d/denoise.hpp"

#include <stdexcept>

#include "OpenImageDenoise/oidn.h"

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <dlfcn.h>
#endif

namespace easy3d {

namespace {

#ifdef _WIN32
using Lib = HMODULE;
Lib open_lib(const std::string& path) {
    std::wstring w(path.begin(), path.end());
    // dependencies (OpenImageDenoise_core, tbb12, the device modules) load from the same folder
    return LoadLibraryExW(w.c_str(), nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
}
void* symbol(Lib lib, const char* name) { return reinterpret_cast<void*>(GetProcAddress(lib, name)); }
void close_lib(Lib lib) { FreeLibrary(lib); }
const char* LIB_NAME = "OpenImageDenoise.dll";
#else
using Lib = void*;
Lib open_lib(const std::string& path) { return dlopen(path.c_str(), RTLD_NOW | RTLD_LOCAL); }
void* symbol(Lib lib, const char* name) { return dlsym(lib, name); }
void close_lib(Lib lib) { dlclose(lib); }
const char* LIB_NAME = "libOpenImageDenoise.so.2";
#endif

}  // namespace

struct Denoiser::Impl {
    Lib lib = nullptr;
    OIDNDevice dev = nullptr;
    decltype(&oidnNewDevice) newDevice = nullptr;
    decltype(&oidnCommitDevice) commitDevice = nullptr;
    decltype(&oidnReleaseDevice) releaseDevice = nullptr;
    decltype(&oidnGetDeviceError) getError = nullptr;
    decltype(&oidnGetDeviceInt) getInt = nullptr;
    decltype(&oidnNewBuffer) newBuffer = nullptr;
    decltype(&oidnWriteBuffer) writeBuffer = nullptr;
    decltype(&oidnReadBuffer) readBuffer = nullptr;
    decltype(&oidnReleaseBuffer) releaseBuffer = nullptr;
    decltype(&oidnNewFilter) newFilter = nullptr;
    decltype(&oidnSetFilterImage) setImage = nullptr;
    decltype(&oidnSetFilterBool) setBool = nullptr;
    decltype(&oidnSetFilterInt) setInt = nullptr;
    decltype(&oidnCommitFilter) commitFilter = nullptr;
    decltype(&oidnExecuteFilter) execute = nullptr;
    decltype(&oidnReleaseFilter) releaseFilter = nullptr;

    template <typename F>
    void load(F& fn, const char* name) {
        fn = reinterpret_cast<F>(symbol(lib, name));
        if (!fn) throw std::runtime_error(std::string("OpenImageDenoise lacks ") + name);
    }

    void check(const char* what) const {
        const char* msg = nullptr;
        if (getError(dev, &msg) != OIDN_ERROR_NONE)
            throw std::runtime_error(std::string("OpenImageDenoise ") + what + ": " + (msg ? msg : "error"));
    }
};

Denoiser::Denoiser(const std::string& folder) : impl_(std::make_unique<Impl>()) {
    Impl& d = *impl_;
    std::string path = folder;
    if (!path.empty() && path.back() != '/' && path.back() != '\\') path += '/';
    path += LIB_NAME;
    d.lib = open_lib(path);
    if (!d.lib) throw std::runtime_error("cannot load " + path);
    d.load(d.newDevice, "oidnNewDevice");
    d.load(d.commitDevice, "oidnCommitDevice");
    d.load(d.releaseDevice, "oidnReleaseDevice");
    d.load(d.getError, "oidnGetDeviceError");
    d.load(d.getInt, "oidnGetDeviceInt");
    d.load(d.newBuffer, "oidnNewBuffer");
    d.load(d.writeBuffer, "oidnWriteBuffer");
    d.load(d.readBuffer, "oidnReadBuffer");
    d.load(d.releaseBuffer, "oidnReleaseBuffer");
    d.load(d.newFilter, "oidnNewFilter");
    d.load(d.setImage, "oidnSetFilterImage");
    d.load(d.setBool, "oidnSetFilterBool");
    d.load(d.setInt, "oidnSetFilterInt");
    d.load(d.commitFilter, "oidnCommitFilter");
    d.load(d.execute, "oidnExecuteFilter");
    d.load(d.releaseFilter, "oidnReleaseFilter");
    d.dev = d.newDevice(OIDN_DEVICE_TYPE_DEFAULT);
    if (!d.dev) {
        close_lib(d.lib);
        throw std::runtime_error("OpenImageDenoise found no device");
    }
    d.commitDevice(d.dev);
    d.check("device");
}

Denoiser::~Denoiser() {
    if (!impl_) return;
    if (impl_->dev) impl_->releaseDevice(impl_->dev);
    // The library stays loaded: OIDN's device threads may still be winding down.
}

std::string Denoiser::device() const {
    switch (impl_->getInt(impl_->dev, "type")) {
    case OIDN_DEVICE_TYPE_CPU: return "CPU";
    case OIDN_DEVICE_TYPE_CUDA: return "CUDA";
    case OIDN_DEVICE_TYPE_HIP: return "HIP";
    case OIDN_DEVICE_TYPE_SYCL: return "SYCL";
    case OIDN_DEVICE_TYPE_METAL: return "Metal";
    default: return "unknown";
    }
}

std::vector<float> Denoiser::denoise(int w, int h, const std::vector<float>& color, const std::vector<float>& albedo,
                                     const std::vector<float>& normal, int quality) const {
    const Impl& d = *impl_;
    const size_t n = static_cast<size_t>(w) * h * 3;
    if (w <= 0 || h <= 0 || color.size() != n) throw std::invalid_argument("denoise: colour needs w*h*3 floats");
    const bool aux = albedo.size() == n && normal.size() == n;
    const size_t bytes = n * sizeof(float);
    OIDNBuffer cb = d.newBuffer(d.dev, bytes), ab = nullptr, nb = nullptr, ob = d.newBuffer(d.dev, bytes);
    d.writeBuffer(cb, 0, bytes, color.data());
    if (aux) {
        ab = d.newBuffer(d.dev, bytes);
        nb = d.newBuffer(d.dev, bytes);
        d.writeBuffer(ab, 0, bytes, albedo.data());
        d.writeBuffer(nb, 0, bytes, normal.data());
    }
    OIDNFilter f = d.newFilter(d.dev, "RT");
    d.setImage(f, "color", cb, OIDN_FORMAT_FLOAT3, w, h, 0, 0, 0);
    if (aux) {
        d.setImage(f, "albedo", ab, OIDN_FORMAT_FLOAT3, w, h, 0, 0, 0);
        d.setImage(f, "normal", nb, OIDN_FORMAT_FLOAT3, w, h, 0, 0, 0);
    }
    d.setImage(f, "output", ob, OIDN_FORMAT_FLOAT3, w, h, 0, 0, 0);
    d.setBool(f, "hdr", true);
    d.setInt(f, "quality", quality <= 0 ? OIDN_QUALITY_FAST : quality == 1 ? OIDN_QUALITY_BALANCED : OIDN_QUALITY_HIGH);
    d.commitFilter(f);
    d.execute(f);
    std::vector<float> out(n);
    d.readBuffer(ob, 0, bytes, out.data());
    d.releaseFilter(f);
    for (OIDNBuffer b : {cb, ab, nb, ob})
        if (b) d.releaseBuffer(b);
    d.check("denoise");
    return out;
}

}  // namespace easy3d
