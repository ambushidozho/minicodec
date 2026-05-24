#include <pybind11/pybind11.h>
#include <pybind11/pytypes.h>
#include <cstdint>
#include <cmath>
#include <vector>
#include <string>
#include <stdexcept>

namespace py = pybind11;

// zigzag order indices (k -> (y,x) flattened y*8+x)
static const int ZZ[64] = {
     0,
     1,  8,
    16,  9,  2,
     3, 10, 17, 24,
    32, 25, 18, 11,  4,
     5, 12, 19, 26, 33, 40,
    48, 41, 34, 27, 20, 13,  6,
     7, 14, 21, 28, 35, 42, 49, 56,
    57, 50, 43, 36, 29, 22, 15,
    23, 30, 37, 44, 51, 58,
    59, 52, 45, 38, 31,
    39, 46, 53, 60,
    61, 54, 47,
    55, 62,
    63
};

// base Q50 luma
static const int Q50[8][8] = {
    {16,11,10,16,24,40,51,61},
    {12,12,14,19,26,58,60,55},
    {14,13,16,24,40,57,69,56},
    {14,17,22,29,51,87,80,62},
    {18,22,37,56,68,109,103,77},
    {24,35,55,64,81,104,113,92},
    {49,64,78,87,103,121,120,101},
    {72,92,95,98,112,100,103,99}
};

static inline int clampi(int v, int lo, int hi) {
    return v < lo ? lo : (v > hi ? hi : v);
}

static void make_qtable(int quality, int Q[8][8]) {
    int q = clampi(quality, 1, 100);
    double scale = (q < 50) ? (5000.0 / q) : (200.0 - 2.0 * q);
    for (int y = 0; y < 8; y++) {
        for (int x = 0; x < 8; x++) {
            int v = int((Q50[y][x] * scale + 50.0) / 100.0);
            v = clampi(v, 1, 255);
            Q[y][x] = v;
        }
    }
}

static void build_C(double C[8][8]) {
    for (int u = 0; u < 8; u++) {
        for (int x = 0; x < 8; x++) {
            double alpha = (u == 0) ? std::sqrt(1.0/8.0) : std::sqrt(2.0/8.0);
            C[u][x] = alpha * std::cos(((2*x + 1) * u * M_PI) / 16.0);
        }
    }
}

static void dct8x8(const double C[8][8], const double in[8][8], double out[8][8]) {
    // out = C * in * C^T
    double tmp[8][8] = {0};
    for (int i=0;i<8;i++)
        for (int j=0;j<8;j++)
            for (int k=0;k<8;k++)
                tmp[i][j] += C[i][k] * in[k][j];

    for (int i=0;i<8;i++)
        for (int j=0;j<8;j++) {
            double s = 0;
            for (int k=0;k<8;k++)
                s += tmp[i][k] * C[j][k]; // C^T[k][j] = C[j][k]
            out[i][j] = s;
        }
}

static void idct8x8(const double C[8][8], const double in[8][8], double out[8][8]) {
    // out = C^T * in * C
    double tmp[8][8] = {0};
    for (int i=0;i<8;i++)
        for (int j=0;j<8;j++)
            for (int k=0;k<8;k++)
                tmp[i][j] += C[k][i] * in[k][j]; // C^T[i][k] = C[k][i]

    for (int i=0;i<8;i++)
        for (int j=0;j<8;j++) {
            double s = 0;
            for (int k=0;k<8;k++)
                s += tmp[i][k] * C[k][j];
            out[i][j] = s;
        }
}

