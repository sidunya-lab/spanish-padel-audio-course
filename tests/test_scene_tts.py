"""Проверка нарезки на исходных WAV. Никакой генерации или загрузки моделей."""
import json
import os
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

import build_course
import scene_tts


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = json.loads((ROOT / "tests/scenes.json").read_text(encoding="utf-8"))


def transcript(words):
    """Воспроизводим результат transcribe(word_timestamps=True), включая ошибки."""
    segment = SimpleNamespace(words=[
        SimpleNamespace(word=w, start=a, end=b) for w, a, b in words
    ])
    return Mock(transcribe=Mock(return_value=([segment], None)))


def read_pcm(path):
    with wave.open(str(path), "rb") as wav:
        fmt = wav.getframerate(), wav.getnchannels(), wav.getsampwidth()
        return fmt, wav.readframes(wav.getnframes())


class SceneTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)

    def test_saved_scenes(self):
        # Ожидаемые интервалы речи и лишних вставок размечены прослушиванием,
        # независимо от меток Whisper и исторических флагов cut_ok.
        model_dir = os.environ.get("SCENE_WHISPER_DIR")
        if model_dir:
            from faster_whisper import WhisperModel

            model_path = Path(model_dir).resolve(strict=True)
            self.assertTrue(model_path.is_dir())
            verifier = build_course.ASRVerifier(enabled=False)
            verifier.model = WhisperModel(str(model_path), device="cpu", compute_type="int8",
                                          cpu_threads=5, local_files_only=True)
            verifier.enabled = True

        total = accepted = 0
        unique, passed = set(), set()
        for name, data in FIXTURES.items():
            scene = ROOT / "scene_debug" / f"{name}.wav"
            phrases = json.loads(scene.with_suffix(".json").read_text(encoding="utf-8"))["phrases"]
            self.assertEqual(len(phrases), len(data["speech"]))
            model = verifier.model if model_dir else transcript(data["words"])
            parts = [self.tmp / f"{name}_{i}.wav" for i in range(len(phrases))]
            ok = scene_tts.split_scene_by_alignment(scene, phrases, model, parts)
            self.assertEqual(ok, [True] * len(phrases), name)
            fmt, source = read_pcm(scene)
            self.assertEqual(fmt, (24000, 1, 2))
            previous_end = 0
            for part, text, (start, end) in zip(parts, phrases, data["speech"]):
                with self.subTest(scene=name, phrase=text):
                    part_fmt, pcm = read_pcm(part)
                    self.assertEqual(part_fmt, fmt)
                    # Ищем именно выданные байты. Нельзя срезать начало/конец,
                    # захватить соседнее слово, продублировать или изменить звук.
                    offset = source.find(pcm)
                    self.assertGreaterEqual(offset, 0)
                    self.assertEqual(offset % 2, 0)
                    a, b = offset / 48000, (offset + len(pcm)) / 48000
                    self.assertGreaterEqual(a, previous_end)
                    self.assertTrue(0 <= start - a <= 0.02, (a, start))
                    self.assertTrue(0 <= b - end <= 0.02, (b, end))
                    self.assertTrue(all(b <= lo or a >= hi for lo, hi in data["extra"]))
                    previous_end = b
                    total += 1
                    unique.add(text)
                    if model_dir:
                        good, heard, _, _ = verifier.verify_ru(part, text)
                        if good:
                            accepted += 1
                            passed.add(text)
                        else:
                            print(f"Проверить {name} «{text}» → «{heard}»", flush=True)
        self.assertEqual((total, len(unique)), (40, 22))
        if model_dir:
            print(f"Границы {total}/{total}. ASR {accepted}/{total}, "
                  f"уникальных фраз с принятым дублем {len(passed)}/{len(unique)}.")

    def test_touching_and_overlapping_timestamps(self):
        regions = [(100, 400), (600, 950)]
        for start in (500, 450):
            words = [("раз", 0.1, 0.5), ("два", start / 1000, 0.95)]
            self.assertEqual(scene_tts._phrase_spans(["раз", "два"], words, regions, 1000), regions)

    def test_unrecognized_short_phrase_needs_an_unambiguous_gap(self):
        phrases = ["раз", "проверка", "три"]
        words = [("раз", 0, 0.4), ("три", 2.0, 2.5)]
        first, last = (0, 400), (2000, 2500)
        for gap in [[], [(600, 1000)], [(600, 1000), (1300, 1800)]]:
            spans = scene_tts._phrase_spans(phrases, words, [first, *gap, last], 1000)
            self.assertEqual(spans, [first, gap[0] if len(gap) == 1 else None, last])

    def test_no_pause_rejects_only_the_conflicting_pair(self):
        phrases = ["раз", "два", "три"]
        words = [("раз", 0, 0.4), ("два", 0.4, 0.9), ("три", 1.2, 1.6)]
        regions = [(0, 900), (1200, 1600)]
        self.assertEqual(scene_tts._phrase_spans(phrases, words, regions, 1000),
                         [None, None, regions[-1]])

    def test_silence_and_empty_transcript_fail_closed(self):
        self.assertEqual(scene_tts._speech_regions(np.zeros(24000), 24000), [])
        out = self.tmp / "empty.wav"
        ok = scene_tts.split_scene_by_alignment(
            ROOT / "scene_debug/scene_r3_1.wav", ["слово"], transcript([]), [out])
        self.assertEqual(ok, [False])
        self.assertFalse(out.exists())

    def test_short_asr_rejects_extra_and_missing_words(self):
        verifier = build_course.ASRVerifier(enabled=False)
        verifier.enabled = True
        for text, heard, expected in [
            ("Прилагательное", "Прилагательное free", False),
            ("Слово", "слово канче", False),
            ("Словосочетание", "слово сочетание пор ора", False),
            ("Словосочетание", "слово сочетание", True),
            ("означает в час", "означает час", False),
            ("По частям, с конца.", "Частям с конца", False),
            ("в шесть часов", "в 6 часов", True),
        ]:
            verifier.model = Mock(transcribe=Mock(return_value=([SimpleNamespace(text=heard)], None)))
            self.assertEqual(verifier.verify_ru(self.tmp / "unused.wav", text)[0], expected, heard)

    def test_only_verified_audio_reaches_cache(self):
        name = "scene_r1_2"
        wav = ROOT / "scene_debug" / f"{name}.wav"
        phrases = json.loads(wav.with_suffix(".json").read_text(encoding="utf-8"))["phrases"]
        rejected = phrases[2]

        def paths(text):
            index = phrases.index(text)
            return self.tmp / f"{index}_raw.wav", self.tmp / f"{index}_trim.wav"

        verifier = Mock(model=transcript(FIXTURES[name]["words"]))
        verifier.verify_ru.side_effect = lambda path, text: (text != rejected, text, 1, 1)
        left = scene_tts.synth_ru_scenes(
            phrases, cache_path_for=paths, synth_scene=lambda text, out: shutil.copyfile(wav, out),
            verifier=verifier, counter=Mock(used=0, budget=0), rounds=1, log=lambda msg: None,
        )
        self.assertEqual(left, [rejected])
        self.assertEqual(verifier.verify_ru.call_count, len(phrases))
        self.assertEqual(set(self.tmp.iterdir()), {paths(t)[1] for t in phrases if t != rejected})
