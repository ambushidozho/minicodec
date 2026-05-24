from __future__ import annotations
import struct
from dataclasses import dataclass
from typing import BinaryIO, Iterator, Tuple


MAGIC = b"MCV2"


@dataclass(frozen=True)
class MCVHeader:
    width: int
    height: int
    fps: int

    gop: int
    bs: int
    search: int
    qi: int
    qp: int


def write_header(f: BinaryIO, hdr: MCVHeader) -> None:
    """
    Header layout (fixed 24 bytes):
      magic[4] = MCV2
      w u16
      h u16
      fps u8
      gop u8
      bs u8
      search u8
      qi u8
      qp u8
      reserved[10]
    """
    f.write(MAGIC)
    f.write(struct.pack("<HHBBBBBB", hdr.width, hdr.height, hdr.fps, hdr.gop, hdr.bs, hdr.search, hdr.qi, hdr.qp))
    f.write(b"\x00" * 10)


def read_header(f: BinaryIO) -> MCVHeader:
    m = f.read(4)
    if m != MAGIC:
        raise ValueError("Not an MCV2 file")
    w, h, fps, gop, bs, search, qi, qp = struct.unpack("<HHBBBBBB", f.read(10))
    _ = f.read(10)
    return MCVHeader(width=w, height=h, fps=fps, gop=gop, bs=bs, search=search, qi=qi, qp=qp)


def write_frame(f: BinaryIO, frame_type: bytes, payload: bytes) -> None:
    """
    frame_type: b'I' or b'P'
    record: type(1) size(u32) payload
    """
    if frame_type not in (b"I", b"P"):
        raise ValueError("Bad frame type")
    f.write(frame_type)
    f.write(struct.pack("<I", len(payload)))
    f.write(payload)


def iter_frames(f: BinaryIO) -> Iterator[Tuple[bytes, bytes]]:
    while True:
        t = f.read(1)
        if not t:
            return
        size_b = f.read(4)
        if len(size_b) != 4:
            raise ValueError("Truncated frame size")
        (n,) = struct.unpack("<I", size_b)
        payload = f.read(n)
        if len(payload) != n:
            raise ValueError("Truncated frame payload")
        yield t, payload