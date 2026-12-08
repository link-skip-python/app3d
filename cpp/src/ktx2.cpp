#include "easy3d/ktx2.hpp"

#include <limits>
#include <mutex>
#include <stdexcept>

#include "basisu_transcoder.h"

namespace easy3d {

Ktx2Image decode_ktx2(const uint8_t* data, size_t size) {
    static std::once_flag once;
    std::call_once(once, [] { basist::basisu_transcoder_init(); });
    if (size > std::numeric_limits<uint32_t>::max()) throw std::runtime_error("KTX2 file too large");
    basist::ktx2_transcoder tr;
    if (!tr.init(data, static_cast<uint32_t>(size))) throw std::runtime_error("not a KTX2 file Easy3D can read");
    if (tr.get_levels() == 0 || tr.get_width() == 0 || tr.get_height() == 0)
        throw std::runtime_error("KTX2 file has no image");
    if (tr.get_width() > 16384 || tr.get_height() > 16384) throw std::runtime_error("KTX2 image too large");
    if (!tr.start_transcoding()) throw std::runtime_error("KTX2: cannot start transcoding");
    Ktx2Image img;
    img.width = static_cast<int>(tr.get_width());
    img.height = static_cast<int>(tr.get_height());
    img.srgb = tr.is_srgb();
    const uint32_t pixels = tr.get_width() * tr.get_height();
    img.rgba.resize(static_cast<size_t>(pixels) * 4);
    if (!tr.transcode_image_level(0, 0, 0, img.rgba.data(), pixels, basist::transcoder_texture_format::cTFRGBA32))
        throw std::runtime_error("KTX2: transcoding failed");
    return img;
}

}  // namespace easy3d
