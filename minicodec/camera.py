import subprocess
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class CameraConfig:
    device_index: int = 0
    width: int = 640
    height: int = 480
    fps: int = 30
    pixel_format: str = "nv12"   # как в твоей рабочей команде


class FFMpegCameraNV12:
    """
    Захват кадров с камеры через ffmpeg (avfoundation) в формате raw NV12.
    Дальше можно:
      - взять Y plane как grayscale
      - позже (если понадобится) сделать NV12->RGB вручную
    """
    def __init__(self, cfg: CameraConfig):
        self.cfg = cfg
        self.proc: Optional[subprocess.Popen] = None

        self.y_size = cfg.width * cfg.height
        self.frame_size = self.y_size + self.y_size // 2  # NV12 = 1.5 * W*H

    def start(self) -> None:
        if self.proc is not None:
            raise RuntimeError("Camera already started")

        # cmd = [
        #     "ffmpeg",
        #     "-hide_banner",
        #     "-loglevel", "error",
        #     "-f", "avfoundation",
        #     "-pixel_format", self.cfg.pixel_format,     # nv12
        #     "-framerate", str(self.cfg.fps),
        #     "-video_size", f"{self.cfg.width}x{self.cfg.height}",
        #     "-i", str(self.cfg.device_index),
        #     "-f", "rawvideo",
        #     "-pix_fmt", "nv12",                          # гарантируем NV12 на выходе
        #     "pipe:1",
        # ]

        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel", "error",

            "-fflags", "nobuffer",
            "-flags", "low_delay",
            "-use_wallclock_as_timestamps", "1",
            "-re",

            "-f", "avfoundation",
            "-framerate", str(self.cfg.fps),
            "-video_size", f"{self.cfg.width}x{self.cfg.height}",
            "-i", str(self.cfg.device_index),

            "-vsync", "0",
            "-f", "rawvideo",
            "-pix_fmt", "nv12",
            "pipe:1",
        ]

        self.proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=10**7,
        )
        if self.proc.stdout is None:
            raise RuntimeError("Failed to open ffmpeg stdout")

    def read_frame_gray(self) -> bytes:
        """
        Возвращает grayscale кадр (Y plane) размером W*H.
        """
        if self.proc is None or self.proc.stdout is None:
            raise RuntimeError("Camera not started")

        data = self.proc.stdout.read(self.frame_size)
        if data is None or len(data) != self.frame_size:
            raise EOFError(f"Camera stream ended or frame truncated: got {0 if data is None else len(data)} bytes")

        return data[: self.y_size]  # Y plane

    def close(self) -> None:
        if self.proc is None:
            return
        try:
            self.proc.terminate()
            self.proc.wait(timeout=1.0)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        self.proc = None