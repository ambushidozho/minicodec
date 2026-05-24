from __future__ import annotations
import argparse
import os

from .container import read_header, iter_frames


def run_stats(path: str) -> None:
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        hdr = read_header(f)
        w, h, fps = hdr.width, hdr.height, hdr.fps

        nI = nP = 0
        bI = bP = 0

        for t, payload in iter_frames(f):
            if t == b"I":
                nI += 1
                bI += len(payload)
            elif t == b"P":
                nP += 1
                bP += len(payload)

    frames = nI + nP
    duration = frames / fps if fps > 0 else 0.0
    bitrate_kbps = (size * 8 / 1000) / duration if duration > 0 else 0.0

    avgI = (bI / nI) if nI else 0.0
    avgP = (bP / nP) if nP else 0.0

    print(f"File: {path}")
    print(f"Resolution: {w}x{h}  fps={fps}")
    print(f"Params: gop={hdr.gop} bs={hdr.bs} search={hdr.search} qi={hdr.qi} qp={hdr.qp}")
    print(f"Frames: total={frames}  I={nI}  P={nP}  duration≈{duration:.2f}s")
    print(f"Size: {size} bytes  bitrate≈{bitrate_kbps:.1f} kbps")
    print(f"Avg payload: I≈{avgI:.0f} B  P≈{avgP:.0f} B")


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--in", dest="inp", type=str, required=True)
    args = p.parse_args(argv)
    run_stats(args.inp)