"""Карточки урока. Момент смены текста определяется положением реплики в мастер-WAV."""

from __future__ import annotations

import functools
import json
import re
from dataclasses import dataclass
from pathlib import Path

import build_course as bc

HERE = Path(__file__).resolve().parent
CARDS = json.loads((HERE / "translation_cards.json").read_text(encoding="utf-8"))
LESSONS = frozenset(range(1, 27))
FG = "FAFAF7"
ACCENT = "D5FF47"
MUTED = "C8D6E7"
BLUE = "091B31"
HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,Inter,70,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


@dataclass(frozen=True)
class Fonts:
    regular: Path
    bold: Path
    family: str

    @functools.lru_cache(maxsize=128)
    def load(self, size, bold):
        from PIL import ImageFont
        return ImageFont.truetype(str(self.bold if bold else self.regular), size)


def find_fonts(directory: Path | None = None) -> Fonts:
    """В первую очередь используем исходную пару Inter. Pillow умеет искать системные файлы."""
    from PIL import ImageFont

    pairs = (
        ("Inter_400Regular.ttf", "Inter_700Bold.ttf"),
        ("Inter-Regular.ttf", "Inter-Bold.ttf"),
        ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"),
        ("LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf"),
        ("arial.ttf", "arialbd.ttf"),
    )
    for regular, bold in pairs:
        if directory is not None and not all((directory / x).is_file() for x in (regular, bold)):
            continue
        try:
            a, b = (ImageFont.truetype(str(directory / x) if directory else x, 32)
                    for x in (regular, bold))
        except OSError:
            continue
        if a.getname()[0] == b.getname()[0]:
            return Fonts(Path(a.path).resolve(), Path(b.path).resolve(), a.getname()[0])
    raise ValueError("Нужна пара шрифтов Regular и Bold. Укажите каталог с Inter через --font-dir.")


def ts(seconds):
    h, t = divmod(max(0, round(seconds * 100)), 360000)
    m, t = divmod(t, 6000)
    return f"{h}:{m:02d}:{t // 100:02d}.{t % 100:02d}"


def shade(hexstr):
    return "&H" + hexstr[4:6] + hexstr[2:4] + hexstr[0:2] + "&"


def lines(txt, font, width=977):
    sentences = re.split(r"(?<=[.!?])\s+", txt)
    if (len(sentences) == 2 and font.getlength(txt) > width and
            all(font.getlength(part) < width for part in sentences)):
        return sentences
    result = []
    for word in txt.split():
        if font.getlength(word) > width:
            return None
        if not result or font.getlength(result[-1] + " " + word) > width:
            result.append(word)
        else:
            result[-1] += " " + word
    # Избегаем висячего короткого слова на последней строке.
    if len(result) > 1 and len(result[-1]) < 7 and len(result[-2].split()) > 2:
        last = result[-2].rsplit(" ", 1)
        if font.getlength(last[1] + " " + result[-1]) <= width:
            result[-2] = last[0]
            result[-1] = last[1] + " " + result[-1]
    return result


def fit(fonts, txt, pt, bold, maxlines):
    for size in range(pt, 31, -2):
        rows = lines(txt, fonts.load(size, bold))
        if rows is not None and len(rows) <= maxlines:
            return size, rows
    raise ValueError(f"Текст не помещается на карточке — {txt}")


def clean(text):
    return text.replace("{", "").replace("}", "").strip(" ,").replace("Глава ", "Урок ")


