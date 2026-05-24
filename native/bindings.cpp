#include <pybind11/pybind11.h>
#include <pybind11/pytypes.h>

namespace py = pybind11;

// motion
py::bytes estimate_motion(py::bytes cur, py::bytes ref, int w, int h, int bs, int search);
py::bytes compensate(py::bytes ref, int w, int h, py::bytes vectors, int bs);

// u8 jpeg tokens
py::tuple dct_rle_tokens(py::bytes gray, int w, int h, int quality);
py::bytes idct_from_tokens(py::bytes dc_bytes, py::bytes runs_bytes, py::bytes vals_bytes,
                           int w, int h, int quality);

// s16 residual tokens
py::tuple dct_rle_tokens_s16(py::bytes img_s16_le, int w, int h, int quality);
py::bytes idct_from_tokens_s16(py::bytes dc_bytes, py::bytes runs_bytes, py::bytes vals_bytes,
                               int w, int h, int quality);

// residual add in native
py::bytes residual_s16(py::bytes cur_u8, py::bytes pred_u8);
py::bytes add_residual_s16(py::bytes pred_u8, py::bytes res_s16_le);

PYBIND11_MODULE(minicodec_native, m) {
    m.doc() = "Native acceleration for minicodec (motion + dct/rle + residual s16)";

    m.def("estimate_motion", &estimate_motion);
    m.def("compensate", &compensate);

    m.def("dct_rle_tokens", &dct_rle_tokens);
    m.def("idct_from_tokens", &idct_from_tokens);

    m.def("dct_rle_tokens_s16", &dct_rle_tokens_s16);
    m.def("idct_from_tokens_s16", &idct_from_tokens_s16);

    m.def("residual_s16", &residual_s16);
    m.def("add_residual_s16", &add_residual_s16);
}