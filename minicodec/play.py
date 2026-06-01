from __future__ import annotations
import argparse
import subprocess
import time

from .container import read_header, iter_frames
from .jpegish import decode_iframe
from .pframe import decode_pframe, decode_bframe

def run_play(path: str) -> None:
    with open(path, "rb") as f:
        hdr, mpeg_params = read_header(f)
        w, h, fps = hdr.width, hdr.height, hdr.fps
        print(f"▶️ Playing {path} {w}x{h} @ {fps} fps")
        
        # Запускаем ffplay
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
            "-autoexit",  # <- закрывается после окончания видео
        ]
        proc = subprocess.Popen(play_cmd, stdin=subprocess.PIPE)
        assert proc.stdin is not None

        # Читаем все кадры
        all_frames = list(iter_frames(f))
        print(f"Total frames: {len(all_frames)}")
        
        # Декодируем I и P
        decoded_ip = {}
        all_decoded = []
        
        print("Decoding I/P frames...")
        for idx, (ftype, payload) in enumerate(all_frames):
            if ftype == b'I':
                dec = decode_iframe(payload)
                decoded_ip[idx] = dec
                all_decoded.append((idx, dec))
            elif ftype == b'P':
                ref_idx = max([i for i in decoded_ip.keys() if i < idx])
                dec = decode_pframe(payload, decoded_ip[ref_idx])
                decoded_ip[idx] = dec
                all_decoded.append((idx, dec))
        
        # Декодируем B
        print("Decoding B frames...")
        for idx, (ftype, payload) in enumerate(all_frames):
            if ftype == b'B':
                past_idx = max([i for i in decoded_ip.keys() if i < idx])
                future_idx = min([i for i in decoded_ip.keys() if i > idx], default=None)
                
                if future_idx is None:
                    print(f"  B {idx} skipped (no future reference)")
                    continue
                
                magic = payload[:4]
                
                if magic == b'BFR2':
                    dec = decode_bframe(payload, decoded_ip[past_idx], decoded_ip[future_idx])
                    pts = (past_idx + future_idx) // 2
                else:
                    dec = decode_pframe(payload, decoded_ip[past_idx])
                    pts = past_idx + 1
                
                all_decoded.append((pts, dec))
        
        # Сортируем по PTS
        all_decoded.sort(key=lambda x: x[0])
        
        print(f"\nSending {len(all_decoded)} frames to ffplay...")
        for pts, dec in all_decoded:
            proc.stdin.write(dec)
        
        # Закрываем stdin и ждем завершения ffplay (с -autoexit он закроется сам)
        proc.stdin.close()
        proc.wait()
        print("✅ Done")

def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--in", dest="inp", type=str, required=True)
    args = p.parse_args(argv)
    run_play(args.inp)