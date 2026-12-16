#!/usr/bin/env python3
"""Офлайн-монтаж v4 из готовых проверенных WAV. Нужны FFmpeg, NumPy и pyloudnorm.

python assemble_verified.py --cache-dir cache_wav --out-dir dist_audio_v4
python assemble_verified.py --cache-dir cache_wav --out-dir dist_audio_v4 --shadow-only
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import re
import subprocess
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyloudnorm as pyln

import build_course as bc
from prepare_course import clip_key

RATE = bc.SAMPLE_RATE
GUARD = round(RATE * .010)
SCRIPTS = Path(__file__).resolve().parent / "scripts_2026-11-17"
AUTHOR = "Padel Ambassador"
COURSE = bc.COURSE_TITLE
SHADOW = COURSE + " — Режим Тень"
CODEC = ["-ar", str(RATE), "-ac", "1", "-c:a", "libmp3lame",
         "-b:a", bc.MP3_BITRATE, "-id3v2_version", "3"]


@dataclass
class Plan:
    number: int
    title: str
    path: Path
    clips: list[tuple[bc.Segment, Path]]
    shadow: bool


def cache_path(cache: Path, seg: bc.Segment) -> Path:
    return cache / (clip_key(seg) + "_trim.wav")


def plans(cache: Path, out: Path, shadow: bool, only: set[int]) -> list[Plan]:
    result = []
    for script in sorted(SCRIPTS.glob("ch*.txt")):
        number = int(script.stem[2:4])
        if only and number not in only:
            continue
        ch = bc.parse_dsl(script)
        parts = [(seg, cache_path(cache, seg)) for seg in bc.expand_chapter_to_segments(ch)
                 if not shadow or (seg.lang == "es" and seg.include_in_shadowing)]
        title = f"{ch.label}. {ch.display_title}"
        stem = re.sub(r"[^\w-]+", "_", ch.display_title).strip("_")
        name = f"{number:02d}_{stem}.mp3"
        path = out / ("shadowing" if shadow else "chapters") / name
        result.append(Plan(number, title, path, parts, shadow))
    if {p.number for p in result} != (only or set(range(27))) or not all(p.clips for p in result):
        raise ValueError("Не удалось найти все запрошенные главы")
    return result


def checked_clip(path: Path, meter: pyln.Meter, target: float):
    with wave.open(str(path), "rb") as src:
        if (src.getframerate(), src.getnchannels(), src.getsampwidth()) != (RATE, 1, 2):
            raise ValueError(f"Требуется WAV PCM 16 бит, 24 кГц, моно — {path}")
        audio = np.frombuffer(src.readframes(src.getnframes()), "<i2").astype(np.float64) / 32768
        if len(audio) != src.getnframes() or len(audio) < RATE * .070:
            raise ValueError(f"Неполный или слишком короткий WAV — {path}")
    # Проверяем тишину по 5 мс. С каждой стороны оставляем до 10 мс для согласных.
    hop = RATE // 200
    frames = np.pad(audio, (0, -len(audio) % hop)).reshape(-1, hop)
    active = np.flatnonzero(np.mean(frames ** 2, axis=1) >= 10 ** (-45 / 10))
    if len(active) < 9:
        raise ValueError(f"Не обнаружено речи — {path}")
    lo, hi = int(active[0]) * hop, min(len(audio), int(active[-1] + 1) * hop)
    before, after = min(lo, GUARD), min(len(audio) - hi, GUARD)
    clip = audio[lo - before:hi + after]
    padded = np.pad(clip, (0, max(0, int(RATE * .2) - len(clip))))
    level = meter.integrated_loudness(padded)
    if not math.isfinite(level) or level < -38:
        raise ValueError(f"Недопустимая громкость {level} LUFS — {path}")
    clip *= 10 ** ((target - level) / 20)
    # Смягчаем только края, не меняем длительность и высоту голоса.
    fade = np.sin(np.linspace(0, np.pi / 2, round(RATE * .004))) ** 2
    clip[:len(fade)] *= fade
    clip[-len(fade):] *= fade[::-1]
    return clip.astype("<f4"), before, after


def mix(plan: Plan, raw: Path, timing=None):
    """Возвращает длительность в отсчётах и позиции окон ответа."""
    meter = pyln.Meter(RATE, block_size=.2)
    expected = []
    cursor = last_pause = 0
    with raw.open("wb") as dest:
        for seg, path in plan.clips:
            samples, left, right = checked_clip(path, meter, -18.5 if seg.lang == "es" else -19)
            if cursor:
                # Охранные поля диктора уже содержат часть монтажной паузы.
                silence = max(0, last_pause - left)
                dest.write(bytes(4 * silence))
                cursor += silence
            dest.write(samples.tobytes())
            if timing is not None:
                timing.append([cursor + int(left), cursor + len(samples) - int(right)])
            cursor += len(samples)
            duration = (len(samples) - left - right) / RATE
            if plan.shadow:
                pause = min(1.6, max(.75, duration * 1.05 + .3))
            elif seg.pause_after == "e":
                pause = min(1.6, max(.7, duration * 1.1 + .35))
            else:
                pause = float(seg.pause_after)
            if pause > 2.05:
                expected.append((cursor - right) / RATE)
            last_pause = max(0, round(RATE * pause) - right)
        dest.write(bytes(4 * last_pause))
        return cursor + last_pause, expected


def ffmpeg(*args) -> str:
    p = subprocess.run(["ffmpeg", "-y", "-nostdin", "-hide_banner", "-nostats",
                        "-filter_threads", "1", *map(str, args)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if p.returncode:
        raise RuntimeError(p.stderr[-1200:])
    return p.stderr


def measure(source):
    """EBU R128 и True Peak. Для MP3 измеряется уже декодированное аудио."""
    log = ffmpeg(*source, "-af", "silencedetect=noise=-42dB:d=2.05,ebur128=peak=true:framelog=verbose",
                 "-f", "null", "-")
    level = float(re.findall(r"\bI:\s+(-?[\d.]+) LUFS", log)[-1])
    peak = float(re.findall(r"Peak:\s+(-?[\d.]+) dBFS", log)[-1])
    starts = re.findall(r"silence_start: ([\d.]+)", log)
    lengths = re.findall(r"silence_duration: ([\d.]+)", log)
    return level, peak, [(float(t), float(d)) for t, d in zip(starts, lengths)]


def check_pauses(gaps, expected):
    if (len(gaps) != len(expected) or
            any(abs(t - target) > .2 or abs(d - 2.5) > .25 for (t, d), target in zip(gaps, expected))):
        raise ValueError(f"Длинные паузы {gaps}, ожидались окна по 2,5 с в {expected}")


def tags(title, shadow, track=None):
    args = ["-metadata", f"title={title}", "-metadata", f"artist={AUTHOR}",
            "-metadata", f"album={SHADOW if shadow else COURSE}"]
    if track is not None:
        args.extend(["-metadata", f"track={track}/27"])
    return args


def probe(mp3, frames):
    info = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_chapters",
        "-of", "json", str(mp3)]))
    s = info["streams"][0]
    if (s["codec_name"] != "mp3" or s["channels"] != 1 or int(s["sample_rate"]) != RATE
            or int(s["bit_rate"]) != 128000 or abs(float(s["duration"]) - frames / RATE) > .15):
        raise ValueError(f"Нарушен формат или длительность MP3 — {mp3}")
    return info.get("chapters", [])


def assemble(plan, tmp):
    raw = tmp / f"{plan.number}.f32"
    wav = tmp / f"{plan.number}.wav"
    draft = tmp / f"{plan.number}.mp3"
    timing = []
    frames, expected = mix(plan, raw, timing)
    source = ["-f", "f32le", "-ar", str(RATE), "-ac", "1", "-i", raw]
    # Два прохода с постоянным усилением. Финальный лимитер работает при 4x.
    initial, _, gaps = measure(source)
    check_pauses(gaps, expected)
    gain = bc.TARGET_LUFS - initial + .5
    ceiling = bc.TARGET_TP - .9
    for _ in range(6):
        chain = (f"volume={gain}dB,aresample={RATE * 4},"
                 f"alimiter=limit={10 ** (ceiling / 20)}:attack=4:release=65:level=0:latency=1,"
                 f"aresample={RATE},aformat=sample_fmts=s16,asplit=2[pcm][mp3]")
        ffmpeg(*source, "-filter_complex_threads", "1", "-filter_complex", chain,
               "-map", "[pcm]", "-c:a", "pcm_s16le", wav, "-map", "[mp3]", *CODEC,
               *tags(plan.title, plan.shadow, plan.number + 1), draft)
        level, peak, gaps = measure(["-i", draft])
        check_pauses(gaps, expected)
        # FFmpeg reports tenths of a dB. Compare at the same precision.
        delta = round(bc.TARGET_LUFS - level, 1)
        if abs(delta) <= .3 and peak <= bc.TARGET_TP - .2:
            break
        # Raising gain alone can leave loudness unchanged when peaks
        # repeatedly trigger the limiter. Use available headroom first.
        headroom = bc.TARGET_TP - .35 - peak
        shift = min(headroom, delta, -.2 - ceiling)
        ceiling += shift
        gain += shift + (delta - shift) * 1.5
    else:
        raise ValueError(f"{plan.title} — {level} LUFS, {peak} dBTP")
    raw.unlink()
    probe(draft, frames)
    with wave.open(str(wav), "rb") as f:
        if f.getnframes() != frames:
            raise ValueError(f"{plan.title} — изменена длина звуковой дорожки")
    draft.replace(plan.path)
    print(f"{plan.title} — {bc.format_hms(frames/RATE)}, {level} LUFS, {peak} dBTP", flush=True)
    return dict(title=plan.title, filename=plan.path.name, segments=len(plan.clips), frames=frames,
                lufs=level, peak=peak, windows=expected, wav=wav.name, segment_frames=timing)


def combine(records, tmp, out, shadow):
    metadata = [";FFMETADATA1"]
    samples = 0
    windows = []
    for r in records:
        start = round(samples * 1000 / RATE)
        r["start_ms"] = start
        windows.extend(samples / RATE + t for t in r["windows"])
        samples += r["frames"]
        end = round(samples * 1000 / RATE)
        escaped = re.sub(r"([\\;=#])", r"\\\1", r["title"])
        metadata.extend(["[CHAPTER]", "TIMEBASE=1/1000", f"START={start}", f"END={end}",
                         f"title={escaped}"])
    meta = tmp / "chapters.ffmeta"
    meta.write_text("\n".join(metadata) + "\n", encoding="utf-8")
    playlist = tmp / "concat.txt"
    playlist.write_text("".join(f"file {r['wav']}\n" for r in records), encoding="utf-8")
    draft = tmp / "all.mp3"
    # Кодируем непосредственно из мастер-WAV. Задержка кодека не накапливается.
    ffmpeg("-f", "concat", "-i", playlist, "-i", meta, "-map", "0:a", "-map_chapters", "1",
           "-map_metadata", "1", *CODEC, *tags(SHADOW if shadow else COURSE, shadow), draft)
    chapters = probe(draft, samples)
    if len(chapters) != len(records) or any(
            abs(float(c["start_time"]) * 1000 - r["start_ms"]) > 1 or
            c["tags"]["title"] != r["title"] for c, r in zip(chapters, records)):
        raise ValueError("Ошибка меток глав")
    level, peak, gaps = measure(["-i", draft])
    check_pauses(gaps, windows)
    if round(abs(level - bc.TARGET_LUFS), 1) > .4 or peak > bc.TARGET_TP:
        raise ValueError(f"Весь курс — {level} LUFS, {peak} dBTP")
    full = out / ("Padel_Shadowing.mp3" if shadow else "Padel_Spanish_Full.mp3")
    draft.replace(full)
    print(f"{full} — {bc.format_hms(samples/RATE)}, {level} LUFS, {peak} dBTP", flush=True)
    return dict(filename=full.name, frames=samples, lufs=level, peak=peak, chapters=len(chapters))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--shadow-only", action="store_true")
    parser.add_argument("--only", help="Номера через запятую, 0 — бонус")
    parser.add_argument("--jobs", type=int, default=3, choices=range(1, 9))
    parser.add_argument("--check-only", action="store_true", help="Проверить наличие файлов кэша")
    args = parser.parse_args()
    subset = set(map(int, args.only.split(","))) if args.only else set()
    items = plans(args.cache_dir, args.out_dir, args.shadow_only, subset)
    missing = {p: s for item in items for s, p in item.clips if not p.is_file()}
    if missing:
        for path, seg in list(missing.items())[:4]:
            print(path.name, seg.lang, seg.text)
        raise SystemExit(f"Отсутствует уникальных WAV — {len(missing)}")
    print(f"В кэше все фрагменты для {len(items)} глав", flush=True)
    if args.check_only:
        return
    items[0].path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out_dir, prefix="master_") as name:
        tmp = Path(name)
        with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
            results = list(pool.map(lambda item: assemble(item, tmp), items))
        mode = "shadowing" if args.shadow_only else "course"
        if subset:
            mode += "_" + "_".join(str(i) for i in sorted(subset))
        full = combine(results, tmp, args.out_dir, args.shadow_only) if not subset else None
        report = dict(sample_rate=RATE, chapters=results, combined=full)
        for r in results:
            del r["wav"]
        (args.out_dir / f"{mode}_qa.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if full:
            toc = "\n".join(f"{bc.format_hms(r['start_ms']/1000)}  {r['title']}" for r in results)
            (args.out_dir / f"{mode}_toc.txt").write_text(toc + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
