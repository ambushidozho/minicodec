import argparse
import os
import math
import struct
from .container import read_header, iter_frames
from .jpegish import decode_iframe
from .pframe import decode_pframe, decode_bframe


def calculate_psnr(original: bytes, decoded: bytes) -> float:
    """Calculate PSNR between two raw frames"""
    if len(original) != len(decoded):
        raise ValueError(f"Size mismatch: {len(original)} vs {len(decoded)}")
    
    mse = 0.0
    for a, b in zip(original, decoded):
        diff = a - b
        mse += diff * diff
    
    mse /= len(original)
    if mse == 0:
        return 100.0
    
    max_pixel = 255.0
    psnr = 10 * math.log10((max_pixel * max_pixel) / mse)
    return psnr


def read_raw_frames(raw_path: str, w: int, h: int, num_frames: int) -> list:
    """Читает сырые кадры из файла .raw"""
    frame_size = w * h
    raw_frames = []
    
    with open(raw_path, "rb") as f:
        for i in range(num_frames):
            frame_data = f.read(frame_size)
            if len(frame_data) != frame_size:
                print(f"⚠️ Предупреждение: кадр {i} имеет {len(frame_data)} байт, ожидалось {frame_size}")
                break
            raw_frames.append(frame_data)
    
    return raw_frames


def decode_all_frames(path: str, w: int, h: int):
    """Декодирует все кадры из файла .mcv, возвращает (список_кадров, список_типов)"""
    with open(path, "rb") as f:
        hdr, mpeg_params = read_header(f)
        all_frames = list(iter_frames(f))
    
    # Декодируем I и P
    decoded_ip = {}
    decoded_frames = []  # (frame_num, pts, decoded)
    frame_types = []     # тип кадра в порядке PTS
    
    # Сначала декодируем I и P
    for idx, (ftype, payload) in enumerate(all_frames):
        if ftype == b'I':
            dec = decode_iframe(payload)
            decoded_ip[idx] = dec
            decoded_frames.append((idx, idx, dec, 'I'))
        elif ftype == b'P':
            ref_idx = max([i for i in decoded_ip.keys() if i < idx])
            dec = decode_pframe(payload, decoded_ip[ref_idx])
            decoded_ip[idx] = dec
            decoded_frames.append((idx, idx, dec, 'P'))
    
    # Потом декодируем B
    for idx, (ftype, payload) in enumerate(all_frames):
        if ftype == b'B':
            past_idx = max([i for i in decoded_ip.keys() if i < idx])
            future_idx = min([i for i in decoded_ip.keys() if i > idx], default=None)
            
            if future_idx is None:
                print(f"  B {idx} пропущен (нет будущего референса)")
                continue
            
            magic = payload[:4] if len(payload) >= 4 else b''
            if magic == b'BFR2' and future_idx is not None:
                dec = decode_bframe(payload, decoded_ip[past_idx], decoded_ip[future_idx])
                pts = (past_idx + future_idx) // 2
                ftype_char = 'B'
            else:
                dec = decode_pframe(payload, decoded_ip[past_idx])
                pts = past_idx + 1
                ftype_char = 'B'  # все равно B
            
            decoded_frames.append((idx, pts, dec, ftype_char))
    
    # Сортируем по PTS
    decoded_frames.sort(key=lambda x: x[1])
    
    frames = [dec for _, _, dec, _ in decoded_frames]
    types = [typ for _, _, _, typ in decoded_frames]
    
    return frames, types


