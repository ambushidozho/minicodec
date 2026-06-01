import argparse
import threading
import time
import queue
import struct
from dataclasses import dataclass
from typing import Optional, List, Tuple, Deque, Dict
from collections import deque

from .camera import CameraConfig, FFMpegCameraNV12
from .container import MCVHeader, MPEGParams, write_header, write_frame
from .jpegish import IJpegishConfig, encode_iframe, decode_iframe
from .pframe import PFrameConfig, encode_pframe, decode_pframe, encode_bframe, decode_bframe
from .metrics import psnr_u8


def calculate_psnr(original: bytes, decoded: bytes) -> float:
    """Calculate PSNR between two raw frames"""
    if len(original) != len(decoded):
        return 0.0
    
    mse = 0.0
    for a, b in zip(original, decoded):
        diff = a - b
        mse += diff * diff
    
    mse /= len(original)
    if mse == 0:
        return 100.0
    
    max_pixel = 255.0
    psnr = 10 * (max_pixel * max_pixel / mse) ** 0.1  # Fixed: 10 * log10(...)
    # Правильная формула:
    import math
    psnr = 10 * math.log10((max_pixel * max_pixel) / mse)
    return psnr


@dataclass
class FrameBuffer:
    idx: int
    pts: int
    raw: bytes
    frame_type: Optional[str] = None
    dts: Optional[int] = None


class MPEGGOPEncoder:
    def __init__(self, gop_size: int, b_frame_count: int = 2, open_gop: bool = False):
        self.gop_size = gop_size
        self.b_frame_count = b_frame_count
        self.open_gop = open_gop
        self.frame_buffer: Deque[FrameBuffer] = deque()
        self.next_pts = 0
        self.frame_idx = 0
        
    def add_frame(self, raw: bytes) -> Optional[List[Tuple[int, int, str, bytes]]]:
        frame = FrameBuffer(idx=self.frame_idx, pts=self.next_pts, raw=raw)
        self.frame_buffer.append(frame)
        self.frame_idx += 1
        self.next_pts += 1
        
        if len(self.frame_buffer) >= self.gop_size:
            return self._flush_gop()
        return None
    
    def _flush_gop(self) -> List[Tuple[int, int, str, bytes]]:
        if len(self.frame_buffer) == 0:
            return []
        
        frames = list(self.frame_buffer)
        self.frame_buffer.clear()
        
        num_frames = len(frames)
        
        for i, f in enumerate(frames):
            if i == 0:
                f.frame_type = "I"
            elif i == num_frames - 1:
                pattern_pos = i % (self.b_frame_count + 1)
                if pattern_pos == 0:
                    f.frame_type = "P"
                else:
                    f.frame_type = "P"  # B -> P в конце
            else:
                if i % (self.b_frame_count + 1) == 0:
                    f.frame_type = "P"
                else:
                    f.frame_type = "B"
        
        encoded_order = []
        i_frame = frames[0]
        encoded_order.append((i_frame.idx, i_frame.pts, i_frame.frame_type, i_frame.raw))
        
        p_positions = [i for i, f in enumerate(frames) if f.frame_type == "P" and i != 0]
        
        for p_idx, p_pos in enumerate(p_positions):
            p_frame = frames[p_pos]
            encoded_order.append((p_frame.idx, p_frame.pts, p_frame.frame_type, p_frame.raw))
            
            prev_pos = p_positions[p_idx - 1] if p_idx > 0 else 0
            for b_pos in range(prev_pos + 1, p_pos):
                if frames[b_pos].frame_type == "B":
                    encoded_order.append((frames[b_pos].idx, frames[b_pos].pts, 
                                        frames[b_pos].frame_type, frames[b_pos].raw))
        
        if p_positions:
            last_p_pos = p_positions[-1]
            for b_pos in range(last_p_pos + 1, num_frames - 1):
                if frames[b_pos].frame_type == "B":
                    encoded_order.append((frames[b_pos].idx, frames[b_pos].pts,
                                        frames[b_pos].frame_type, frames[b_pos].raw))
        
        return encoded_order
    
    def finish(self) -> List[Tuple[int, int, str, bytes]]:
        if not self.frame_buffer:
            return []
        
        frames = list(self.frame_buffer)
        for i in range(len(frames) - 1, -1, -1):
            if i == 0:
                continue
            elif i % (self.b_frame_count + 1) == 0:
                continue
            else:
                frames[i].frame_type = "P"
        
        self.frame_buffer = deque(frames)
        return self._flush_gop()


