"""Подготовка фильтра FFmpeg для статичного фона и меняющихся карточек."""

import math
import re
from pathlib import Path


def _timestamps(values, offset=0):
    """Сбалансированное выражение setpts с номерами кадров."""
    if len(values) == 1:
        return str(values[0])
    mid = len(values) // 2
    left = _timestamps(values[:mid], offset)
    right = _timestamps(values[mid:], offset + mid)
    return f"if(lt(N,{offset + mid}),{left},{right})"


def sparse(src: Path, length: float) -> str:
    # Время ASS задано в сотых секунды. При 25 кадрах/с кадр длится 4 сотых.
    marks = {0, math.floor(length * 25) - 1, math.ceil(length * 25)}
    for line in src.read_text(encoding="utf-8").splitlines():
        if not line.startswith("Dialogue:"):
            continue
        for i, stamp in enumerate(line.split(",", 3)[1:3]):
            h, m, s, cs = map(int, re.split(r"[:.]", stamp))
            frame = ((h * 3600 + m * 60 + s) * 100 + cs + 3) // 4
            marks.add(frame)
            # На плавном появлении за 105 мс нужны все промежуточные кадры.
            if i == 0 and "\\fad(" in line:
                marks.update(range(frame, frame + 4))

    # FFmpeg запускается из временного каталога с фиксированными именами.
    # Полные пути пользователя с пробелами и запятыми в выражение не попадают.
    frames = sorted(marks)
    return (f"loop=loop={len(frames) - 1}:size=1:start=0,"
            f"setpts='{_timestamps(frames)}',ass={src.name}:fontsdir=fonts,"
            "fps=25:eof_action=pass")
