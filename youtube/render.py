"""Собрать видеоуроки 1–26 из проверенных WAV и готового фона без озвучки и публикации."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from youtube.accel import sparse
from youtube.lesson import LESSONS, Fonts, build, find_fonts

BACKGROUND_BYTES = 1920 * 1080 * 3 // 2


def parse_only(value: str):
    try:
        numbers = set()
        for part in value.split(","):
            first, sep, last = part.strip().partition("-")
            lo, hi = int(first), int(last) if sep else int(first)
            if not 1 <= lo <= hi <= 26:
                raise ValueError
            numbers.update(range(lo, hi + 1))
        return numbers
    except ValueError:
        raise argparse.ArgumentTypeError("Допустимы уроки с 1 по 26, например 1,3-5,26") from None


def check_inputs(background, plans):
    if not background.is_file() or background.stat().st_size != BACKGROUND_BYTES:
        raise ValueError(f"Фон должен содержать один кадр yuv420p 1920×1080 ({BACKGROUND_BYTES} байт)")
    if not plans or any(p.number not in LESSONS or p.shadow for p in plans):
        raise ValueError("Нужны полные уроки с 1 по 26 без бонуса")
    missing = {path for plan in plans for _, path in plan.clips if not path.is_file()}
    if missing:
        example = min(missing)
        raise ValueError(f"Отсутствует WAV в кэше — {len(missing)}. Первый из них — {example}")


def check_video(mp4, length):
    info = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-of", "json", "-show_streams", str(mp4)]
    ))
    streams = info["streams"]
    video = next((s for s in streams if s["codec_type"] == "video"), {})
    audio = next((s for s in streams if s["codec_type"] == "audio"), {})
    if (video.get("codec_name") != "h264" or audio.get("codec_name") != "aac"
            or (video["width"], video["height"]) != (1920, 1080)
            or video["pix_fmt"] != "yuv420p" or video["r_frame_rate"] != "25/1"
            or audio["channels"] != 1 or int(audio["sample_rate"]) != 48000
            or abs(float(video["duration"]) - length) > 0.08
            or abs(float(audio["duration"]) - length) > 0.08):
        raise ValueError(f"Ошибка формата или длительности — {mp4.name}")


def render(number, rec, temp: Path, background: Path, fonts: Fonts):
    """Кодирует из мастер-WAV. Выходные файлы остаются во временной папке до проверки."""
    import assemble_verified as av

    ass = temp / f"lesson{number:02}.ass"
    mp4 = temp / f"Padel_ES_{number:02}.mp4"
    events = build(number, rec, ass, fonts)
    length = rec["frames"] / av.RATE
    subprocess.run([
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-filter_threads", "1", "-threads", "1",
        "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", "1920x1080", "-r", "25",
        "-i", str(background.resolve()), "-i", rec["wav"],
        "-vf", sparse(ass, length), "-t", str(length),
        "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast", "-crf", "17",
        "-g", "225", "-keyint_min", "5", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "1",
        "-movflags", "+faststart", "-metadata", "title=" + rec["title"],
        "-metadata", "artist=" + av.AUTHOR, mp4.name,
    ], cwd=temp, check=True)
    check_video(mp4, length)
    print(f"{mp4.name} — {length:.2f} с, карточек {len(events)}, "
          f"{mp4.stat().st_size / 1e6:.2f} МБ", flush=True)
    return mp4, ass, ass.with_suffix(".json")


def run(args):
    import assemble_verified as av

    # Пустое множество для av.plans означает все 27 глав, включая бонус.
    if not args.only or not args.only <= LESSONS:
        raise ValueError("Укажите номера уроков с 1 по 26")
    plans = av.plans(args.cache_dir, args.out_dir, False, args.only)
    check_inputs(args.background, plans)
    fonts = find_fonts(args.font_dir)
    print(f"Уроков в плане — {len(plans)}. Шрифт — {fonts.family}.", flush=True)
    if args.check_only:
        return

    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise ValueError(f"Не удалось найти {tool} в PATH")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out_dir, prefix="montage_") as name:
        temp = Path(name)
        # Кладём выбранную пару рядом с ASS, чтобы libass видел те же начертания, что Pillow.
        (temp / "fonts").mkdir()
        for src in (fonts.regular, fonts.bold):
            shutil.copyfile(src, temp / "fonts" / src.name)
        for plan in plans:
            # assemble_verified проверяет также черновой MP3. В видео идёт сам мастер-WAV.
            plan.path = temp / f"chapter{plan.number:02}.mp3"
            rec = av.assemble(plan, temp)
            for path in render(plan.number, rec, temp, args.background, fonts):
                path.replace(args.out_dir / path.name)
            (temp / rec["wav"]).unlink()
            plan.path.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, required=True, help="Каталог с проверенными *_trim.wav")
    parser.add_argument("--background", type=Path, required=True, help="Один кадр 1920×1080 yuv420p")
    parser.add_argument("--out-dir", type=Path, default=Path("dist_youtube"), help="Папка результата")
    parser.add_argument("--font-dir", type=Path, help="Каталог файлов шрифта Regular и Bold")
    parser.add_argument("--only", type=parse_only, default=LESSONS, help="Уроки через запятую или диапазон")
    parser.add_argument("--check-only", action="store_true", help="Проверить наличие WAV, размер фона и шрифты")
    try:
        run(parser.parse_args(argv))
    except (ValueError, FileNotFoundError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