def run_stats(video_path: str, raw_path: str = None) -> None:
    size = os.path.getsize(video_path)
    
    with open(video_path, "rb") as f:
        hdr, mpeg_params = read_header(f)
        w, h, fps = hdr.width, hdr.height, hdr.fps
        
        print(f"📊 Файл: {video_path}")
        print(f"📐 Разрешение: {w}x{h}  FPS: {fps}")
        print(f"⚙️  Параметры: GOP={hdr.gop} BS={hdr.bs} Search={hdr.search} QI={hdr.qi} QP={hdr.qp}")
        
        if mpeg_params:
            print(f"🎬 MPEG: B-кадров={mpeg_params.b_frames}, OpenGOP={'Да' if mpeg_params.open_gop else 'Нет'}")

        frame_count = 0
        i_count = p_count = b_count = 0
        i_bytes = p_bytes = b_bytes = 0

        for t, payload in iter_frames(f):
            frame_count += 1
            if t == b"I":
                i_count += 1
                i_bytes += len(payload)
            elif t == b"P":
                p_count += 1
                p_bytes += len(payload)
            elif t == b"B":
                b_count += 1
                b_bytes += len(payload)

        if frame_count == 0:
            print("❌ Нет кадров в файле")
            return

        duration = frame_count / fps if fps else 0.0
        bitrate = (size * 8 / 1000) / duration if duration else 0.0
        
        # Несжатый размер
        raw_size = frame_count * w * h
        compression_ratio = raw_size / size if size > 0 else 0

        print(f"\n📈 Статистика кадров:")
        print(f"   Всего: {frame_count}  I={i_count}  P={p_count}  B={b_count}")
        print(f"💾 Размер: {size:,} байт  ({size / 1024:.1f} KB, {size / 1024 / 1024:.2f} MB)")
        print(f"📡 Битрейт: {bitrate:.1f} kbps")
        print(f"🗜️  Сжатие: {compression_ratio:.1f}:1 (было {raw_size:,} байт -> стало {size:,})")
        
        if i_count > 0:
            print(f"\n📦 Средний размер кадра:")
            print(f"   I: {i_bytes // i_count:,} байт", end="")
        if p_count > 0:
            print(f"   P: {p_bytes // p_count:,} байт", end="")
        if b_count > 0:
            print(f"   B: {b_bytes // b_count:,} байт", end="")
        print()
        print(f"⏱️  Длительность: {duration:.2f} сек")
        
        # Сравнение с сырыми кадрами из файла
        if raw_path and os.path.exists(raw_path):
            print(f"\n🔬 Сравнение с оригиналом ({raw_path})...")
            
            # Декодируем видео
            print(f"   Декодирование {frame_count} кадров...")
            decoded_frames, frame_types = decode_all_frames(video_path, w, h)
            
            # Читаем сырые кадры
            raw_frames = read_raw_frames(raw_path, w, h, len(decoded_frames))
            
            if len(raw_frames) != len(decoded_frames):
                print(f"   ⚠️ Предупреждение: сырых {len(raw_frames)}, декодировано {len(decoded_frames)}")
            
            # Вычисляем PSNR для каждого типа кадров
            i_psnr = []
            p_psnr = []
            b_psnr = []
            all_psnr = []
            
            count = min(len(raw_frames), len(decoded_frames))
            print(f"   Вычисление PSNR для {count} кадров...")
            
            for i in range(count):
                psnr = calculate_psnr(raw_frames[i], decoded_frames[i])
                all_psnr.append(psnr)
                
                # Определяем тип кадра из frame_types
                if i < len(frame_types):
                    ftype = frame_types[i]
                    if ftype == 'I':
                        i_psnr.append(psnr)
                    elif ftype == 'P':
                        p_psnr.append(psnr)
                    else:
                        b_psnr.append(psnr)
            
            avg_psnr = sum(all_psnr) / len(all_psnr) if all_psnr else 0
            min_psnr = min(all_psnr) if all_psnr else 0
            max_psnr = max(all_psnr) if all_psnr else 0
            
            print(f"\n📊 PSNR (пиковое отношение сигнал/шум):")
            print(f"   Средний: {avg_psnr:.2f} dB")
            print(f"   Минимальный: {min_psnr:.2f} dB")
            print(f"   Максимальный: {max_psnr:.2f} dB")
            
            if i_psnr:
                print(f"\n   По типам кадров:")
                print(f"   I-кадры: {sum(i_psnr)/len(i_psnr):.2f} dB ({len(i_psnr)} шт)")
            if p_psnr:
                print(f"   P-кадры: {sum(p_psnr)/len(p_psnr):.2f} dB ({len(p_psnr)} шт)")
            if b_psnr:
                print(f"   B-кадры: {sum(b_psnr)/len(b_psnr):.2f} dB ({len(b_psnr)} шт)")
            
            # Оценка качества
            if avg_psnr > 40:
                quality = "✨ Отлично (почти без потерь)"
            elif avg_psnr > 35:
                quality = "👍 Хорошо"
            elif avg_psnr > 30:
                quality = "👌 Удовлетворительно"
            elif avg_psnr > 25:
                quality = "⚠️ Приемлемо (видны артефакты)"
            else:
                quality = "💩 Плохо (сильные искажения)"
            
            print(f"\n🏆 Оценка качества: {quality}")
            print(f"\n💡 PSNR > 40 dB — отлично, 30-40 dB — хорошо, 20-30 dB — приемлемо")
            
        elif raw_path:
            print(f"\n❌ Файл с сырыми кадрами не найден: {raw_path}")
            print(f"   Запишите видео с флагом --save-raw")


def main(argv=None):
    p = argparse.ArgumentParser(description="Анализ MPEG-видеофайла")
    p.add_argument("--in", dest="inp", type=str, required=True, help="Входной .mcv файл")
    p.add_argument("--raw", type=str, default=None, help="Файл с сырыми кадрами (.raw) для сравнения")
    args = p.parse_args(argv)
    
    # Автоматически ищем .raw файл, если не указан
    raw_path = args.raw
    if not raw_path:
        base = os.path.splitext(args.inp)[0]
        raw_path = base + "_raw.raw"
    
    run_stats(args.inp, raw_path)


if __name__ == "__main__":
    main()