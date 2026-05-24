import math


def mse_u8(a: bytes, b: bytes) -> float:
    if len(a) != len(b):
        raise ValueError("mse_u8: size mismatch")
    s = 0
    for x, y in zip(a, b):
        d = x - y
        s += d * d
    return s / len(a)


def psnr_u8(a: bytes, b: bytes, peak: float = 255.0) -> float:
    m = mse_u8(a, b)
    if m == 0:
        return float("inf")
    return 10.0 * math.log10((peak * peak) / m)