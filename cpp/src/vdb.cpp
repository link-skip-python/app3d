// OpenVDB file reader: float grids (Tree_float_5_4_3, optionally saved as half) into a dense block.
//
// Layout of a .vdb file (format 222+): header, file metadata, grid descriptors (name, type and the
// byte range of each grid). A grid is: compression flags, metadata, transform (map type + values),
// topology (root -> 32^3 internal -> 16^3 internal -> 8^3 leaf masks and tile values), then the
// leaf buffers in the same order. Values may be mask-compressed (only active voxels stored, the
// rest rebuilt from up to two inactive values) and Blosc-compressed (LZ4 codec, byte shuffle).
#include "easy3d/vdb.hpp"

#include <algorithm>
#include <bit>
#include <cmath>
#include <cstring>
#include <fstream>
#include <stdexcept>

namespace easy3d {

namespace {

[[noreturn]] void fail(const std::string& msg) { throw std::runtime_error("VDB: " + msg); }

constexpr uint32_t COMPRESS_ZIP = 0x1, COMPRESS_ACTIVE_MASK = 0x2, COMPRESS_BLOSC = 0x4;
constexpr uint32_t MIN_VERSION = 222;   // OPENVDB_FILE_VERSION_NODE_MASK_COMPRESSION

struct Reader {
    const uint8_t* p;
    const uint8_t* end;
    void need(size_t n) const {
        if (static_cast<size_t>(end - p) < n) fail("unexpected end of data");
    }
    template <typename T>
    T get() {
        need(sizeof(T));
        T v;
        std::memcpy(&v, p, sizeof(T));
        p += sizeof(T);
        return v;
    }
    std::string str() {
        const uint32_t n = get<uint32_t>();
        need(n);
        std::string s(reinterpret_cast<const char*>(p), n);
        p += n;
        return s;
    }
    const uint8_t* take(size_t n) {
        need(n);
        const uint8_t* r = p;
        p += n;
        return r;
    }
    void skip(size_t n) { take(n); }
};

float half_to_float(uint16_t h) {
    const uint32_t s = static_cast<uint32_t>(h & 0x8000u) << 16;
    uint32_t e = (h >> 10) & 0x1Fu, m = h & 0x3FFu, f;
    if (e == 0) {
        if (m == 0) {
            f = s;
        } else {   // subnormal
            e = 113;
            while (!(m & 0x400u)) {
                m <<= 1;
                --e;
            }
            f = s | (e << 23) | ((m & 0x3FFu) << 13);
        }
    } else if (e == 31) {
        f = s | 0x7F800000u | (m << 13);
    } else {
        f = s | ((e + 112) << 23) | (m << 13);
    }
    float out;
    std::memcpy(&out, &f, 4);
    return out;
}

bool bit(const std::vector<uint64_t>& mask, size_t i) { return (mask[i >> 6] >> (i & 63)) & 1u; }

std::vector<uint64_t> load_mask(Reader& r, size_t bits) {
    std::vector<uint64_t> m(bits / 64);
    std::memcpy(m.data(), r.take(bits / 8), bits / 8);
    return m;
}

size_t count_on(const std::vector<uint64_t>& m) {
    size_t n = 0;
    for (uint64_t w : m) n += static_cast<size_t>(std::popcount(w));
    return n;
}

struct GridContext {
    uint32_t compression = 0;
    bool half = false;
    float background = 0.0f;
};

// io::readData: n values, plain or Blosc framed (int64 size; <= 0 = stored uncompressed).
void read_data(Reader& r, const GridContext& g, float* dst, size_t n) {
    const size_t elem = g.half ? 2 : 4;
    const size_t want = n * elem;
    std::vector<uint8_t> decoded;
    const uint8_t* bytes = nullptr;
    if (g.compression & (COMPRESS_BLOSC | COMPRESS_ZIP)) {
        const int64_t size = r.get<int64_t>();
        if (size <= 0) {
            if (static_cast<size_t>(-size) != want)
                fail("stored value count does not match its node (" + std::to_string(-size) + " bytes, " +
                     std::to_string(want) + " expected)");
            bytes = r.take(want);
        } else if (g.compression & COMPRESS_BLOSC) {
            decoded = blosc_decompress(r.take(static_cast<size_t>(size)), static_cast<size_t>(size));
            if (decoded.size() != want) fail("Blosc block has the wrong size");
            bytes = decoded.data();
        } else {
            decoded = zlib_decompress(r.take(static_cast<size_t>(size)), static_cast<size_t>(size), want);
            if (decoded.size() != want) fail("ZIP block has the wrong size");
            bytes = decoded.data();
        }
    } else {
        bytes = r.take(want);
    }
    if (g.half) {
        for (size_t i = 0; i < n; ++i) {
            uint16_t h;
            std::memcpy(&h, bytes + i * 2, 2);
            dst[i] = half_to_float(h);
        }
    } else {
        std::memcpy(dst, bytes, want);
    }
}

// io::readCompressedValues
void read_values(Reader& r, const GridContext& g, float* dst, size_t count, const std::vector<uint64_t>& value_mask) {
    enum { NO_MASK_OR_INACTIVE_VALS, NO_MASK_AND_MINUS_BG, NO_MASK_AND_ONE_INACTIVE_VAL, MASK_AND_NO_INACTIVE_VALS,
           MASK_AND_ONE_INACTIVE_VAL, MASK_AND_TWO_INACTIVE_VALS, NO_MASK_AND_ALL_VALS };
    const int8_t meta = r.get<int8_t>();
    if (meta < 0 || meta > NO_MASK_AND_ALL_VALS) fail("corrupt node value header");
    float inactive1 = g.background, inactive0 = meta == NO_MASK_OR_INACTIVE_VALS ? g.background : -g.background;
    if (meta == NO_MASK_AND_ONE_INACTIVE_VAL || meta == MASK_AND_ONE_INACTIVE_VAL || meta == MASK_AND_TWO_INACTIVE_VALS) {
        inactive0 = r.get<float>();
        if (meta == MASK_AND_TWO_INACTIVE_VALS) inactive1 = r.get<float>();
    }
    std::vector<uint64_t> selection;
    if (meta == MASK_AND_NO_INACTIVE_VALS || meta == MASK_AND_ONE_INACTIVE_VAL || meta == MASK_AND_TWO_INACTIVE_VALS)
        selection = load_mask(r, count);
    const bool masked = (g.compression & COMPRESS_ACTIVE_MASK) && meta != NO_MASK_AND_ALL_VALS;
    if (!masked) {
        read_data(r, g, dst, count);
        return;
    }
    const size_t n = count_on(value_mask);
    std::vector<float> tmp(n);
    // Full floats are framed even when there are none (an 8-byte size of 0); half floats are not
    // (io::HalfWriter returns early).
    if (n > 0 || !g.half) read_data(r, g, tmp.data(), n);
    for (size_t i = 0, t = 0; i < count; ++i) {
        if (bit(value_mask, i)) dst[i] = tmp[t++];
        else dst[i] = !selection.empty() && bit(selection, i) ? inactive1 : inactive0;
    }
}

struct Box {
    std::array<int, 3> lo, hi;   // [lo, hi)
    float value;
};

struct Topology {
    std::vector<std::array<int, 3>> leaves;   // origins, in buffer order
    std::vector<Box> tiles;                   // active internal / root tiles
};

std::array<int, 3> offset(uint32_t i, int log2) {
    const uint32_t m = (1u << log2) - 1u;
    return {static_cast<int>(i >> (2 * log2)), static_cast<int>((i >> log2) & m), static_cast<int>(i & m)};
}

void read_internal(Reader& r, const GridContext& g, int log2, int child_log2, std::array<int, 3> origin, Topology& t) {
    const size_t n = size_t(1) << (3 * log2);
    const int child_dim = 1 << child_log2;
    const auto child_mask = load_mask(r, n);
    const auto value_mask = load_mask(r, n);
    std::vector<float> values(n);
    read_values(r, g, values.data(), n, value_mask);
    for (uint32_t i = 0; i < n; ++i) {
        if (bit(child_mask, i) || !bit(value_mask, i) || values[i] == 0.0f) continue;
        const auto o = offset(i, log2);
        Box b;
        for (int a = 0; a < 3; ++a) {
            b.lo[a] = origin[a] + o[a] * child_dim;
            b.hi[a] = b.lo[a] + child_dim;
        }
        b.value = values[i];
        t.tiles.push_back(b);
    }
    for (uint32_t i = 0; i < n; ++i) {
        if (!bit(child_mask, i)) continue;
        const auto o = offset(i, log2);
        std::array<int, 3> co{origin[0] + o[0] * child_dim, origin[1] + o[1] * child_dim, origin[2] + o[2] * child_dim};
        if (child_log2 == 7) {
            read_internal(r, g, 4, 3, co, t);
        } else {
            r.skip(64);   // leaf topology: its value mask (read again with the buffers)
            t.leaves.push_back(co);
        }
    }
}

struct Header {
    uint32_t version = 0;
    std::vector<VdbGridInfo> grids;
    std::vector<std::array<int64_t, 3>> ranges;   // grid, block, end positions
};

void skip_metadata(Reader& r) {
    const uint32_t count = r.get<uint32_t>();
    for (uint32_t i = 0; i < count; ++i) {
        r.str();
        r.str();
        r.skip(r.get<uint32_t>());
    }
}

std::vector<uint8_t> load_file(const std::string& path) {
    std::ifstream f(path, std::ios::binary);
    if (!f) fail("cannot open " + path);
    f.seekg(0, std::ios::end);
    const auto size = static_cast<size_t>(f.tellg());
    f.seekg(0);
    std::vector<uint8_t> data(size);
    if (size && !f.read(reinterpret_cast<char*>(data.data()), static_cast<std::streamsize>(size))) fail("cannot read " + path);
    return data;
}

Header read_header(const std::vector<uint8_t>& data) {
    Reader r{data.data(), data.data() + data.size()};
    if (r.get<int64_t>() != 0x56444220) fail("not an OpenVDB file");
    Header h;
    h.version = r.get<uint32_t>();
    if (h.version < MIN_VERSION) fail("file format " + std::to_string(h.version) + " is too old (needs 222+)");
    r.skip(8);   // library version
    const bool offsets = r.get<uint8_t>() != 0;
    r.skip(36);  // UUID
    skip_metadata(r);
    if (!offsets) fail("files without grid offsets are not supported");
    const int32_t count = r.get<int32_t>();
    for (int32_t i = 0; i < count; ++i) {
        VdbGridInfo info;
        info.name = r.str();
        const auto mark = info.name.find('\x1e');   // unique-name suffix of duplicate grid names
        if (mark != std::string::npos) info.name.resize(mark);
        info.type = r.str();
        r.str();   // instance parent
        info.readable = info.type.rfind("Tree_float_5_4_3", 0) == 0;
        std::array<int64_t, 3> range{r.get<int64_t>(), r.get<int64_t>(), r.get<int64_t>()};
        if (range[2] < range[0] || static_cast<size_t>(range[2]) > data.size()) fail("corrupt grid offsets");
        h.grids.push_back(info);
        h.ranges.push_back(range);
        r.p = data.data() + range[2];   // the next descriptor follows this grid
    }
    return h;
}

std::array<double, 16> read_transform(Reader& r) {
    const std::string type = r.str();
    std::array<double, 16> m{1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1};
    auto vec = [&] { return std::array<double, 3>{r.get<double>(), r.get<double>(), r.get<double>()}; };
    if (type == "UniformScaleMap" || type == "ScaleMap") {
        const auto s = vec();
        r.skip(4 * 24);   // voxel size, inverse scale, inverse scale squared, inverse twice scale
        m[0] = s[0];
        m[5] = s[1];
        m[10] = s[2];
    } else if (type == "UniformScaleTranslateMap" || type == "ScaleTranslateMap") {
        const auto t = vec();
        const auto s = vec();
        r.skip(4 * 24);
        m[0] = s[0];
        m[5] = s[1];
        m[10] = s[2];
        m[3] = t[0];
        m[7] = t[1];
        m[11] = t[2];
    } else if (type == "TranslationMap") {
        const auto t = vec();
        m[3] = t[0];
        m[7] = t[1];
        m[11] = t[2];
    } else if (type == "AffineMap") {
        double a[16];
        for (double& v : a) v = r.get<double>();
        for (int i = 0; i < 4; ++i)       // OpenVDB: row vectors (v * M); ours: column vectors
            for (int j = 0; j < 4; ++j) m[i * 4 + j] = a[j * 4 + i];
    } else {
        fail("transform " + type + " is not supported");
    }
    return m;
}

}  // namespace

size_t lz4_decompress_block(const uint8_t* src, size_t src_size, uint8_t* dst, size_t dst_size) {
    const uint8_t* ip = src;
    const uint8_t* const iend = src + src_size;
    uint8_t* op = dst;
    uint8_t* const oend = dst + dst_size;
    auto length = [&](size_t n) {
        if (n != 15) return n;
        uint8_t b;
        do {
            if (ip >= iend) fail("corrupt LZ4 data");
            b = *ip++;
            n += b;
        } while (b == 255);
        return n;
    };
    while (ip < iend) {
        const uint8_t token = *ip++;
        const size_t lit = length(token >> 4);
        if (lit > static_cast<size_t>(iend - ip) || lit > static_cast<size_t>(oend - op)) fail("corrupt LZ4 data");
        std::memcpy(op, ip, lit);
        op += lit;
        ip += lit;
        if (ip >= iend) break;   // the last sequence is literals only
        if (iend - ip < 2) fail("corrupt LZ4 data");
        const size_t off = static_cast<size_t>(ip[0]) | (static_cast<size_t>(ip[1]) << 8);
        ip += 2;
        if (off == 0 || off > static_cast<size_t>(op - dst)) fail("corrupt LZ4 data");
        const size_t len = length(token & 15u) + 4;
        if (len > static_cast<size_t>(oend - op)) fail("corrupt LZ4 data");
        const uint8_t* m = op - off;
        for (size_t i = 0; i < len; ++i) op[i] = m[i];   // may overlap: byte by byte
        op += len;
    }
    return static_cast<size_t>(op - dst);
}

namespace {

// Deflate decoder (RFC 1951): canonical Huffman tables decoded bit by bit through per-length
// counts, which is plenty for volume blocks of a few hundred kilobytes.
struct Huffman {
    uint16_t count[16] = {};
    uint16_t symbol[320] = {};
    void build(const uint8_t* lengths, int n) {
        std::fill(std::begin(count), std::end(count), uint16_t(0));
        for (int i = 0; i < n; ++i) ++count[lengths[i]];
        count[0] = 0;
        uint16_t offs[16] = {};
        for (int len = 1; len < 16; ++len) offs[len] = static_cast<uint16_t>(offs[len - 1] + count[len - 1]);
        for (int i = 0; i < n; ++i)
            if (lengths[i]) symbol[offs[lengths[i]]++] = static_cast<uint16_t>(i);
    }
};

struct BitReader {
    const uint8_t* p;
    const uint8_t* end;
    uint32_t bitbuf = 0;
    int bitcnt = 0;
    uint32_t bits(int need) {
        uint32_t v = bitbuf;
        while (bitcnt < need) {
            if (p >= end) throw std::runtime_error("VDB: ZIP block ends early");
            v |= static_cast<uint32_t>(*p++) << bitcnt;
            bitcnt += 8;
        }
        bitbuf = v >> need;
        bitcnt -= need;
        return v & ((need == 32) ? 0xFFFFFFFFu : ((1u << need) - 1u));
    }
    int decode(const Huffman& h) {
        int code = 0, first = 0, index = 0;
        for (int len = 1; len < 16; ++len) {
            code |= static_cast<int>(bits(1));
            const int c = h.count[len];
            if (code - c < first) return h.symbol[index + (code - first)];
            index += c;
            first = (first + c) << 1;
            code <<= 1;
        }
        throw std::runtime_error("VDB: bad Huffman code in a ZIP block");
    }
};

constexpr uint16_t LEN_BASE[29] = {3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
                                   35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258};
constexpr uint8_t LEN_EXTRA[29] = {0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0};
constexpr uint16_t DIST_BASE[30] = {1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193,
                                    257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577};
constexpr uint8_t DIST_EXTRA[30] = {0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13};

void inflate_block(BitReader& br, const Huffman& lit, const Huffman& dist, std::vector<uint8_t>& out, size_t limit) {
    for (;;) {
        int sym = br.decode(lit);
        if (sym < 256) {
            if (out.size() >= limit) fail("ZIP block is larger than its node");
            out.push_back(static_cast<uint8_t>(sym));
        } else if (sym == 256) {
            return;
        } else {
            sym -= 257;
            if (sym >= 29) fail("bad length code in a ZIP block");
            const size_t len = LEN_BASE[sym] + br.bits(LEN_EXTRA[sym]);
            const int ds = br.decode(dist);
            if (ds >= 30) fail("bad distance code in a ZIP block");
            const size_t d = DIST_BASE[ds] + br.bits(DIST_EXTRA[ds]);
            if (d > out.size()) fail("ZIP distance before the start");
            if (out.size() + len > limit) fail("ZIP block is larger than its node");
            const size_t from = out.size() - d;
            for (size_t k = 0; k < len; ++k) out.push_back(out[from + k]);   // overlapping copies repeat
        }
    }
}

}  // namespace

std::vector<uint8_t> zlib_decompress(const uint8_t* src, size_t size, size_t expected) {
    if (size < 6) fail("ZIP block too short");
    const uint8_t cmf = src[0], flg = src[1];
    if ((cmf & 0x0F) != 8 || ((cmf << 8) | flg) % 31 != 0) fail("not a zlib stream");
    if (flg & 0x20) fail("zlib preset dictionaries are not supported");
    const size_t limit = expected ? expected : size_t(1) << 31;
    std::vector<uint8_t> out;
    out.reserve(expected ? expected : size * 4);
    BitReader br{src + 2, src + size};
    bool last = false;
    while (!last) {
        last = br.bits(1) != 0;
        const uint32_t type = br.bits(2);
        if (type == 0) {   // stored
            br.bitbuf = 0;
            br.bitcnt = 0;   // to the byte boundary (whole bytes are never left in the buffer)
            if (br.end - br.p < 4) fail("ZIP block ends early");
            const uint16_t len = static_cast<uint16_t>(br.p[0] | (br.p[1] << 8));
            const uint16_t nlen = static_cast<uint16_t>(br.p[2] | (br.p[3] << 8));
            if (len != static_cast<uint16_t>(~nlen)) fail("bad stored block in a ZIP block");
            br.p += 4;
            if (static_cast<size_t>(br.end - br.p) < len) fail("ZIP block ends early");
            if (out.size() + len > limit) fail("ZIP block is larger than its node");
            out.insert(out.end(), br.p, br.p + len);
            br.p += len;
        } else if (type == 1) {   // fixed Huffman codes
            static const auto tables = [] {
                std::pair<Huffman, Huffman> t;
                uint8_t l[288];
                for (int i = 0; i < 288; ++i) l[i] = i < 144 ? 8 : i < 256 ? 9 : i < 280 ? 7 : 8;
                t.first.build(l, 288);
                uint8_t d[30];
                std::fill(d, d + 30, uint8_t(5));
                t.second.build(d, 30);
                return t;
            }();
            inflate_block(br, tables.first, tables.second, out, limit);
        } else if (type == 2) {   // dynamic Huffman codes
            const int hlit = static_cast<int>(br.bits(5)) + 257, hdist = static_cast<int>(br.bits(5)) + 1;
            const int hclen = static_cast<int>(br.bits(4)) + 4;
            static constexpr uint8_t order[19] = {16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15};
            uint8_t cl[19] = {};
            for (int i = 0; i < hclen; ++i) cl[order[i]] = static_cast<uint8_t>(br.bits(3));
            Huffman clh;
            clh.build(cl, 19);
            uint8_t lengths[320] = {};
            int n = 0;
            while (n < hlit + hdist) {
                const int sym = br.decode(clh);
                int rep = 0;
                uint8_t val = 0;
                if (sym < 16) {
                    lengths[n++] = static_cast<uint8_t>(sym);
                    continue;
                } else if (sym == 16) {
                    if (n == 0) fail("bad code lengths in a ZIP block");
                    val = lengths[n - 1];
                    rep = 3 + static_cast<int>(br.bits(2));
                } else if (sym == 17) {
                    rep = 3 + static_cast<int>(br.bits(3));
                } else {
                    rep = 11 + static_cast<int>(br.bits(7));
                }
                if (n + rep > hlit + hdist) fail("bad code lengths in a ZIP block");
                while (rep--) lengths[n++] = val;
            }
            Huffman lit, dist;
            lit.build(lengths, hlit);
            dist.build(lengths + hlit, hdist);
            inflate_block(br, lit, dist, out, limit);
        } else {
            fail("bad block type in a ZIP block");
        }
    }
    // Adler-32 trailer (big-endian), after the byte boundary
    br.bitbuf = 0;
    br.bitcnt = 0;
    if (br.end - br.p >= 4) {
        uint32_t a = 1, b = 0;
        for (uint8_t c : out) {
            a = (a + c) % 65521;
            b = (b + a) % 65521;
        }
        const uint32_t want = (uint32_t(br.p[0]) << 24) | (uint32_t(br.p[1]) << 16) | (uint32_t(br.p[2]) << 8) | br.p[3];
        if (((b << 16) | a) != want) fail("ZIP block checksum mismatch");
    }
    return out;
}

std::vector<uint8_t> blosc_decompress(const uint8_t* src, size_t size) {
    if (size < 16) fail("short Blosc header");
    const uint8_t flags = src[2];
    const size_t typesize = std::max<size_t>(1, src[3]);
    uint32_t nbytes, blocksize, ctbytes;
    std::memcpy(&nbytes, src + 4, 4);
    std::memcpy(&blocksize, src + 8, 4);
    std::memcpy(&ctbytes, src + 12, 4);
    if (ctbytes > size) fail("truncated Blosc block");
    std::vector<uint8_t> out(nbytes);
    if (nbytes == 0) return out;
    if (flags & 0x02) {   // stored
        if (16 + static_cast<size_t>(nbytes) > size) fail("truncated Blosc block");
        std::memcpy(out.data(), src + 16, nbytes);
        return out;
    }
    const int codec = (flags >> 5) & 7;
    if (codec != 1) fail("Blosc codec " + std::to_string(codec) + " is not supported (LZ4 only)");
    if (flags & 0x04) fail("Blosc bit-shuffle is not supported");
    if (blocksize == 0) fail("corrupt Blosc header");
    const bool shuffle = (flags & 0x01) && typesize > 1;
    const bool dont_split = (flags & 0x10) != 0;
    const size_t nblocks = (nbytes + blocksize - 1) / blocksize;
    if (16 + nblocks * 4 > size) fail("truncated Blosc block");
    std::vector<uint8_t> tmp(blocksize);
    for (size_t j = 0; j < nblocks; ++j) {
        const bool leftover = j == nblocks - 1 && nbytes % blocksize != 0;
        const size_t bsize = leftover ? nbytes % blocksize : blocksize;
        int32_t start;
        std::memcpy(&start, src + 16 + 4 * j, 4);
        if (start < 0 || static_cast<size_t>(start) >= size) fail("corrupt Blosc block offsets");
        const size_t streams = (!dont_split && typesize <= 16 && blocksize / typesize >= 128 && !leftover) ? typesize : 1;
        const size_t neblock = bsize / streams;
        uint8_t* dst = shuffle ? tmp.data() : out.data() + j * blocksize;
        const uint8_t* ip = src + start;
        for (size_t k = 0; k < streams; ++k) {
            if (ip + 4 > src + size) fail("truncated Blosc block");
            int32_t cbytes;
            std::memcpy(&cbytes, ip, 4);
            ip += 4;
            if (cbytes < 0 || ip + cbytes > src + size) fail("corrupt Blosc stream");
            if (static_cast<size_t>(cbytes) == neblock) {
                std::memcpy(dst + k * neblock, ip, neblock);
            } else if (lz4_decompress_block(ip, static_cast<size_t>(cbytes), dst + k * neblock, neblock) != neblock) {
                fail("corrupt Blosc stream");
            }
            ip += cbytes;
        }
        if (shuffle) {
            uint8_t* o = out.data() + j * blocksize;
            const size_t elems = bsize / typesize;
            for (size_t i = 0; i < elems; ++i)
                for (size_t b = 0; b < typesize; ++b) o[i * typesize + b] = tmp[b * elems + i];
            std::memcpy(o + elems * typesize, tmp.data() + elems * typesize, bsize - elems * typesize);
        }
    }
    return out;
}

std::vector<VdbGridInfo> vdb_grids(const std::string& path) { return read_header(load_file(path)).grids; }

namespace {
VdbVolume read_impl(const std::string& path, const std::string& grid, int max_resolution, const VdbVolume* like);
}

VdbVolume read_vdb(const std::string& path, const std::string& grid, int max_resolution) {
    return read_impl(path, grid, max_resolution, nullptr);
}

VdbVolume read_vdb_like(const std::string& path, const std::string& grid, const VdbVolume& like) {
    return read_impl(path, grid, 0, &like);
}

namespace {
VdbVolume read_impl(const std::string& path, const std::string& grid, int max_resolution, const VdbVolume* like) {
    const std::vector<uint8_t> data = load_file(path);
    const Header h = read_header(data);
    size_t which = h.grids.size();
    for (size_t i = 0; i < h.grids.size(); ++i) {
        if (!h.grids[i].readable) continue;
        if (grid.empty() ? which == h.grids.size() : h.grids[i].name == grid) which = i;
    }
    if (which == h.grids.size()) {
        std::string names;
        for (const auto& g : h.grids) names += (names.empty() ? "" : ", ") + g.name + " (" + g.type + ")";
        fail(grid.empty() ? "no float grid in " + path + ": " + names : "no float grid '" + grid + "'; grids: " + names);
    }
    const auto& range = h.ranges[which];
    Reader r{data.data() + range[0], data.data() + range[2]};
    GridContext g;
    g.compression = r.get<uint32_t>();
    g.half = h.grids[which].type.find("_HalfFloat") != std::string::npos;
    skip_metadata(r);
    VdbVolume vol;
    vol.name = h.grids[which].name;
    vol.index_to_world = read_transform(r);

    // topology
    if (r.get<int32_t>() != 1) fail("grids with several buffers are not supported");
    g.background = r.get<float>();
    vol.background = g.background;
    const uint32_t root_tiles = r.get<uint32_t>(), root_children = r.get<uint32_t>();
    Topology t;
    std::vector<Box> root_boxes;
    for (uint32_t i = 0; i < root_tiles; ++i) {
        Box b;
        for (int a = 0; a < 3; ++a) b.lo[a] = r.get<int32_t>();
        b.value = r.get<float>();
        const bool active = r.get<uint8_t>() != 0;
        for (int a = 0; a < 3; ++a) b.hi[a] = b.lo[a] + 4096;
        if (active && b.value != 0.0f) root_boxes.push_back(b);
    }
    for (uint32_t i = 0; i < root_children; ++i) {
        std::array<int, 3> o{r.get<int32_t>(), r.get<int32_t>(), r.get<int32_t>()};
        read_internal(r, g, 5, 7, o, t);
    }

    // bounds: leaves and internal tiles (root tiles are clipped to them)
    std::array<int, 3> lo{INT32_MAX, INT32_MAX, INT32_MAX}, hi{INT32_MIN, INT32_MIN, INT32_MIN};
    for (const auto& o : t.leaves)
        for (int a = 0; a < 3; ++a) {
            lo[a] = std::min(lo[a], o[a]);
            hi[a] = std::max(hi[a], o[a] + 8);
        }
    for (const Box& b : t.tiles)
        for (int a = 0; a < 3; ++a) {
            lo[a] = std::min(lo[a], b.lo[a]);
            hi[a] = std::max(hi[a], b.hi[a]);
        }
    if (like != nullptr) {
        lo = like->index_min;
        hi = like->index_max;
    } else if (lo[0] > hi[0]) {   // nothing but root tiles (or an empty grid)
        if (root_boxes.empty()) fail("grid '" + vol.name + "' is empty");
        lo = root_boxes[0].lo;
        hi = root_boxes[0].hi;
    }
    const int extent = std::max({hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]});
    const int step = like != nullptr ? std::max(1, like->step)
                                     : std::max(1, (extent + std::max(1, max_resolution) - 1) / std::max(1, max_resolution));
    vol.step = step;
    vol.index_min = lo;
    int dims[3];
    for (int a = 0; a < 3; ++a) {
        dims[a] = (hi[a] - lo[a] + step - 1) / step;
        vol.index_max[a] = lo[a] + dims[a] * step;
    }
    vol.nx = dims[0];
    vol.ny = dims[1];
    vol.nz = dims[2];
    vol.values.assign(static_cast<size_t>(dims[0]) * dims[1] * dims[2], 0.0f);
    const float cell_weight = 1.0f / static_cast<float>(step * step * step);
    auto cell = [&](int x, int y, int z) -> float& {
        return vol.values[(static_cast<size_t>((z - lo[2]) / step) * dims[1] + (y - lo[1]) / step) * dims[0] +
                          (x - lo[0]) / step];
    };
    auto add_box = [&](const Box& b) {
        int c0[3], c1[3];
        for (int a = 0; a < 3; ++a) {
            c0[a] = std::max(b.lo[a], lo[a]);
            c1[a] = std::min(b.hi[a], lo[a] + dims[a] * step);
            if (c1[a] <= c0[a]) return;
        }
        for (int z = c0[2]; z < c1[2]; z = (z - lo[2]) / step * step + lo[2] + step) {
            const int z1 = std::min(c1[2], (z - lo[2]) / step * step + lo[2] + step);
            for (int y = c0[1]; y < c1[1]; y = (y - lo[1]) / step * step + lo[1] + step) {
                const int y1 = std::min(c1[1], (y - lo[1]) / step * step + lo[1] + step);
                for (int x = c0[0]; x < c1[0]; x = (x - lo[0]) / step * step + lo[0] + step) {
                    const int x1 = std::min(c1[0], (x - lo[0]) / step * step + lo[0] + step);
                    cell(x, y, z) += b.value * static_cast<float>((x1 - x) * (y1 - y) * (z1 - z)) * cell_weight;
                }
            }
        }
    };
    for (const Box& b : root_boxes) add_box(b);
    for (const Box& b : t.tiles) add_box(b);
    vol.tile_count = t.tiles.size() + root_boxes.size();

    // leaf buffers
    float leaf[512];
    const int lim[3] = {lo[0] + dims[0] * step, lo[1] + dims[1] * step, lo[2] + dims[2] * step};
    for (const auto& o : t.leaves) {
        const auto mask = load_mask(r, 512);
        read_values(r, g, leaf, 512, mask);
        const bool inside = o[0] >= lo[0] && o[1] >= lo[1] && o[2] >= lo[2] && o[0] + 8 <= lim[0] &&
                            o[1] + 8 <= lim[1] && o[2] + 8 <= lim[2];
        for (int i = 0; i < 512; ++i) {
            if (leaf[i] == 0.0f) continue;
            const int x = o[0] + (i >> 6), y = o[1] + ((i >> 3) & 7), z = o[2] + (i & 7);
            if (!inside && (x < lo[0] || y < lo[1] || z < lo[2] || x >= lim[0] || y >= lim[1] || z >= lim[2]))
                continue;   // outside a forced box
            cell(x, y, z) += leaf[i] * cell_weight;
        }
    }
    vol.leaf_count = t.leaves.size();
    vol.max_value = 0.0f;
    for (float v : vol.values) vol.max_value = std::max(vol.max_value, v);
    return vol;
}
}  // namespace

}  // namespace easy3d
