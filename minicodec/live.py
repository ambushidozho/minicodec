import argparse
import threading
import time
from dataclasses import dataclass
from typing import Optional

from .camera import CameraConfig, FFMpegCameraNV12
from .preview import PreviewConfig, FFplayPreview

from .jpegish import IJpegishConfig, encode_iframe, decode_iframe
from .pframe import PFrameConfig, encode_pframe, decode_pframe
from .metrics import psnr_u8


# def downsample2x_gray(gray: bytes, w: int, h: int) -> bytes:
#     w2, h2 = w // 2, h // 2
#     out = bytearray(w2 * h2)
#     idx = 0
#     for y in range(0, h, 2):
#         row = y * w
#         for x in range(0, w, 2):
#             out[idx] = gray[row + x]
#             idx += 1
#     return bytes(out)


@dataclass
class Shared:
    lock: threading.Lock
    latest_raw: Optional[bytes] = None
    latest_decoded: Optional[bytes] = None

    capture_frames: int = 0
    codec_frames: int = 0

    last_payload_size: int = 0
    last_frame_type: str = "?"

    i_frames: int = 0
    p_frames: int = 0
    i_bytes: int = 0
    p_bytes: int = 0

    last_psnr: float = 0.0
    psnr_sum: float = 0.0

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
                shared.capture_frames += 1
    except Exception as e:
        import traceback
        traceback.print_exc()
        with shared.lock:
            shared.stop = True



def preview_thread_fn(prev: FFplayPreview, shared: Shared, fps: int, frame_size: int, which: str):
    period = 1.0 / max(1, fps)
    next_t = time.time()
    last = bytes([0]) * frame_size

    try:
        while True:
            with shared.lock:
                if shared.stop:
                    return
                if which == "raw":
                    if shared.latest_raw is not None:
                        last = shared.latest_raw
                else:
                    if shared.latest_decoded is not None:
                        last = shared.latest_decoded

            if not prev.is_alive():
                with shared.lock:
                    shared.stop = True
                return

            try:
                prev.write_frame(last)
            except BrokenPipeError:
                with shared.lock:
                    shared.stop = True
                return

            next_t += period
            sleep = next_t - time.time()
            if sleep > 0:
                time.sleep(sleep)
            else:
                next_t = time.time()
    finally:
        prev.close()


def codec_thread_fn(shared: Shared, frame_size: int, target_codec_fps: float,
                    gop: int, bs: int, search: int, qi: int, qp: int):
    W, H = 640, 480

    ij_cfg = IJpegishConfig(width=W, height=H, quality=qi)
    p_cfg = PFrameConfig(width=W, height=H, bs=bs, search=search, quality=qp)

    period = 1.0 / max(0.1, target_codec_fps)
    next_t = time.time()

    ref_dec = bytes([0]) * frame_size
    frame_idx = 0

    while True:
        with shared.lock:
            if shared.stop:
                return
            raw = shared.latest_raw

        if raw is None:
            time.sleep(0.01)
            continue

        now = time.time()
        if now < next_t:
            time.sleep(min(0.01, next_t - now))
            continue
        next_t = now + period

        is_i = (frame_idx == 0) or (frame_idx % gop == 0)

        try:
            if is_i:
                payload = encode_iframe(raw, ij_cfg)
                dec = decode_iframe(payload)
                ftype = "I"
                with shared.lock:
                    shared.i_frames += 1
                    shared.i_bytes += len(payload)
            else:
                payload = encode_pframe(raw, ref_dec, p_cfg)
                dec = decode_pframe(payload, ref_dec)
                ftype = "P"
                with shared.lock:
                    shared.p_frames += 1
                    shared.p_bytes += len(payload)
        except Exception:
            import traceback
            traceback.print_exc()
            break
            return

        ref_dec = dec
        ps = psnr_u8(raw, dec)

        with shared.lock:
            shared.latest_decoded = dec
            shared.codec_frames += 1
            shared.last_payload_size = len(payload)
            shared.last_frame_type = ftype
            shared.last_psnr = ps
            shared.psnr_sum += ps

        frame_idx += 1