def slides(ch, seq, frames, full, dic):
    """Собирает интервалы и содержимое карточек без рисования и кодирования видео."""
    if len(seq) != len(frames):
        raise ValueError("Число реплик не совпадает с числом интервалов в мастер-WAV")
    cues = []

    def put(t, tag, main, sub="", style="normal"):
        data = (tag, clean(main), clean(sub), style)
        if not cues or cues[-1][1] != data:
            cues.append((t, data))

    pi = 0
    for i, seg in enumerate(seq):
        tag = seg.role_tag
        t = 0 if i == 0 else frames[i][0] / bc.SAMPLE_RATE
        first = i == 0 or seq[i - 1].role_tag != tag
        if tag == "intro":
            put(t, "ИСПАНСКИЙ ДЛЯ ПАДЕЛА", ch.display_title, style="title")
        elif tag == "goal":
            goal = re.sub(r"^Цель главы[.:] *", "", ch.goal)
            if not re.search(r"[a-zA-Z]", ch.goal):
                goal = goal.capitalize()
            put(t, "ЦЕЛЬ УРОКА", goal, style="prompt")
        elif tag == "dialog_intro":
            put(t, "ДИАЛОГ", "Послушай разговор")
        elif tag == "dialog":
            put(t, "ДИАЛОГ", seg.text, dic[seg.text])
        elif tag == "logic":
            if seg.lang == "es":
                put(t, "СЛОВА И ОБОРОТЫ", seg.text, dic[seg.text])
            elif first:
                put(t, "РАЗБОР", "Как это работает")
            elif seq[i - 1].pause_after == 0.55 and len(seg.text) > 50:
                sentence = len(seg.text) < 146 and seg.text.endswith((".", "?", "!"))
                put(t, "РАЗБОР", seg.text if sentence else "Слова в контексте", style="prompt")
        elif tag == "phrase_lead" and first:
            pi += 1
            item = ch.phrases[pi - 1]
            unit = f"ФРАЗА {pi:02d}  /  {len(ch.phrases):02d}"
            put(t, unit, dic[item.es], style="prompt")
        elif tag == "phrase_note" and seg.lang == "es":
            put(t, "СЛОВА И ОБОРОТЫ", seg.text, dic[seg.text])
        elif tag == "phrase_model":
            put(t, unit, seg.text, dic[seg.text])
        elif tag == "drill_prompt":
            put(t, "ПОВТОРИ ПО ЧАСТЯМ", item.es, dic[item.es])
        elif tag == "drill_chunk":
            put(t, "ПОВТОРИ ПО ЧАСТЯМ", seg.text, item.es, "drill")
        elif tag in ("phrase_slow", "phrase_final"):
            label = "ПОВТОРИ МЕДЛЕННО" if tag == "phrase_slow" else "В ОБЫЧНОМ ТЕМПЕ"
            put(t, label, seg.text, dic[seg.text])
        elif tag == "recall_prompt":
            put(t, "ВСПОМНИ ФРАЗУ", dic[seq[i + 1].text], style="prompt")
        elif tag in ("recall_answer", "situation_answer"):
            put(t, "ПРОВЕРЬ СЕБЯ", seg.text, dic[seg.text])
        elif tag == "situation_prompt" and first:
            k = next(j for j in range(i + 1, len(seq)) if seq[j].role_tag == "situation_answer")
            put(t, "ТВОЯ ОЧЕРЕДЬ", " ".join(x.text for x in seq[i:k]), style="prompt")
        elif tag == "live_intro":
            put(t, "ЖИВАЯ РЕЧЬ", "Послушай в обычном темпе")
        elif tag == "live_es":
            put(t, "ЖИВАЯ РЕЧЬ", seg.text, dic[seg.text])
        elif tag == "ending":
            if seg.lang == "es":
                put(t, "НА ЗАМЕТКУ", seg.text, dic[seg.text])
            elif first:
                put(t, "ИСПАНСКИЙ ДЛЯ ПАДЕЛА", "¡Hasta pronto!", "До скорой встречи!")
    if pi != len(ch.phrases):
        raise ValueError("Число изученных фраз не совпадает со сценарием")
    return [(a, cues[i + 1][0] if i + 1 < len(cues) else full, *group)
            for i, (a, group) in enumerate(cues)]


