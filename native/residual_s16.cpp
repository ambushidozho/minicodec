#include <pybind11/pybind11.h>
#include <pybind11/pytypes.h>
#include <cstdint>
#include <string>
#include <stdexcept>

namespace py = pybind11;

static inline uint8_t clamp_u8(int v) {
    return (uint8_t)(v < 0 ? 0 : (v > 255 ? 255 : v));
}

py::bytes residual_s16(py::bytes cur_b, py::bytes pred_b) {
    py::buffer_info cur_info(py::buffer(cur_b).request());
    py::buffer_info pred_info(py::buffer(pred_b).request());
    if (cur_info.size != pred_info.size) throw std::runtime_error("residual_s16: size mismatch");

    const uint8_t* cur = static_cast<const uint8_t*>(cur_info.ptr);
    const uint8_t* pred = static_cast<const uint8_t*>(pred_info.ptr);

    std::string out;
    out.resize(cur_info.size * 2); // int16 LE per pixel
    uint8_t* dst = reinterpret_cast<uint8_t*>(&out[0]);

    for (ssize_t i = 0; i < cur_info.size; i++) {
        int16_t r = (int16_t)((int)cur[i] - (int)pred[i]); // [-255..255]
        dst[2*i + 0] = (uint8_t)(r & 0xFF);
        dst[2*i + 1] = (uint8_t)((r >> 8) & 0xFF);
    }
    return py::bytes(out);
}

py::bytes add_residual_s16(py::bytes pred_b, py::bytes res_s16_le_b) {
    py::buffer_info pred_info(py::buffer(pred_b).request());
    py::buffer_info res_info(py::buffer(res_s16_le_b).request());

    if (res_info.size != pred_info.size * 2) throw std::runtime_error("add_residual_s16: bad residual size");

    const uint8_t* pred = static_cast<const uint8_t*>(pred_info.ptr);
    const uint8_t* res = static_cast<const uint8_t*>(res_info.ptr);

    std::string out;
    out.resize(pred_info.size);
    uint8_t* dst = reinterpret_cast<uint8_t*>(&out[0]);

    for (ssize_t i = 0; i < pred_info.size; i++) {
        int16_t r = (int16_t)(res[2*i + 0] | (res[2*i + 1] << 8));
        int v = (int)pred[i] + (int)r;
        dst[i] = clamp_u8(v);
    }
    return py::bytes(out);
}