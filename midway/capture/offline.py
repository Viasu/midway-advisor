"""Local, sequential replay. Each yield owns its pixels, independent of the decoder."""
import re
from pathlib import Path

import av
from PySide6.QtGui import QImage


def natural_key(path):
    return [int(part) if part.isdigit() else part for part in re.split(r"([0-9]+)", path.name.lower())]


def frames(path):
    path = Path(path)
    if path.is_dir():
        images = sorted((p for p in path.iterdir() if p.is_file() and
                         p.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp", ".webp"}),
                        key=natural_key)
        if not images:
            raise ValueError("目录没有可回放的截图")
        for file in images:
            image = QImage(str(file))
            if image.isNull():
                raise ValueError(f"无法读取截图 {file.name}")
            yield image, 1000
        return

    if not path.is_file() or path.suffix.lower() not in {".mp4", ".mkv", ".webm", ".mov", ".avi"}:
        raise ValueError("请选择本地录屏文件")
    with av.open(str(path), options={"protocol_whitelist": "file"}) as video:
        if not video.streams.video:
            raise ValueError("录屏没有视频轨道")
        stream = video.streams.video[0]
        default = 1000 / float(stream.average_rate or 25)
        for frame in video.decode(stream):
            duration = float(frame.duration * frame.time_base * 1000) if frame.duration else default
            rgb = frame.reformat(format="rgba")
            plane = rgb.planes[0]
            yield QImage(plane, rgb.width, rgb.height, plane.line_size,
                         QImage.Format.Format_RGBA8888).copy(), duration
