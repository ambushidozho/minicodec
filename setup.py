from setuptools import setup, Extension
import pybind11

ext_modules = [
    Extension(
        "minicodec_native",
        ["native/bindings.cpp", "native/motion.cpp", "native/jpeg_tokens.cpp","native/jpeg_tokens_s16.cpp", "native/residual_s16.cpp"],
        include_dirs=[pybind11.get_include()],
        language="c++",
        extra_compile_args=["-O3", "-std=c++17"],
    )
]

setup(
    name="minicodec",
    version="0.0.1",
    packages=["minicodec"],
    ext_modules=ext_modules,
)