def build(number, rec, dest: Path, fonts: Fonts):
    """Записывает файл субтитров ASS и список карточек с таймкодами."""
    if number not in LESSONS:
        raise ValueError("Допустимы только уроки с 1 по 26")
    ch = bc.parse_dsl(HERE.parent / "scripts_2026-11-17" / f"ch{number:02}.txt")
    seq = bc.expand_chapter_to_segments(ch)
    frames = rec["segment_frames"]
    total = rec["frames"] / bc.SAMPLE_RATE
    events = slides(ch, seq, frames, total, CARDS[f"{number:02}"])
    out = [HEAD.replace("Main,Inter,", f"Main,{fonts.family},")]

    def line(a, b, data, z=3):
        if ts(a) != ts(b):
            out.append(f"Dialogue: {z},{ts(a)},{ts(b)},Main,,0,0,0,," + data + "\n")

    def text(a, b, x, y, pt, value, color=FG, bold=1, space=0, extra=""):
        spec = (rf"\an7\pos({x},{y})\b{bold}\fs{round(pt * 1.21)}"
                rf"\c{shade(color)}\fsp{space}" + extra)
        line(a, b, "{" + spec + "}" + value)

    def path(a, b, x, y, d, color):
        line(a, b, "{" + rf"\an7\pos({x},{y})\c{shade(color)}\p1" + "}" + d, 1)

    def rect(a, b, x, y, w, h, color):
        path(a, b, x, y, f"m 0 0 l {w} 0 {w} {h} 0 {h} 0 0", color)

    def block(a, b, x, y, pt, rows, color, bold, fx):
        for idx, row in enumerate(rows):
            text(a, b, x, y + round(idx * pt * 1.17), pt, row, color, bold, 0, fx)

    for x in (108, 129, 150):
        path(0, total, x, 90, "m 0 36 l 13 0 26 0 13 36 0 36", ACCENT)
    text(0, total, 202, 90, 28, "PADEL AMBASSADOR", FG, 1, 3)
    rect(0, total, 1555, 75, 253, 65, BLUE)
    text(0, total, 1580, 92, 26, f"УРОК {number:02d}  /  26", FG, 1, 2)
    text(0, total, 110, 931, 27, "ИСПАНСКИЙ ДЛЯ ПАДЕЛА", FG, 1, 3)
    rect(0, total, 110, 993, 1698, 5, "566778")

    for a, b, tag, main, sub, style in events:
        fx = rf"\fad({min(105, round((b - a) * 140))},0)" if a else ""
        if style == "title":
            tag = "ПЕРВЫЙ УРОК" if number == 1 else f"УРОК {number:02d}"
            fs, ma = fit(fonts, main, 94, True, 4)
        elif style == "prompt":
            fs, ma = fit(fonts, main, 72, True, 5)
        else:
            fs, ma = fit(fonts, main, 103, True, 3 if len(main) < 100 else 5)
        rs, su = fit(fonts, sub, 55, False, 3 if len(sub) < 100 else 4)

        def height():
            return round(fs * 1.17 * len(ma)) + (35 + round(rs * 1.17 * len(su)) if sub else 0)

        while height() > 560:
            if fs > rs * 1.5 and fs > 36:
                fs -= 2
                ma = lines(main, fonts.load(fs, True))
            else:
                rs -= 2
                su = lines(sub, fonts.load(rs, False))
            if rs < 30 or ma is None or su is None:
                raise ValueError(f"Слишком высокая карточка урока {number} — {main} / {sub}")

        top = round(522 - (height() + 75) / 2)
        rect(a, b, 112, top + 15, 44, 6, ACCENT)
        text(a, b, 181, top - 1, 30, tag, ACCENT, 1, 3)
        block(a, b, 108, top + 74, fs, ma, FG, 1, fx)
        if sub:
            color = ACCENT if style != "drill" else MUTED
            block(a, b, 110, top + 105 + round(fs * 1.17 * len(ma)), rs, su, color, 0, fx)
        rect(a, b, 110, 993, max(5, round(1698 * b / total)), 5, ACCENT)

    # Показываем индикатор ожидания в окнах самостоятельного ответа.
    for i, seg in enumerate(seq[:-1]):
        if seg.pause_after not in (1.8, 2.5):
            continue
        a = frames[i][1] / bc.SAMPLE_RATE
        b = frames[i + 1][0] / bc.SAMPLE_RATE
        for k in range(12):
            rect(a + k * (b - a) / 12, b, 112 + 32 * k, 870, 24, 8, ACCENT)
    dest.write_text("".join(out), encoding="utf-8")
    dest.with_suffix(".json").write_text(json.dumps(events, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
    return events