def run_record(device: int, fps: int, seconds: int, out_path: str,
               gop: int, bs: int, search: int, qi: int, qp: int, qb: int = None,
               b_frames: int = 2, open_gop: bool = False, save_raw: bool = False) -> None:
    """
    Запись видео с правильным MPEG порядком I/P/B кадров.
    Если save_raw=True, сохраняет сырые кадры в файл .raw
    """
    w, h = 640, 480
    frame_size = w * h
    target_frames = int(fps * seconds)
    
    effective_gop = ((gop - 1) // (b_frames + 1)) * (b_frames + 1) + 1
    if effective_gop != gop:
        print(f"⚠️ Корректируем GOP с {gop} на {effective_gop} для B={b_frames}")
        gop = effective_gop
    
    if qb is None:
        qb = min(qp + 5, 51)
    
    print(f"📹 MPEG Запись: {target_frames} кадров")
    print(f"   GOP: {gop} ({'открытый' if open_gop else 'закрытый'})")
    print(f"   B-кадры: {b_frames}  Паттерн: I + {b_frames}B + P + {b_frames}B + P...")
    print(f"   Качество: I={qi}, P={qp}, B={qb}")
    
    # Запуск камеры
    cam = FFMpegCameraNV12(CameraConfig(device_index=device, width=w, height=h, fps=fps))
    cam.start()
    
    frame_queue = queue.Queue()
    stop_flag = threading.Event()
    
    def capture_thread():
        try:
            while not stop_flag.is_set():
                gray = cam.read_frame_gray()
                frame_queue.put(gray)
        except Exception as e:
            print(f"❌ Ошибка захвата: {e}")
            stop_flag.set()
    
    t_cap = threading.Thread(target=capture_thread, daemon=True)
    t_cap.start()
    
    mpeg_encoder = MPEGGOPEncoder(gop_size=gop, b_frame_count=b_frames, open_gop=open_gop)
    decoded_frames: Dict[int, bytes] = {}
    
    ij_cfg = IJpegishConfig(width=w, height=h, quality=qi)
    p_cfg = PFrameConfig(width=w, height=h, bs=bs, search=search, quality=qp)
    b_cfg = PFrameConfig(width=w, height=h, bs=bs, search=search, quality=qb)
    
    captured_count = 0
    encoded_count = 0
    psnr_sum = 0.0
    psnr_count = 0
    
    # Файл для сырых кадров
    raw_file = None
    if save_raw:
        raw_path = out_path.replace('.mcv', '_raw.raw')
        raw_file = open(raw_path, 'wb')
        print(f"💾 Сырые кадры будут сохранены в {raw_path}")
    
    with open(out_path, "wb") as f:
        header = MCVHeader(width=w, height=h, fps=fps, gop=gop, 
                        bs=bs, search=search, qi=qi, qp=qp)
        mpeg_params = MPEGParams(b_frames=b_frames, open_gop=open_gop)
        write_header(f, header, mpeg_params)
        
        print(f"Запись в {out_path}...")
        
        while captured_count < target_frames and not stop_flag.is_set():
            try:
                raw = frame_queue.get(timeout=1.0)
                captured_count += 1
                
                # Сохраняем сырой кадр
                if raw_file:
                    raw_file.write(raw)
                
                ready_frames = mpeg_encoder.add_frame(raw)
                
                if ready_frames:
                    for frame_idx, pts, frame_type, raw_frame in ready_frames:
                        print(f"  Кодирование [{frame_idx}] PTS={pts} DTS={encoded_count}: {frame_type}", end="")
                        
                        if frame_type == "I":
                            payload = encode_iframe(raw_frame, ij_cfg)
                            write_frame(f, b"I", payload)
                            decoded = decode_iframe(payload)
                            decoded_frames[pts] = decoded
                            
                            # Считаем PSNR
                            psnr = calculate_psnr(raw_frame, decoded)
                            psnr_sum += psnr
                            psnr_count += 1
                            print(f" (размер: {len(payload)} байт, PSNR={psnr:.2f} dB)")
                            
                        elif frame_type == "P":
                            ref_pts = None
                            ref_frame = None
                            for candidate_pts in sorted(decoded_frames.keys()):
                                if candidate_pts < pts:
                                    ref_pts = candidate_pts
                                    ref_frame = decoded_frames[candidate_pts]
                                else:
                                    break
                            
                            if ref_frame is None:
                                print(" ⚠️ Нет референса, пропускаем...")
                                continue
                            
                            payload = encode_pframe(raw_frame, ref_frame, p_cfg)
                            write_frame(f, b"P", payload)
                            decoded = decode_pframe(payload, ref_frame)
                            decoded_frames[pts] = decoded
                            
                            psnr = calculate_psnr(raw_frame, decoded)
                            psnr_sum += psnr
                            psnr_count += 1
                            print(f" (ref=PTS={ref_pts}, размер={len(payload)} байт, PSNR={psnr:.2f} dB")
                            
                        elif frame_type == "B":
                            past_pts = None
                            past_frame = None
                            future_pts = None
                            future_frame = None
                            
                            for candidate_pts in sorted(decoded_frames.keys()):
                                if candidate_pts < pts:
                                    past_pts = candidate_pts
                                    past_frame = decoded_frames[candidate_pts]
                                elif candidate_pts > pts and future_frame is None:
                                    future_pts = candidate_pts
                                    future_frame = decoded_frames[candidate_pts]
                            
                            if past_frame is None:
                                print(" ⚠️ Нет прошлого референса, пропускаем...")
                                continue
                            
                            if future_frame is not None:
                                payload = encode_bframe(raw_frame, past_frame, future_frame, b_cfg)
                                write_frame(f, b"B", payload)
                                decoded = decode_bframe(payload, past_frame, future_frame)
                                print(f" (bidir: past={past_pts} future={future_pts}, размер={len(payload)} байт", end="")
                            else:
                                payload = encode_pframe(raw_frame, past_frame, b_cfg)
                                write_frame(f, b"P", payload)
                                decoded = decode_pframe(payload, past_frame)
                                print(f" (forward as P: past={past_pts}, размер={len(payload)} байт", end="")
                            
                            psnr = calculate_psnr(raw_frame, decoded)
                            psnr_sum += psnr
                            psnr_count += 1
                            print(f", PSNR={psnr:.2f} dB")
                        
                        encoded_count += 1
                        
                        if len(decoded_frames) > gop * 2:
                            keys = sorted(decoded_frames.keys())
                            for old_pts in keys[:-gop]:
                                del decoded_frames[old_pts]
                
                if captured_count % 30 == 0:
                    avg_psnr = psnr_sum / psnr_count if psnr_count > 0 else 0
                    print(f"  Захвачено: {captured_count}/{target_frames}, Закодировано: {encoded_count}, Средний PSNR: {avg_psnr:.2f} dB")
                    
            except queue.Empty:
                if captured_count >= target_frames:
                    break
                continue
        
        # Кодируем остаток
        print("\n  Завершаем последний GOP...")
        remaining = mpeg_encoder.finish()
        
        for frame_idx, pts, frame_type, raw_frame in remaining:
            print(f"  Кодирование [{frame_idx}] PTS={pts}: {frame_type}", end="")
            
            if frame_type == "I":
                payload = encode_iframe(raw_frame, ij_cfg)
                write_frame(f, b"I", payload)
                decoded = decode_iframe(payload)
            else:
                ref_pts = max([p for p in decoded_frames.keys() if p < pts], default=None)
                if ref_pts is None:
                    print(" ❌ Нет референса!")
                    continue
                payload = encode_pframe(raw_frame, decoded_frames[ref_pts], p_cfg)
                write_frame(f, b"P", payload)
                decoded = decode_pframe(payload, decoded_frames[ref_pts])
            
            psnr = calculate_psnr(raw_frame, decoded)
            psnr_sum += psnr
            psnr_count += 1
            print(f" (размер={len(payload)} байт, PSNR={psnr:.2f} dB)")
            encoded_count += 1
        
        avg_psnr = psnr_sum / psnr_count if psnr_count > 0 else 0
        print(f"\n💾 Закодировано {encoded_count} кадров в {out_path}")
        print(f"📊 Средний PSNR за время кодирования: {avg_psnr:.2f} dB")
    
    if raw_file:
        raw_file.close()
        print(f"💾 Сырые кадры сохранены. Для сравнения используйте:")
        print(f"   python -m minicodec stats --raw {raw_path} --in {out_path}")
    
    stop_flag.set()
    t_cap.join(timeout=2.0)
    cam.close()
    print("✅ Готово.")


def main(argv=None):
    p = argparse.ArgumentParser(description="MPEG-подобный рекордер с правильным порядком I/P/B")
    p.add_argument("--device", type=int, default=0)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--seconds", type=float, default=10.0)
    p.add_argument("--out", type=str, required=True)
    
    p.add_argument("--gop", type=int, default=12, help="Размер GOP")
    p.add_argument("--b-frames", type=int, default=2, help="Количество B-кадров между I/P")
    p.add_argument("--open-gop", action="store_true", help="Разрешить ссылки на предыдущий GOP")
    
    p.add_argument("--bs", type=int, default=16)
    p.add_argument("--search", type=int, default=6)
    p.add_argument("--qi", type=int, default=40)
    p.add_argument("--qp", type=int, default=35)
    p.add_argument("--qb", type=int, default=None)
    
    p.add_argument("--save-raw", action="store_true", help="Сохранить сырые кадры в отдельный файл")
    
    args = p.parse_args(argv)
    run_record(args.device, args.fps, args.seconds, args.out,
               args.gop, args.bs, args.search, args.qi, args.qp, args.qb,
               args.b_frames, args.open_gop, args.save_raw)


if __name__ == "__main__":
    main()