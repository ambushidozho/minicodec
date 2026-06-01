# from __future__ import annotations

# def sad_block(cur: bytes, ref: bytes, w: int, x0: int, y0: int, x1: int, y1: int, bs: int) -> int:
#     s = 0
#     for y in range(bs):
#         i0 = (y0 + y) * w + x0
#         i1 = (y1 + y) * w + x1
#         row0 = cur[i0:i0+bs]
#         row1 = ref[i1:i1+bs]
#         # вручную, чтобы без numpy
#         for a, b in zip(row0, row1):
#             s += (a - b) if a >= b else (b - a)
#     return s


# def estimate_motion(cur: bytes, ref: bytes, w: int, h: int, bs: int = 16, search: int = 8):
#     """
#     Возвращает список векторов (dx,dy) для блоков в порядке сканирования.
#     dx,dy: смещение, которое надо применить к координатам блока в cur, чтобы взять блок из ref:
#       pred(x,y) = ref(x+dx, y+dy)
#     """
#     vectors = []
#     for by in range(0, h, bs):
#         for bx in range(0, w, bs):
#             best = 10**18
#             best_dx = 0
#             best_dy = 0

#             # ограничим область поиска границами
#             for dy in range(-search, search + 1):
#                 ry = by + dy
#                 if ry < 0 or ry + bs > h:
#                     continue
#                 for dx in range(-search, search + 1):
#                     rx = bx + dx
#                     if rx < 0 or rx + bs > w:
#                         continue
#                     s = sad_block(cur, ref, w, bx, by, rx, ry, bs)
#                     if s < best:
#                         best = s
#                         best_dx = dx
#                         best_dy = dy

#             vectors.append((best_dx, best_dy))
#     return vectors


# def compensate(ref: bytes, w: int, h: int, vectors, bs: int = 16) -> bytes:
#     """
#     Строит predicted кадр по ref и векторам.
#     """
#     out = bytearray(w * h)
#     idx = 0
#     for by in range(0, h, bs):
#         for bx in range(0, w, bs):
#             dx, dy = vectors[idx]
#             idx += 1
#             rx = bx + dx
#             ry = by + dy
#             for y in range(bs):
#                 src_i = (ry + y) * w + rx
#                 dst_i = (by + y) * w + bx
#                 out[dst_i:dst_i+bs] = ref[src_i:src_i+bs]
#     return bytes(out)


# def residual_u8(cur: bytes, pred: bytes) -> bytes:
#     """
#     residual = cur - pred, сдвиг +128 и clamp в u8.
#     """
#     out = bytearray(len(cur))
#     for i, (a, b) in enumerate(zip(cur, pred)):
#         v = (a - b) + 128
#         if v < 0: v = 0
#         elif v > 255: v = 255
#         out[i] = v
#     return bytes(out)


# def add_residual(pred: bytes, res_u8: bytes) -> bytes:
#     """
#     восстановление: cur = pred + (res_u8 - 128), clamp u8
#     """
#     out = bytearray(len(pred))
#     for i, (p, r) in enumerate(zip(pred, res_u8)):
#         v = p + (r - 128)
#         if v < 0: v = 0
#         elif v > 255: v = 255
#         out[i] = v
#     return bytes(out)