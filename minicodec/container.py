from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import BinaryIO, Iterator, Tuple, Optional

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


@dataclass(frozen=True)
class MPEGParams:
    b_frames: int = 2
    open_gop: bool = False
    reserved: int = 0


def write_header(f: BinaryIO, hdr: MCVHeader, mpeg_params: Optional[MPEGParams] = None) -> None:
    f.write(MAGIC)
    f.write(struct.pack("<HHBBBBBB", hdr.width, hdr.height, hdr.fps, hdr.gop, hdr.bs, hdr.search, hdr.qi, hdr.qp))
    
    if mpeg_params:
        flags = (1 << 0) if mpeg_params.open_gop else 0
        f.write(struct.pack("<BBBBBBI", mpeg_params.b_frames, flags, 0, 0, 0, 0, 0))
    else:
        f.write(b"\x00" * 10)


def read_header(f: BinaryIO) -> Tuple[MCVHeader, Optional[MPEGParams]]:
    m = f.read(4)
    if m != MAGIC:
        raise ValueError("Not an MCV2 file")
    w, h, fps, gop, bs, search, qi, qp = struct.unpack("<HHBBBBBB", f.read(10))
    
    reserved = f.read(10)
    mpeg_params = None
    
    b_frames = reserved[0]
    flags = reserved[1]
    
    if b_frames > 0 or flags > 0:
        open_gop = bool(flags & 1)
        mpeg_params = MPEGParams(b_frames=b_frames, open_gop=open_gop)
    
    return MCVHeader(width=w, height=h, fps=fps, gop=gop, bs=bs, search=search, qi=qi, qp=qp), mpeg_params


def write_frame(f: BinaryIO, frame_type: bytes, payload: bytes) -> None:
    if frame_type not in (b"I", b"P", b"B"):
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
            raise ValueError(f"Truncated frame payload: expected {n} bytes, got {len(payload)}")
        
        yield t, payload


def read_all_frames(f: BinaryIO) -> Iterator[Tuple[bytes, bytes]]:
    pos = f.tell()
    f.seek(0)
    hdr, mpeg_params = read_header(f)
    
    yield from iter_frames(f)