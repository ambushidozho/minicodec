from __future__ import annotations
import struct
from dataclasses import dataclass

import minicodec_native as nat

from .huffman import BitWriter, BitReader, build_huffman_lengths, canonical_codes, build_decode_table


@dataclass(frozen=True)
class PFrameConfig:
    width: int = 640
    height: int = 480
    bs: int = 16
    search: int = 6
    quality: int = 35


def _huff_encode_runs(runs_bytes: bytes, vals_bytes: bytes, dc_bytes: bytes, w: int, h: int, quality: int) -> bytes:
    freq = [0] * 256
    for r in runs_bytes:
        freq[r] += 1
    lengths = build_huffman_lengths(freq)
    enc = canonical_codes(lengths)

    bw = BitWriter()
    vals_out = bytearray()
    vals_out += dc_bytes

    val_off = 0
    for r in runs_bytes:
        c = enc[r]
        bw.write(c.bits, c.nbits)
        if r != 255:
            vals_out += vals_bytes[val_off:val_off + 2]
            val_off += 2

    bitstream = bw.finish()

    out = bytearray()
    out += bytes((min(255, L) for L in lengths))  # 256
    out += struct.pack("<I", len(bitstream))
    out += bitstream
    out += vals_out
    return bytes(out)


def _huff_decode_runs(blob: bytes, blocks: int) -> tuple[bytes, bytes, int]:
    if len(blob) < 256 + 4:
        raise ValueError("PFR2 residual blob too small")

    lengths = list(blob[:256])
    (bit_len,) = struct.unpack("<I", blob[256:260])
    bitstream = blob[260:260 + bit_len]
    vals = blob[260 + bit_len:]

    need_dc = blocks * 2
    if len(vals) < need_dc:
        raise ValueError("PFR2 residual truncated DC")

    dc_bytes = vals[:need_dc]
    ac_vals_all = vals[need_dc:]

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

    runs_out = bytearray()
    ac_vals_out = bytearray()
    val_off = 0

    for _ in range(blocks):
        while True:
            r = read_sym()
            runs_out.append(r)
            if r == 255:
                break
            if val_off + 2 > len(ac_vals_all):
                raise ValueError("Truncated AC vals")
            ac_vals_out += ac_vals_all[val_off:val_off + 2]
            val_off += 2

    return bytes(runs_out), (dc_bytes + bytes(ac_vals_out)), 0


def encode_pframe(cur: bytes, ref_decoded: bytes, cfg: PFrameConfig) -> bytes:
    w, h = cfg.width, cfg.height
    blocks = (w // 8) * (h // 8)
    vectors = nat.estimate_motion(cur, ref_decoded, w, h, cfg.bs, cfg.search)
    pred = nat.compensate(ref_decoded, w, h, vectors, cfg.bs)
    res_s16 = nat.residual_s16(cur, pred)
    dc_bytes, runs_bytes, vals_bytes = nat.dct_rle_tokens_s16(res_s16, w, h, cfg.quality)
    residual_blob = _huff_encode_runs(runs_bytes, vals_bytes, dc_bytes, w, h, cfg.quality)

    out = bytearray()
    out += b"PFR2"
    out += struct.pack("<HHBBBB", w, h, cfg.bs, cfg.search, cfg.quality, 0)
    out += vectors
    out += struct.pack("<I", len(residual_blob))
    out += residual_blob
    return bytes(out)


def decode_pframe(payload: bytes, ref_decoded: bytes) -> bytes:
    if payload[:4] != b"PFR2":
        raise ValueError("Bad magic PFR2")

    w, h, bs, search, quality, _ = struct.unpack("<HHBBBB", payload[4:12])
    blocks = (w // 8) * (h // 8)

    blocks_x = w // bs
    blocks_y = h // bs
    nvec_bytes = blocks_x * blocks_y * 2

    off = 12
    vectors = payload[off:off + nvec_bytes]
    off += nvec_bytes

    (blob_len,) = struct.unpack("<I", payload[off:off + 4])
    off += 4
    blob = payload[off:off + blob_len]

    pred = nat.compensate(ref_decoded, w, h, vectors, bs)

    runs_bytes, vals_all, _ = _huff_decode_runs(blob, blocks)

    dc_bytes = vals_all[:blocks * 2]
    ac_vals_bytes = vals_all[blocks * 2:]

    res_s16 = nat.idct_from_tokens_s16(dc_bytes, runs_bytes, ac_vals_bytes, w, h, quality)

    cur = nat.add_residual_s16(pred, res_s16)
    return cur


def encode_bframe(cur: bytes, ref_prev: bytes, ref_next: bytes, cfg: PFrameConfig) -> bytes:
    """B-frame с двумя референсами (past и future)"""
    w, h = cfg.width, cfg.height
    blocks = (w // 8) * (h // 8)

    vectors_forward = nat.estimate_motion(cur, ref_prev, w, h, cfg.bs, cfg.search)
    pred_forward = nat.compensate(ref_prev, w, h, vectors_forward, cfg.bs)

    vectors_backward = nat.estimate_motion(cur, ref_next, w, h, cfg.bs, cfg.search)
    pred_backward = nat.compensate(ref_next, w, h, vectors_backward, cfg.bs)

    pred = bytes((a + b) // 2 for a, b in zip(pred_forward, pred_backward))
    res_s16 = nat.residual_s16(cur, pred)

    dc_bytes, runs_bytes, vals_bytes = nat.dct_rle_tokens_s16(res_s16, w, h, cfg.quality)
    residual_blob = _huff_encode_runs(runs_bytes, vals_bytes, dc_bytes, w, h, cfg.quality)

    out = bytearray()
    out += b"BFR2"
    out += struct.pack("<HHBBBB", w, h, cfg.bs, cfg.search, cfg.quality, 0)
    out += vectors_forward
    out += vectors_backward
    out += struct.pack("<I", len(residual_blob))
    out += residual_blob
    return bytes(out)


def decode_bframe(payload: bytes, ref_prev: bytes, ref_next: bytes) -> bytes:
    """Декодирование B-frame с двумя референсами"""
    if payload[:4] != b"BFR2":
        raise ValueError(f"Bad magic BFR2, got {payload[:4]}")

    w, h, bs, search, quality, _ = struct.unpack("<HHBBBB", payload[4:12])
    offset = 12

    nvec_bytes = (w // bs) * (h // bs) * 2
    vectors_forward = payload[offset:offset + nvec_bytes]
    offset += nvec_bytes
    vectors_backward = payload[offset:offset + nvec_bytes]
    offset += nvec_bytes

    (blob_len,) = struct.unpack("<I", payload[offset:offset + 4])
    offset += 4
    blob = payload[offset:offset + blob_len]

    runs_bytes, vals_all, _ = _huff_decode_runs(blob, (w // 8) * (h // 8))
    dc_bytes = vals_all[: (w // 8) * (h // 8) * 2]
    ac_vals_bytes = vals_all[(w // 8) * (h // 8) * 2:]

    res_s16 = nat.idct_from_tokens_s16(dc_bytes, runs_bytes, ac_vals_bytes, w, h, quality)

    pred_forward = nat.compensate(ref_prev, w, h, vectors_forward, bs)
    pred_backward = nat.compensate(ref_next, w, h, vectors_backward, bs)
    pred = bytes((a + b) // 2 for a, b in zip(pred_forward, pred_backward))

    cur = nat.add_residual_s16(pred, res_s16)
    return cur