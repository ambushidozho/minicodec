from __future__ import annotations
from dataclasses import dataclass
import heapq
from typing import Dict, List, Tuple


@dataclass(frozen=True)
class Code:
    bits: int   # код как число
    nbits: int  # длина


class BitWriter:
    def __init__(self):
        self.buf = bytearray()
        self.acc = 0
        self.n = 0  # сколько бит в acc

    def write(self, bits: int, nbits: int):
        while nbits > 0:
            take = min(8 - self.n, nbits)
            shift = nbits - take
            chunk = (bits >> shift) & ((1 << take) - 1)
            self.acc = (self.acc << take) | chunk
            self.n += take
            nbits -= take
            if self.n == 8:
                self.buf.append(self.acc & 0xFF)
                self.acc = 0
                self.n = 0

    def finish(self) -> bytes:
        if self.n:
            self.acc <<= (8 - self.n)
            self.buf.append(self.acc & 0xFF)
            self.acc = 0
            self.n = 0
        return bytes(self.buf)


class BitReader:
    def __init__(self, data: bytes):
        self.data = data
        self.i = 0
        self.acc = 0
        self.n = 0

    def read1(self) -> int:
        if self.n == 0:
            if self.i >= len(self.data):
                raise EOFError
            self.acc = self.data[self.i]
            self.i += 1
            self.n = 8
        bit = (self.acc >> 7) & 1
        self.acc = (self.acc << 1) & 0xFF
        self.n -= 1
        return bit


def build_huffman_lengths(freq: List[int], max_bits: int = 16) -> List[int]:
    """
    Возвращает длины кодов для символов 0..len(freq)-1.
    Простой Хаффман без строгого ограничения max_bits (для учебного проекта ок).
    """
    heap = []
    for sym, f in enumerate(freq):
        if f > 0:
            heap.append((f, sym, None, None))
    if not heap:
        return [0] * len(freq)
    if len(heap) == 1:
        lengths = [0] * len(freq)
        lengths[heap[0][1]] = 1
        return lengths

    heapq.heapify(heap)
    next_id = len(freq)

    # узлы: (freq, id, left, right) где left/right = node
    while len(heap) > 1:
        f1, id1, l1, r1 = heapq.heappop(heap)
        f2, id2, l2, r2 = heapq.heappop(heap)
        heapq.heappush(heap, (f1 + f2, next_id, (f1, id1, l1, r1), (f2, id2, l2, r2)))
        next_id += 1

    root = heap[0]

    lengths = [0] * len(freq)

    def walk(node, depth: int):
        f, nid, left, right = node
        if left is None and right is None and nid < len(freq):
            lengths[nid] = depth
            return
        if left is not None:
            walk(left, depth + 1)
        if right is not None:
            walk(right, depth + 1)

    walk(root, 0)

    # ограничим нулевую глубину (на всякий)
    for i, L in enumerate(lengths):
        if L == 0 and freq[i] > 0:
            lengths[i] = 1

    return lengths


def canonical_codes(lengths: List[int]) -> Dict[int, Code]:
    """
    Канонический Хаффман: по длинам строим коды.
    Возвращает map sym -> Code(bits, nbits)
    """
    items = [(L, sym) for sym, L in enumerate(lengths) if L > 0]
    items.sort()  # сначала по длине, потом по символу

    code = 0
    prev_len = 0
    out: Dict[int, Code] = {}

    for L, sym in items:
        code <<= (L - prev_len)
        out[sym] = Code(bits=code, nbits=L)
        code += 1
        prev_len = L

    return out


def build_decode_table(lengths: List[int]) -> Dict[Tuple[int, int], int]:
    """
    Таблица для декодирования: (bits, nbits) -> sym
    Для простоты делаем словарь всех кодов.
    """
    enc = canonical_codes(lengths)
    dec: Dict[Tuple[int, int], int] = {}
    for sym, c in enc.items():
        dec[(c.bits, c.nbits)] = sym
    return dec