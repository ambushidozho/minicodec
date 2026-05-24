#include <pybind11/pybind11.h>
#include <pybind11/pytypes.h>
#include <cstdint>
#include <cstring>
#include <limits>

namespace py = pybind11;

static inline int iabs(int v) { return v < 0 ? -v : v; }

static inline int sad_block(
    const uint8_t* cur, const uint8_t* ref,
    int w,
    int cx, int cy,
    int rx, int ry,
    int bs
) {
    int s = 0;
    for (int y = 0; y < bs; y++) {
        const uint8_t* pc = cur + (cy + y) * w + cx;
        const uint8_t* pr = ref + (ry + y) * w + rx;
        for (int x = 0; x < bs; x++) {
            s += iabs(int(pc[x]) - int(pr[x]));
        }
    }
    return s;
}

py::bytes estimate_motion(py::bytes cur_b, py::bytes ref_b, int w, int h, int bs, int search) {
    py::buffer_info cur_info(py::buffer(cur_b).request());
    py::buffer_info ref_info(py::buffer(ref_b).request());

    if (cur_info.size != (size_t)(w * h) || ref_info.size != (size_t)(w * h)) {
        throw std::runtime_error("estimate_motion: bad input size");
    }
    const uint8_t* cur = static_cast<const uint8_t*>(cur_info.ptr);
    const uint8_t* ref = static_cast<const uint8_t*>(ref_info.ptr);

    int blocks_x = w / bs;
    int blocks_y = h / bs;
    int nvec = blocks_x * blocks_y;

    std::string out;
    out.resize(nvec * 2); // dx,dy int8
    int out_i = 0;

    for (int by = 0; by < h; by += bs) {
        for (int bx = 0; bx < w; bx += bs) {
            int best = std::numeric_limits<int>::max();
            int best_dx = 0;
            int best_dy = 0;

            for (int dy = -search; dy <= search; dy++) {
                int ry = by + dy;
                if (ry < 0 || ry + bs > h) continue;

                for (int dx = -search; dx <= search; dx++) {
                    int rx = bx + dx;
                    if (rx < 0 || rx + bs > w) continue;

                    int s = sad_block(cur, ref, w, bx, by, rx, ry, bs);
                    if (s < best) {
                        best = s;
                        best_dx = dx;
                        best_dy = dy;
                    }
                }
            }

            out[out_i++] = (char)(int8_t)best_dx;
            out[out_i++] = (char)(int8_t)best_dy;
        }
    }

    return py::bytes(out);
}

py::bytes compensate(py::bytes ref_b, int w, int h, py::bytes vectors_b, int bs) {
    py::buffer_info ref_info(py::buffer(ref_b).request());
    py::buffer_info vec_info(py::buffer(vectors_b).request());

    if (ref_info.size != (size_t)(w * h)) {
        throw std::runtime_error("compensate: bad ref size");
    }

    int blocks_x = w / bs;
    int blocks_y = h / bs;
    int nvec = blocks_x * blocks_y;

    if (vec_info.size != (size_t)(nvec * 2)) {
        throw std::runtime_error("compensate: bad vectors size");
    }

    const uint8_t* ref = static_cast<const uint8_t*>(ref_info.ptr);
    const int8_t* vec = static_cast<const int8_t*>(vec_info.ptr);

    std::string out;
    out.resize(w * h);
    uint8_t* dst = reinterpret_cast<uint8_t*>(&out[0]);

    int idx = 0;
    for (int by = 0; by < h; by += bs) {
        for (int bx = 0; bx < w; bx += bs) {
            int dx = vec[idx++];
            int dy = vec[idx++];
            int rx = bx + dx;
            int ry = by + dy;

            // предполагаем, что векторы валидны (estimate_motion их такими делает)
            for (int y = 0; y < bs; y++) {
                const uint8_t* src_row = ref + (ry + y) * w + rx;
                uint8_t* dst_row = dst + (by + y) * w + bx;
                std::memcpy(dst_row, src_row, (size_t)bs);
            }
        }
    }

    return py::bytes(out);
}

py::bytes residual_u8(py::bytes cur_b, py::bytes pred_b) {
    py::buffer_info cur_info(py::buffer(cur_b).request());
    py::buffer_info pred_info(py::buffer(pred_b).request());

    if (cur_info.size != pred_info.size) {
        throw std::runtime_error("residual_u8: size mismatch");
    }

    const uint8_t* cur = static_cast<const uint8_t*>(cur_info.ptr);
    const uint8_t* pred = static_cast<const uint8_t*>(pred_info.ptr);

    std::string out;
    out.resize(cur_info.size);
    uint8_t* dst = reinterpret_cast<uint8_t*>(&out[0]);

    for (ssize_t i = 0; i < cur_info.size; i++) {
        int v = int(cur[i]) - int(pred[i]) + 128;
        if (v < 0) v = 0;
        else if (v > 255) v = 255;
        dst[i] = (uint8_t)v;
    }

    return py::bytes(out);
}

py::bytes add_residual(py::bytes pred_b, py::bytes res_b) {
    py::buffer_info pred_info(py::buffer(pred_b).request());
    py::buffer_info res_info(py::buffer(res_b).request());

    if (pred_info.size != res_info.size) {
        throw std::runtime_error("add_residual: size mismatch");
    }

    const uint8_t* pred = static_cast<const uint8_t*>(pred_info.ptr);
    const uint8_t* res = static_cast<const uint8_t*>(res_info.ptr);

    std::string out;
    out.resize(pred_info.size);
    uint8_t* dst = reinterpret_cast<uint8_t*>(&out[0]);

    for (ssize_t i = 0; i < pred_info.size; i++) {
        int v = int(pred[i]) + (int(res[i]) - 128);
        if (v < 0) v = 0;
        else if (v > 255) v = 255;
        dst[i] = (uint8_t)v;
    }

    return py::bytes(out);
}