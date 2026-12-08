#include "easy3d/hdr.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <fstream>
#include <iterator>
#include <sstream>
#include <stdexcept>

namespace easy3d {

namespace {

void rgbe_to_float(const unsigned char* e, float* out) {
    if (e[3] == 0) {
        out[0] = out[1] = out[2] = 0.0f;
        return;
    }
    const float f = std::ldexp(1.0f, static_cast<int>(e[3]) - (128 + 8));
    out[0] = (e[0] + 0.5f) * f;
    out[1] = (e[1] + 0.5f) * f;
    out[2] = (e[2] + 0.5f) * f;
}

}  // namespace

HdrImage decode_hdr(const std::vector<unsigned char>& data) {
    size_t pos = 0;
    auto read_line = [&]() {
        std::string line;
        while (pos < data.size() && data[pos] != '\n') line.push_back(static_cast<char>(data[pos++]));
        if (pos >= data.size()) throw std::runtime_error("HDR: truncated header");
        ++pos;
        return line;
    };
    const std::string magic = read_line();
    if (magic.rfind("#?", 0) != 0) throw std::runtime_error("HDR: not a Radiance file");
    bool rgbe = false;
    for (;;) {
        const std::string line = read_line();
        if (line.empty()) break;
        if (line.rfind("FORMAT=", 0) == 0) {
            if (line != "FORMAT=32-bit_rle_rgbe") throw std::runtime_error("HDR: unsupported " + line);
            rgbe = true;
        }
    }
    (void)rgbe;   // files without a FORMAT line are RGBE by convention
    const std::string res = read_line();
    int w = 0, h = 0;
    std::string ya, xa;
    std::istringstream rs(res);
    if (!(rs >> ya >> h >> xa >> w) || ya != "-Y" || xa != "+X")
        throw std::runtime_error("HDR: unsupported orientation '" + res + "' (only -Y h +X w)");
    if (w <= 0 || h <= 0 || w > 65536 || h > 65536) throw std::runtime_error("HDR: bad size");

    HdrImage img;
    img.width = w;
    img.height = h;
    img.rgb.resize(static_cast<size_t>(w) * h * 3);
    std::vector<unsigned char> line(static_cast<size_t>(w) * 4);
    auto need = [&](size_t n) {
        if (pos + n > data.size()) throw std::runtime_error("HDR: truncated pixel data");
    };
    for (int y = 0; y < h; ++y) {
        need(4);
        const unsigned char* p = &data[pos];
        const bool rle = w >= 8 && w < 32768 && p[0] == 2 && p[1] == 2 && (p[2] & 0x80) == 0 &&
                         ((p[2] << 8) | p[3]) == w;
        if (rle) {
            pos += 4;
            for (int c = 0; c < 4; ++c) {   // channels are stored one after another
                int x = 0;
                while (x < w) {
                    need(1);
                    int count = data[pos++];
                    if (count > 128) {
                        count -= 128;
                        if (x + count > w) throw std::runtime_error("HDR: bad RLE run");
                        need(1);
                        const unsigned char v = data[pos++];
                        for (int i = 0; i < count; ++i) line[(x++) * 4 + c] = v;
                    } else {
                        if (count == 0 || x + count > w) throw std::runtime_error("HDR: bad RLE dump");
                        need(count);
                        for (int i = 0; i < count; ++i) line[(x++) * 4 + c] = data[pos++];
                    }
                }
            }
        } else {   // flat scanline (old-style RLE is not used by any current writer)
            need(static_cast<size_t>(w) * 4);
            std::memcpy(line.data(), &data[pos], static_cast<size_t>(w) * 4);
            pos += static_cast<size_t>(w) * 4;
        }
        float* out = &img.rgb[static_cast<size_t>(y) * w * 3];
        for (int x = 0; x < w; ++x) rgbe_to_float(&line[x * 4], out + x * 3);
    }
    return img;
}

HdrImage load_hdr(const std::string& path) {
    std::ifstream f(path, std::ios::binary);
    if (!f) throw std::runtime_error("HDR: cannot open " + path);
    std::vector<unsigned char> data((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
    return decode_hdr(data);
}

EnvSampling build_env_sampling(int w, int h, const std::vector<float>& rgb) {
    if (w <= 0 || h <= 0 || rgb.size() != static_cast<size_t>(w) * h * 3)
        throw std::invalid_argument("environment size does not match its pixels");
    constexpr double PI = 3.14159265358979323846;
    EnvSampling s;
    s.marginal.resize(static_cast<size_t>(h) + 1);
    s.conditional.resize(static_cast<size_t>(h) * (w + 1));
    s.pdf.resize(static_cast<size_t>(w) * h);
    std::vector<double> lum(static_cast<size_t>(w) * h), func(static_cast<size_t>(w) * h), rows(h);
    for (size_t i = 0; i < lum.size(); ++i)
        lum[i] = std::max(0.0, 0.2126 * rgb[i * 3] + 0.7152 * rgb[i * 3 + 1] + 0.0722 * rgb[i * 3 + 2]);
    double total = 0.0;
    for (int y = 0; y < h; ++y) {
        const double sin_t = std::sin(PI * (y + 0.5) / h);
        double row = 0.0;
        for (int x = 0; x < w; ++x) {
            // The renderer looks the environment up with bilinear filtering, which spreads a bright
            // texel (the sun) into its neighbours. Sampling by the brightest texel of the 3x3
            // neighbourhood covers that fringe; otherwise BSDF rays find it unsampled -> fireflies.
            double m = 0.0;
            for (int dy = -1; dy <= 1; ++dy) {
                const int yy = std::clamp(y + dy, 0, h - 1);
                for (int dx = -1; dx <= 1; ++dx) {
                    const int xx = (x + dx + w) % w;   // longitude wraps
                    m = std::max(m, lum[static_cast<size_t>(yy) * w + xx]);
                }
            }
            // A small floor keeps every direction reachable.
            const double f = (m + 1e-4) * sin_t;
            func[static_cast<size_t>(y) * w + x] = f;
            row += f;
        }
        rows[y] = row;
        total += row;
    }
    s.integral = total;
    double acc = 0.0;
    s.marginal[0] = 0.0f;
    for (int y = 0; y < h; ++y) {
        acc += rows[y];
        s.marginal[y + 1] = static_cast<float>(acc / total);
        float* c = &s.conditional[static_cast<size_t>(y) * (w + 1)];
        double racc = 0.0;
        c[0] = 0.0f;
        for (int x = 0; x < w; ++x) {
            racc += func[static_cast<size_t>(y) * w + x];
            c[x + 1] = static_cast<float>(racc / rows[y]);
            s.pdf[static_cast<size_t>(y) * w + x] =
                static_cast<float>(func[static_cast<size_t>(y) * w + x] * w * h / total);
        }
        c[w] = 1.0f;
    }
    s.marginal[h] = 1.0f;
    return s;
}

}  // namespace easy3d
