import subprocess
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class PreviewConfig:
    width: int = 640
    height: int = 480
    fps: int = 30
    title: str = "Preview"


class FFplayPreview:
    """
    Окно предпросмотра через ffplay, принимает raw gray кадры (W*H bytes) в stdin.
    """
    def __init__(self, cfg: PreviewConfig):
        self.cfg = cfg
        self.proc: Optional[subprocess.Popen] = None

    def start(self) -> None:
        if self.proc is not None:
            raise RuntimeError("Preview already started")

        cmd = [
            "ffplay",
            "-hide_banner",
            "-loglevel", "error",

            # low-latency для pipe
            "-fflags", "nobuffer",
            "-flags", "low_delay",
            "-framedrop",
            "-sync", "video",

            "-window_title", self.cfg.title,
            "-f", "rawvideo",
            "-pixel_format", "gray",
            "-video_size", f"{self.cfg.width}x{self.cfg.height}",
            "-framerate", str(self.cfg.fps),
            "-i", "pipe:0",
        ]

        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,  # важно: без буферизации на стороне Python
        )
        if self.proc.stdin is None:
            raise RuntimeError("Failed to open ffplay stdin")

    def write_frame(self, gray_frame: bytes) -> None:
        if self.proc is None or self.proc.stdin is None:
            raise RuntimeError("Preview not started")
        self.proc.stdin.write(gray_frame)
        self.proc.stdin.flush()

    def is_alive(self) -> bool:
        return self.proc is not None and (self.proc.poll() is None)

    def close(self) -> None:
        if self.proc is None:
            return
        try:
            if self.proc.stdin is not None:
                try:
                    self.proc.stdin.close()
                except Exception:
                    pass
            self.proc.terminate()
            self.proc.wait(timeout=1.0)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        self.proc = None