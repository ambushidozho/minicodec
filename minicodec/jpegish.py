from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import List, Tuple

import minicodec_native as nat

from .huffman import (
    BitWriter,
    BitReader,
    build_huffman_lengths,
    canonical_codes,
    build_decode_table,
)

# Базовая JPEG-таблица квантования для яркости (Luma) — оставляем для совместимости/документации
Q_LUMA_50 = [
    [16, 11, 10, 16, 24, 40, 51, 61],
    [12, 12, 14, 19, 26, 58, 60, 55],
    [14, 13, 16, 24, 40, 57, 69, 56],
    [14, 17, 22, 29, 51, 87, 80, 62],
    [18, 22, 37, 56, 68, 109, 103, 77],
    [24, 35, 55, 64, 81, 104, 113, 92],
    [49, 64, 78, 87, 103, 121, 120, 101],
    [72, 92, 95, 98, 112, 100, 103, 99],
]


@dataclass(frozen=True)
class IJpegishConfig:
    width: int = 640
    height: int = 480
    quality: int = 40


def encode_iframe(gray: bytes, cfg: IJpegishConfig) -> bytes:
    """
    I-frame v3 (IFR3):
      - DCT/quant/zigzag/RLE делаем в native: получаем (dc_bytes, runs_bytes, vals_bytes)
      - runs_bytes (u8) кодируем Хаффманом (каноническим)
      - vals: DC bytes + AC vals bytes (int16 для каждого run!=255)

    Payload:
      'IFR3'
      w u16, h u16, quality u8, reserved u8
      huff_lengths[256] bytes
      bitstream_len u32
      bitstream bytes
      vals bytes:
         dc_bytes (int16 * blocks)
         ac_vals (int16 * count(run!=255))
    """
    w, h = cfg.width, cfg.height
    if len(gray) != w * h:
        raise ValueError(f"Bad frame size: got {len(gray)} expected {w*h}")
    if (w % 8) != 0 or (h % 8) != 0:
        raise ValueError("Width/height must be multiple of 8")

    # Native: DCT+quant+zigzag+RLE
    dc_bytes, runs_bytes, vals_bytes = nat.dct_rle_tokens(gray, w, h, cfg.quality)

    # Частоты символов run/EOB
    freq = [0] * 256
    # runs_bytes is bytes => iter gives ints 0..255
    for r in runs_bytes:
        freq[r] += 1

    lengths = build_huffman_lengths(freq)
    enc = canonical_codes(lengths)

    bw = BitWriter()
    vals_out = bytearray()
    vals_out += dc_bytes  # DC как есть

    # AC vals идут в vals_bytes в том же порядке, что и runs!=255
    val_off = 0
    for r in runs_bytes:
        c = enc[r]
        bw.write(c.bits, c.nbits)
        if r != 255:
            vals_out += vals_bytes[val_off:val_off + 2]
            val_off += 2

    bitstream = bw.finish()

    out = bytearray()
    out += b"IFR3"
    out += struct.pack("<HHBB", w, h, cfg.quality, 0)
    out += bytes((min(255, L) for L in lengths))  # 256 bytes
    out += struct.pack("<I", len(bitstream))
    out += bitstream
    out += vals_out
    return bytes(out)


def decode_iframe(payload: bytes) -> bytes:
    """
    Decode IFR3:
      - читаем lengths, bitstream, vals
      - Huffman decode -> получаем runs_bytes
      - из vals берём dc_bytes и ac_vals_bytes
      - native idct_from_tokens(dc_bytes, runs_bytes, ac_vals_bytes, w,h,quality) -> gray
    """
    if len(payload) < (4 + 2 + 2 + 1 + 1 + 256 + 4):
        raise ValueError("Payload too small")
    if payload[:4] != b"IFR3":
        raise ValueError("Bad magic (expected IFR3)")

    w, h, quality, _ = struct.unpack("<HHBB", payload[4:10])
    lengths = list(payload[10:266])  # 256 bytes
    (bit_len,) = struct.unpack("<I", payload[266:270])

    bitstream_start = 270
    bitstream_end = bitstream_start + bit_len
    if bitstream_end > len(payload):
        raise ValueError("Truncated bitstream")

    bitstream = payload[bitstream_start:bitstream_end]
    vals = payload[bitstream_end:]

    if (w % 8) != 0 or (h % 8) != 0:
        raise ValueError("Bad dimensions in payload")

    blocks = (w // 8) * (h // 8)
    need_dc = blocks * 2
    if len(vals) < need_dc:
        raise ValueError("Truncated DC bytes")

    dc_bytes = vals[:need_dc]
    ac_vals_all = vals[need_dc:]  # int16 stream for each run!=255

    # Huffman decode runs
    dec_table = build_decode_table(lengths)
    br = BitReader(bitstream)

    def read_sym() -> int:
        bits = 0
        n = 0
        while True:
            b = br.read1()
            bits = (bits << 1) | b
            n += 1
            sym = dec_table.get((bits, n))
            if sym is not None:
                return sym
            if n > 32:
                raise ValueError("Bad huffman stream")

    # Сколько run-символов нужно? Мы не храним явно.
    # Декодируем блок за блоком: пока не встретим EOB (255) в каждом блоке.
    runs_out = bytearray()
    ac_vals_out = bytearray()

    val_off = 0

    for _ in range(blocks):
        # для каждого блока читаем runs до EOB
        while True:
            r = read_sym()
            runs_out.append(r)
            if r == 255:
                break
            # для каждого r!=255 должен быть int16 в ac_vals_all
            if val_off + 2 > len(ac_vals_all):
                raise ValueError("Truncated AC vals")
            ac_vals_out += ac_vals_all[val_off:val_off + 2]
            val_off += 2

    # Native IDCT reconstruction
    gray = nat.idct_from_tokens(dc_bytes, bytes(runs_out), bytes(ac_vals_out), w, h, quality)
    return gray