def run_live(device: int, fps: int, codec_fps: float, gop: int, bs: int, search: int, qi: int, qp: int) -> None:
    cap_w, cap_h = 640, 480
    work_w, work_h = 640, 480
    frame_size = work_w * work_h

    cam = FFMpegCameraNV12(CameraConfig(device_index=device, width=cap_w, height=cap_h, fps=fps, pixel_format="nv12"))
    cam.start()

    raw_prev = FFplayPreview(PreviewConfig(width=work_w, height=work_h, fps=fps, title="RAW (320x240)"))
    dec_prev = FFplayPreview(PreviewConfig(width=work_w, height=work_h, fps=fps, title="DECODED (320x240)"))
    raw_prev.start()
    dec_prev.start()

    shared = Shared(lock=threading.Lock())

    t_cap = threading.Thread(target=capture_thread_fn, args=(cam, shared, cap_w, cap_h), daemon=True)
    t_raw = threading.Thread(target=preview_thread_fn, args=(raw_prev, shared, fps, frame_size, "raw"), daemon=True)
    t_codec = threading.Thread(
        target=codec_thread_fn,
        args=(shared, frame_size, codec_fps, gop, bs, search, qi, qp),
        daemon=True
    )
    t_dec = threading.Thread(target=preview_thread_fn, args=(dec_prev, shared, fps, frame_size, "dec"), daemon=True)

    t0 = time.time()
    last_print = t0
    last_cap = 0
    last_codec = 0

    print("Live started. Close any ffplay window to stop.")
    print(f"Settings: capture=640x480@{fps} work=320x240 codec_fps≈{codec_fps} gop={gop} bs={bs} search={search} qi={qi} qp={qp}")

    t_cap.start()
    t_raw.start()
    t_codec.start()
    t_dec.start()

    try:
        while True:
            time.sleep(0.2)
            with shared.lock:
                if shared.stop:
                    break
                cap_n = shared.capture_frames
                cod_n = shared.codec_frames
                payload = shared.last_payload_size
                ftype = shared.last_frame_type

                i_n = shared.i_frames
                p_n = shared.p_frames
                i_b = shared.i_bytes
                p_b = shared.p_bytes

                ps_last = shared.last_psnr
                ps_sum = shared.psnr_sum

            now = time.time()
            if now - last_print >= 1.0:
                dt = now - last_print
                cap_fps_inst = (cap_n - last_cap) / dt
                codec_fps_inst = (cod_n - last_codec) / dt

                ratio = (frame_size / payload) if payload > 0 else 0.0
                avg_i = (i_b / i_n) if i_n > 0 else 0.0
                avg_p = (p_b / p_n) if p_n > 0 else 0.0
                psnr_avg = (ps_sum / cod_n) if cod_n > 0 else 0.0

                print(
                    f"cap_fps≈{cap_fps_inst:.1f} codec_fps≈{codec_fps_inst:.1f} "
                    f"last={ftype} {payload}B comp≈{ratio:.2f}x "
                    f"PSNR last/avg={ps_last:.2f}/{psnr_avg:.2f}dB "
                    f"I:{i_n} avg={avg_i:.0f}B P:{p_n} avg={avg_p:.0f}B"
                )

                last_print = now
                last_cap = cap_n
                last_codec = cod_n
    finally:
        with shared.lock:
            shared.stop = True
        cam.close()
        raw_prev.close()
        dec_prev.close()
        print("Live stopped.")


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--device", type=int, default=0)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--codec-fps", type=float, default=8.0)

    p.add_argument("--gop", type=int, default=16)
    p.add_argument("--bs", type=int, default=16)
    p.add_argument("--search", type=int, default=6)
    p.add_argument("--qi", type=int, default=40)
    p.add_argument("--qp", type=int, default=35)

    args = p.parse_args(argv)
    run_live(args.device, args.fps, args.codec_fps, args.gop, args.bs, args.search, args.qi, args.qp)