# MiniCodec — учебный MPEG‑подобный видеокодек (macOS + Python + C++)

## 1. Назначение проекта

**MiniCodec** — готовый продукт/демонстрация видеокодека, который:

1. Захватывает видео со **встроенной камеры macOS** через `ffmpeg` (avfoundation).
2. Приводит кадры к **grayscale 320×240**.
3. Кодирует поток в собственный контейнер **`.mcv`** с I/P кадрами (MPEG‑подобная схема).
4. Декодирует обратно и показывает **RAW** и **DECODED** в двух окнах `ffplay`.
5. Считает метрики качества (**PSNR**) и статистику сжатия (размеры I/P, коэффициент сжатия).
6. Умеет **записывать** поток в файл и **воспроизводить** его без камеры.

---

## 2. Архитектура (потоки и данные)

### 2.1 Live режим (`python -m minicodec live`)

Используются 4 потока:

1) **Capture thread**
- читает кадры из `ffmpeg` (NV12 640×480),
- берёт Y‑плоскость (grayscale),
- downsample 2× → **320×240**,
- сохраняет *только последний* кадр в `shared.latest_raw` (старые кадры отбрасываются, чтобы не было накапливающейся задержки).

2) **RAW preview thread**
- отправляет `shared.latest_raw` в `ffplay` окно “RAW”.

3) **Codec thread**
- с частотой `--codec-fps` берёт последний `latest_raw`,
- кодирует кадр как I или P (по GOP),
- декодирует обратно (для синхронизации и предпросмотра),
- кладёт результат в `shared.latest_decoded`,
- считает PSNR(raw, decoded),
- обновляет статистику.

4) **DECODED preview thread**
- отправляет `shared.latest_decoded` в `ffplay` окно “DECODED”.

**Ключевой принцип:** в shared хранится “последний кадр”, поэтому задержка не растёт.

---

### 2.2 Record режим (`python -m minicodec record`)
- захват идёт в отдельном потоке,
- кодек тикает по таймеру `--codec-fps`,
- каждый закодированный кадр записывается в `.mcv`.

---

### 2.3 Play режим (`python -m minicodec play`)
- читает `.mcv`,
- декодирует I/P последовательно,
- выводит decoded кадры в `ffplay`.

---

## 3. Алгоритмы кодека

### 3.1 I‑кадр (intra) — формат `IFR3`

I‑кадр кодируется по JPEG‑подобной схеме:

1. Разбиение на блоки **8×8**
2. **Level shift**: `pixel - 128`
3. **DCT 2D**
4. **Квантование** по таблице качества (`quality`)
5. **ZigZag**
6. **RLE** для AC коэффициентов + EOB
7. **Хаффман** (канонический) по символам `run`/`EOB` (0..255)

#### Что в C++ и что в Python
- **C++ (`minicodec_native`)**: DCT/IDCT + quant/dequant + zigzag + RLE токены
- **Python**: построение Хаффмана, битстрим, упаковка payload

#### Структура `IFR3` payload
- `IFR3` magic
- `w,h,quality`
- `lengths[256]` — длины кодов Хаффмана для символов run/EOB
- `bitstream_len` + `bitstream` — закодированные run/EOB
- `vals` — DC коэффициенты + значения AC коэффициентов (int16) для всех `run != 255`

---

### 3.2 P‑кадр (inter) — формат `PFR2`

P‑кадр кодируется как:

1. **Оценка движения (motion estimation)**
   - блоки **bs×bs** (обычно 16×16),
   - окно поиска `±search`,
   - метрика **SAD**,
   - результат: вектор (dx,dy) на блок.

2. **Компенсация движения (motion compensation)**
   - строим predicted кадр из предыдущего **декодированного** кадра.

3. **Residual (ошибка предсказания)**
   - residual хранится как **int16**: `res = cur - pred` (без клиппинга).

4. **Кодирование residual через DCT‑пайплайн**
   - residual разбивается на 8×8,
   - DCT/quant/zigzag/RLE,
   - Huffman по run/EOB,
   - декодирование даёт residual обратно (int16),
   - восстановление: `cur = clamp(pred + residual)`.

#### Что в C++ и что в Python
- **C++**: motion estimation, compensation, residual_s16, add_residual_s16, DCT/IDCT токены для s16 residual
- **Python**: Huffman упаковка/распаковка residual токенов, контейнер `PFR2`

