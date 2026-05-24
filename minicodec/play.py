from __future__ import annotations
import argparse
import subprocess
import time

from .container import read_header, iter_frames
from .jpegish import decode_iframe
from .pframe import decode_pframe


def run_play(path: str) -> None:
    with open(path, "rb") as f:
        hdr = read_header(f)
        w, h, fps = hdr.width, hdr.height, hdr.fps

        play_cmd = [
            "ffplay",
            "-hide_banner",
            "-loglevel", "error",
            "-window_title", f"PLAY {path}",
            "-f", "rawvideo",
            "-pixel_format", "gray",
            "-video_size", f"{w}x{h}",
            "-framerate", str(fps),
            "-i", "pipe:0",
        ]
        proc = subprocess.Popen(play_cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        assert proc.stdin is not None

        ref_dec = bytes([0]) * (w * h)

        period = 1.0 / max(1, fps)
        next_t = time.time()

        try:
            for t, payload in iter_frames(f):
                if proc.poll() is not None:
                    break

                if t == b"I":
                    dec = decode_iframe(payload)
                elif t == b"P":
                    dec = decode_pframe(payload, ref_dec)
                else:
                    raise ValueError(f"Unknown frame type {t!r}")

                ref_dec = dec
                proc.stdin.write(dec)

                # тайминг воспроизведения
                next_t += period
                sleep = next_t - time.time()
                if sleep > 0:
                    time.sleep(sleep)
                else:
                    next_t = time.time()

        except BrokenPipeError:
            pass
        finally:
            try:
                proc.terminate()
            except Exception:
                pass


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--in", dest="inp", type=str, required=True)
    args = p.parse_args(argv)
    run_play(args.inp)