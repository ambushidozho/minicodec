# frame_queue.py

from enum import Enum
from dataclasses import dataclass
from typing import List

class FrameType(Enum):
    I = 1
    P = 2
    B = 3

@dataclass
class Frame:
    raw: bytes
    pts: int
    dts: int
    frame_type: FrameType

class FrameQueue:
    def __init__(self, gop_size: int):
        self.gop_size = gop_size
        self.frames = []

    def push(self, raw: bytes, pts: int) -> List[Frame]:
        self.frames.append(Frame(raw=raw, pts=pts, dts=None, frame_type=None))
        if len(self.frames) >= self.gop_size:
            return self.flush()
        return []

    def flush(self) -> List[Frame]:
        if not self.frames:
            return []

        sorted_frames = sorted(self.frames, key=lambda f: f.pts)
        self.frames = []

        for i, f in enumerate(sorted_frames):
            if i == 0:
                f.frame_type = FrameType.I
            elif (i % 3) == 1:
                f.frame_type = FrameType.P
            else:
                f.frame_type = FrameType.B

        for i, f in enumerate(sorted_frames):
            f.dts = i

        return sorted_frames