py::tuple dct_rle_tokens(py::bytes gray_b, int w, int h, int quality) {
    py::buffer_info info(py::buffer(gray_b).request());
    if (info.size != (size_t)(w*h)) throw std::runtime_error("dct_rle_tokens: bad input size");
    if ((w % 8) || (h % 8)) throw std::runtime_error("dct_rle_tokens: w/h must be multiple of 8");

    const uint8_t* gray = static_cast<const uint8_t*>(info.ptr);

    int Q[8][8];
    make_qtable(quality, Q);

    double C[8][8];
    build_C(C);

    int blocks = (w/8) * (h/8);

    std::string dc_bytes;
    dc_bytes.resize(blocks * 2);

    std::string runs_bytes;
    runs_bytes.reserve(blocks * 10); // грубо

    std::string vals_bytes;
    vals_bytes.reserve(blocks * 20);

    int bidx = 0;

    for (int by = 0; by < h; by += 8) {
        for (int bx = 0; bx < w; bx += 8) {
            double block[8][8];
            for (int y=0;y<8;y++) {
                const uint8_t* row = gray + (by+y)*w + bx;
                for (int x=0;x<8;x++) block[y][x] = double(row[x]) - 128.0;
            }

            double coeff[8][8];
            dct8x8(C, block, coeff);

            int16_t qcoeff[64];
            for (int y=0;y<8;y++) {
                for (int x=0;x<8;x++) {
                    int v = (int)std::llround(coeff[y][x] / double(Q[y][x]));
                    v = clampi(v, -32768, 32767);
                    qcoeff[y*8+x] = (int16_t)v;
                }
            }

            // DC
            int16_t dc = qcoeff[0];
            dc_bytes[bidx*2 + 0] = (char)(dc & 0xFF);
            dc_bytes[bidx*2 + 1] = (char)((dc >> 8) & 0xFF);
            bidx++;

            // AC RLE in zigzag
            int run = 0;
            for (int k=1;k<64;k++) {
                int idx = ZZ[k];
                int16_t v = qcoeff[idx];
                if (v == 0) {
                    run++;
                    if (run == 255) {
                        // emit (254,0)
                        runs_bytes.push_back((char)254);
                        vals_bytes.push_back((char)0);
                        vals_bytes.push_back((char)0);
                        run = 0;
                    }
                } else {
                    runs_bytes.push_back((char)run);
                    vals_bytes.push_back((char)(v & 0xFF));
                    vals_bytes.push_back((char)((v >> 8) & 0xFF));
                    run = 0;
                }
            }
            // EOB
            runs_bytes.push_back((char)255);
        }
    }

    return py::make_tuple(py::bytes(dc_bytes), py::bytes(runs_bytes), py::bytes(vals_bytes));
}

static inline uint8_t clamp_u8(int v) {
    return (uint8_t)(v < 0 ? 0 : (v > 255 ? 255 : v));
}

py::bytes idct_from_tokens(py::bytes dc_b, py::bytes runs_b, py::bytes vals_b, int w, int h, int quality) {
    if ((w % 8) || (h % 8)) throw std::runtime_error("idct_from_tokens: w/h must be multiple of 8");

    py::buffer_info dc_info(py::buffer(dc_b).request());
    py::buffer_info runs_info(py::buffer(runs_b).request());
    py::buffer_info vals_info(py::buffer(vals_b).request());

    int blocks = (w/8) * (h/8);
    if (dc_info.size != (size_t)(blocks * 2)) throw std::runtime_error("idct_from_tokens: bad dc size");

    const uint8_t* dc_bytes = static_cast<const uint8_t*>(dc_info.ptr);
    const uint8_t* runs = static_cast<const uint8_t*>(runs_info.ptr);
    const uint8_t* vals = static_cast<const uint8_t*>(vals_info.ptr);

    int Q[8][8];
    make_qtable(quality, Q);

    double C[8][8];
    build_C(C);

    std::string out;
    out.resize(w*h);
    uint8_t* dst = reinterpret_cast<uint8_t*>(&out[0]);

    size_t run_off = 0;
    size_t val_off = 0;

    int bidx = 0;
    for (int by = 0; by < h; by += 8) {
        for (int bx = 0; bx < w; bx += 8) {
            int16_t qcoeff[64] = {0};

            int16_t dc = (int16_t)(dc_bytes[bidx*2 + 0] | (dc_bytes[bidx*2 + 1] << 8));
            qcoeff[0] = dc;
            bidx++;

            int k = 1;
            while (k < 64) {
                if (run_off >= runs_info.size) throw std::runtime_error("idct_from_tokens: runs truncated");
                uint8_t r = runs[run_off++];

                if (r == 255) break; // EOB

                k += (int)r;
                if (k >= 64) break;

                if (val_off + 1 >= vals_info.size) throw std::runtime_error("idct_from_tokens: vals truncated");
                int16_t v = (int16_t)(vals[val_off] | (vals[val_off+1] << 8));
                val_off += 2;

                int idx = ZZ[k];
                qcoeff[idx] = v;
                k++;
            }

            double coeff[8][8];
            for (int y=0;y<8;y++)
                for (int x=0;x<8;x++)
                    coeff[y][x] = double(qcoeff[y*8+x]) * double(Q[y][x]);

            double block[8][8];
            idct8x8(C, coeff, block);

            for (int y=0;y<8;y++) {
                uint8_t* row = dst + (by+y)*w + bx;
                for (int x=0;x<8;x++) {
                    int v = (int)std::llround(block[y][x] + 128.0);
                    row[x] = clamp_u8(v);
                }
            }
        }
    }

    return py::bytes(out);
}