#### Структура `PFR2` payload
- `PFR2` magic
- `w,h,bs,search,quality`
- `vectors` (dx,dy int8) для каждого motion‑блока
- `residual_blob_len`
- `residual_blob`:
  - `lengths[256]`
  - `bitstream_len` + `bitstream` (runs/EOB)
  - `vals` (DC + AC vals int16)

---

### 3.3 GOP (Group of Pictures)
- Каждые `gop` кадров кодируются как **I**,
- остальные — **P** относительно предыдущего декодированного кадра.

---

## 4. Формат контейнера `.mcv` (MCV2)

Файл состоит из:
1) **Header** (magic `MCV2` + параметры)
2) последовательности записей кадров:
- `type` (1 байт): `I` или `P`
- `size` (u32)
- `payload` (size байт)

Header хранит:
- `width, height, fps` (fps = fps кодека, например 8)
- `gop, bs, search, qi, qp` (параметры, с которыми записывали)

---

## 5. Модули проекта

### Python пакет `minicodec/`
- `__main__.py` — диспетчер команд: `live`, `record`, `play`, `stats`
- `camera.py` — захват камеры через `ffmpeg` (avfoundation) в NV12 и извлечение Y‑плоскости
- `preview.py` — вывод rawvideo grayscale в `ffplay` через stdin
- `live.py` — live demo: 2 окна RAW/DECODED, I/P кодирование, PSNR, статистика
- `record.py` — запись `.mcv` с камеры с параметрами кодека
- `play.py` — воспроизведение `.mcv`
- `stats.py` — статистика по `.mcv`
- `container.py` — чтение/запись MCV2 header и кадров
- `metrics.py` — MSE/PSNR
- `huffman.py` — BitWriter/BitReader, построение Хаффмана, канонические коды, декод-таблица
- `jpegish.py` — `IFR3` encode/decode: native токены + Python Huffman упаковка
- `pframe.py` — `PFR2` encode/decode: native motion + native residual токены + Python Huffman упаковка

### C++ модуль `minicodec_native` (`native/*.cpp`)
- `motion.cpp` — SAD block matching + compensation
- `jpeg_tokens.cpp` — DCT/IDCT + quant + zigzag + RLE токены для u8 (I‑кадры)
- `jpeg_tokens_s16.cpp` — DCT/IDCT токены для s16 residual (P‑кадры)
- `residual_s16.cpp` — residual_s16 и add_residual_s16
- `bindings.cpp` — экспорт функций через pybind11

---
Сцена почти статичная (фон, мало движения)
можно увеличить gop (16–32)
search можно меньше (4–6)
qp можно ниже (35–40)
получишь очень маленькие P‑кадры

Сцена с активным движением (руки, лицо, повороты)
gop меньше (8–16)
search больше (8–12)
qp выше (45–55)
bs можно оставить 16, но если края “рвёт” — bs=8

Быстрое движение (резкие перемещения)
search обязательно больше
gop меньше
иногда выгоднее чаще I, чем пытаться тянуть P
## 6. Команды CLI

### 6.1 Live
```bash

## --gop 32-8
## --qi 30-70
## --qp 30-70
## --bs 32-8
## --search 4-12
## --codec-fps 6-20

## Максимальное качество
python -m minicodec live --codec-fps 20 --gop 8 --search 12 --qi 70 --qp 70 --bs 8

## Максимальная производительность
python -m minicodec live --codec-fps 8 --gop 32 --search 4 --qi 30 --qp 30 --bs 32

## Баланс 
python -m minicodec live --codec-fps 15 --gop 8 --search 8 --qi 55 --qp 55 --bs 12


python -m minicodec live --codec-fps 8 --gop 8 --search 8 --qi 40 --qp 40 --bs 32 
python -m minicodec live --codec-fps 12 --gop 8 --search 8 --qi 40 --qp 40 --bs 16 



python -m minicodec record --seconds 10 --out demo.mcv --gop 15 --b-frames 1 --qi 35 --qp 35 --qb 40 --save-raw
python -m minicodec stats --in demo.mcv
python -m minicodec play --in demo.mcv


python -m minicodec record --seconds 10 --out demo_no_b.mcv --gop 12 --b-frames 0 --qi 35 --qp 35 --qb 40 --save-raw
python -m minicodec stats --in demo_no_b.mcv
python -m minicodec stats --in demo_no_b.mcv --compare --device 0
python -m minicodec play --in demo_no_b.mcv


python -m minicodec record --seconds 10 --out demo.mcv --gop 12 --b-frames 2 --save-raw





