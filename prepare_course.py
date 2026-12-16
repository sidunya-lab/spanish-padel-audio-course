"""Подготовка 27 глав и утверждённых русских фраз без доступа к сервисам озвучки."""
import argparse
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from build_course import (COURSE_IDENT, DEFAULT_GEMINI_MODELS, DEFAULT_RU_VOICE, EDGE_ES_VOICES,
                          expand_chapter_to_segments, parse_dsl, segment_cache_key)
from scene_tts import SCENE_SIZE_DEFAULT, chunk_phrases, split_scene_by_alignment

BASE = Path(__file__).resolve().parent
PILOT = {
    'scene_r1_1': [2, 5, 7, 9],
    'scene_r1_2': [4],
    'scene_r2_1': [6, 10],
    'scene_r3_1': [5],
}


def chapters():
    paths = sorted((BASE / 'scripts_2026-11-17').glob('*.txt'))
    if len(paths) != 27:
        raise ValueError('Ожидалось 27 глав')
    return [(path, expand_chapter_to_segments(parse_dsl(path))) for path in paths]


def clip_key(s):
    if s.lang == "es":
        return segment_cache_key(s, EDGE_ES_VOICES[s.voice_key], "edge")
    return segment_cache_key(s, DEFAULT_RU_VOICE, "gemini")


class SavedTranscript:
    def __init__(self, words):
        self.words = [SimpleNamespace(word=text, start=a, end=b) for text, a, b in words]

    def transcribe(self, path, **_):
        return [SimpleNamespace(words=self.words)], None


def seed(cache, segments):
    if DEFAULT_GEMINI_MODELS != ["gemini-3.8-flash-tts"] or DEFAULT_RU_VOICE != "Charon":
        raise ValueError("Пробные записи доступны для Charon на gemini-3.8-flash-tts")
    cache.mkdir(parents=True, exist_ok=True)
    fixture = json.loads((BASE / "tests/scenes.json").read_text(encoding="utf-8"))
    lookup = {s.text: clip_key(s) for s in segments if s.lang == 'ru'}
    added = 0
    with tempfile.TemporaryDirectory(dir=cache) as td:
        for name, indices in PILOT.items():
            src = BASE / "scene_debug" / name
            phrases = json.loads(src.with_suffix(".json").read_text(encoding="utf-8"))["phrases"]
            outputs = [Path(td) / f"{name}_{n}.wav" for n in range(len(phrases))]
            model = SavedTranscript(fixture[name]["words"])
            flags = split_scene_by_alignment(src.with_suffix(".wav"), phrases, model, outputs)
            for i in indices:
                if not flags[i]:
                    raise ValueError(f"Невозможно отделить реплику {i} из {name}")
                file = cache / (lookup[phrases[i]] + "_trim.wav")
                if not file.exists():
                    outputs[i].replace(file)
                    added += 1
    return added


def pending(cache, segments, lang):
    return list(dict.fromkeys(s.text for s in segments if s.lang == lang
                              and not (cache / (clip_key(s) + "_trim.wav")).exists()))


def plan(cache, segments):
    # Записываем заставку один раз, отдельно от разных названий глав.
    lines = pending(cache, segments, "ru")
    return chunk_phrases(lines, SCENE_SIZE_DEFAULT, separate_intro=COURSE_IDENT)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache-dir", type=Path, default=BASE / "cache_wav")
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    items = chapters()
    segments = [s for _, seq in items for s in seq]
    cache = args.cache_dir
    print("Восстановлено утверждённых фраз", seed(cache, segments))
    for lang in ["ru", "es"]:
        ids = [clip_key(s) for s in segments if s.lang == lang]
        present = [key for key in ids if (cache / (key + "_trim.wav")).exists()]
        print(f"{lang}: {len(present)}/{len(ids)} реплик, {len(set(present))}/{len(set(ids))} файлов")
    scenes = plan(cache, segments)
    print(f"Осталось русских сцен для первого прохода: {len(scenes)}")
    if args.manifest:
        args.manifest.write_text(json.dumps(scenes, ensure_ascii=False, indent=2), encoding="utf-8")
