from __future__ import annotations
import argparse
import threading
import time
from dataclasses import dataclass
from typing import Optional

from .camera import CameraConfig, FFMpegCameraNV12
from .container import MCVHeader, write_header, write_frame
from .jpegish import IJpegishConfig, encode_iframe, decode_iframe
from .pframe import PFrameConfig, encode_pframe, decode_pframe


def downsample2x_gray(gray: bytes, w: int, h: int) -> bytes:
    w2, h2 = w // 2, h // 2
    out = bytearray(w2 * h2)
    idx = 0
    for y in range(0, h, 2):
        row = y * w
        for x in range(0, w, 2):
            out[idx] = gray[row + x]
            idx += 1
    return bytes(out)


@dataclass
class Shared:
    lock: threading.Lock
    latest_raw: Optional[bytes] = None
    stop: bool = False


def capture_thread_fn(cam: FFMpegCameraNV12, shared: Shared, cap_w: int, cap_h: int):
    try:
        while True:
            with shared.lock:
                if shared.stop:
                    return
            gray = cam.read_frame_gray()
            # small = downsample2x_gray(gray, cap_w, cap_h)
            small = gray
            with shared.lock:
                shared.latest_raw = small
    except Exception:
        with shared.lock:
            shared.stop = True


def run_record(device: int, fps: int, codec_fps: float, seconds: float, out_path: str,
               gop: int, bs: int, search: int, qi: int, qp: int) -> None:
    cap_w, cap_h = 640, 480
    w, h = 640, 480
    frame_size = w * h

    cam = FFMpegCameraNV12(CameraConfig(device_index=device, width=cap_w, height=cap_h, fps=fps, pixel_format="nv12"))
    cam.start()

    shared = Shared(lock=threading.Lock())
    t_cap = threading.Thread(target=capture_thread_fn, args=(cam, shared, cap_w, cap_h), daemon=True)
    t_cap.start()

    ij_cfg = IJpegishConfig(width=w, height=h, quality=qi)
    p_cfg = PFrameConfig(width=w, height=h, bs=bs, search=search, quality=qp)

    period = 1.0 / max(0.1, codec_fps)
    next_t = time.time()

    ref_dec = bytes([0]) * frame_size
    frame_idx = 0

    t_end = time.time() + seconds
    out_fps = int(round(codec_fps))

    with open(out_path, "wb") as f:
        write_header(f, MCVHeader(width=w, height=h, fps=out_fps, gop=gop, bs=bs, search=search, qi=qi, qp=qp))
        print(f"Recording to {out_path} for {seconds}s at codec_fps≈{codec_fps} ...")
        print(f"Params: gop={gop} bs={bs} search={search} qi={qi} qp={qp}")

        while time.time() < t_end:
            now = time.time()
            if now < next_t:
                time.sleep(min(0.005, next_t - now))
                continue
            next_t = now + period

            with shared.lock:
                if shared.stop:
                    break
                raw = shared.latest_raw

            if raw is None:
                continue

            is_i = (frame_idx == 0) or (frame_idx % gop == 0)

            if is_i:
                payload = encode_iframe(raw, ij_cfg)
                dec = decode_iframe(payload)
                write_frame(f, b"I", payload)
            else:
                payload = encode_pframe(raw, ref_dec, p_cfg)
                dec = decode_pframe(payload, ref_dec)
                write_frame(f, b"P", payload)

            ref_dec = dec
            frame_idx += 1

    with shared.lock:
        shared.stop = True
    cam.close()
    print("Done.")


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--device", type=int, default=0)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--codec-fps", type=float, default=8.0)
    p.add_argument("--seconds", type=float, default=10.0)
    p.add_argument("--out", type=str, required=True)

    p.add_argument("--gop", type=int, default=16)
    p.add_argument("--bs", type=int, default=16)
    p.add_argument("--search", type=int, default=6)
    p.add_argument("--qi", type=int, default=40)
    p.add_argument("--qp", type=int, default=35)

    args = p.parse_args(argv)
    run_record(args.device, args.fps, args.codec_fps, args.seconds, args.out,
               args.gop, args.bs, args.search, args.qi, args.qp)