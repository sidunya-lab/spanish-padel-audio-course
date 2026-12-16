"""Регрессии монтажа без обращения к синтезаторам, FFmpeg или приватным файлам."""

import argparse
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import build_course as bc
from youtube import lesson, render
from youtube.accel import sparse


class VideoTests(unittest.TestCase):
    def test_selection(self):
        self.assertEqual(render.parse_only("01,3-5,5,26"), {1, 3, 4, 5, 26})
        for value in ["0", "0-1", "26,27", "12-10", "1,", "", "бонус"]:
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                render.parse_only(value)
        with patch.object(render, "run") as run:
            render.main(["--cache-dir", "release_cache", "--background", "bg.yuv"])
            self.assertEqual(run.call_args.args[0].only, set(range(1, 27)))

    def test_check_only(self):
        av = Mock()
        plan = SimpleNamespace(number=1, shadow=False, clips=[(None, Path("1_trim.wav"))])
        av.plans.return_value = [plan]
        argv = ["--cache-dir", "release_cache", "--background", "bg.yuv", "--only", "1", "--check-only"]
        with (patch.dict(sys.modules, {"assemble_verified": av}),
              patch.object(Path, "is_file", return_value=True),
              patch.object(Path, "stat", return_value=SimpleNamespace(st_size=3110400)),
              patch.object(render, "find_fonts", return_value=SimpleNamespace(family="Inter")),
              patch.object(render, "render") as encode, patch("builtins.print")):
            render.main(argv)
            av.plans.assert_called_once_with(Path("release_cache"), Path("dist_youtube"), False, {1})
            av.assemble.assert_not_called()
            encode.assert_not_called()
            with self.assertRaisesRegex(ValueError, "без бонуса"):
                plan.number = 0
                render.check_inputs(Path("bg.yuv"), [plan])

    def test_missing_sources(self):
        bg = Mock()
        bg.stat.return_value.st_size = 1920 * 1080
        with self.assertRaisesRegex(ValueError, "кадр"):
            render.check_inputs(bg, [])
        bg.stat.return_value.st_size = 3110400
        clip = Mock()
        clip.is_file.return_value = False
        plan = SimpleNamespace(number=1, shadow=False, clips=[(None, clip)])
        with self.assertRaisesRegex(ValueError, "WAV"):
            render.check_inputs(bg, [plan])

    def test_translations_and_timing(self):
        self.assertEqual(set(lesson.CARDS), {f"{i:02}" for i in range(1, 27)})
        for number in range(1, 27):
            with self.subTest(number=number):
                key = f"{number:02}"
                ch = bc.parse_dsl(lesson.HERE.parent / "scripts_2026-11-17" / f"ch{key}.txt")
                seq = bc.expand_chapter_to_segments(ch)
                # Условные интервалы. Первую карточку показываем уже с нулевой секунды.
                frames = [[i * bc.SAMPLE_RATE + 120, (i + 1) * bc.SAMPLE_RATE]
                          for i in range(len(seq))]
                cards = lesson.slides(ch, seq, frames, len(seq), lesson.CARDS[key])
                self.assertEqual(cards[0][0], 0)
                self.assertEqual(cards[-1][1], len(seq))
                self.assertTrue(all(a < b for a, b, *_ in cards))
                self.assertTrue(all(a[1] == b[0] for a, b in zip(cards, cards[1:])))
                answers = [c for c in cards if c[2] == "ПРОВЕРЬ СЕБЯ"]
                self.assertTrue(answers)
                self.assertTrue(all(c[4] for c in answers))
                for i, seg in enumerate(seq):
                    if seg.role_tag == "dialog":
                        start = frames[i][0] / bc.SAMPLE_RATE
                        card = next(c for c in cards if c[0] <= start < c[1])
                        self.assertEqual(card[3:5], (seg.text, lesson.CARDS[key][seg.text]))

    def test_filter(self):
        src = Mock()
        src.name = "lesson01.ass"
        src.read_text.return_value = r"Dialogue: 3,0:00:01.01,0:00:02.02,Main,,0,0,0,,{\fad(105,0)}"
        expr = sparse(src, 3.0)
        # Для плавного появления с 1,01 с нужны кадры 26, 27, 28 и 29.
        self.assertIn("loop=loop=7:size=1", expr)
        self.assertIn("ass=lesson01.ass:fontsdir=fonts,fps=25", expr)

    def test_streams(self):
        video = dict(codec_type="video", codec_name="h264", width=1920, height=1080,
                     pix_fmt="yuv420p", r_frame_rate="25/1", avg_frame_rate="36730/1469",
                     duration="293.80")
        audio = dict(codec_type="audio", codec_name="aac", channels=1, sample_rate="48000",
                     duration="293.82")
        with patch.object(render.subprocess, "check_output") as probe:
            probe.return_value = json.dumps({"streams": [video, audio]})
            render.check_video(Path("test.mp4"), 293.82)
            with self.assertRaises(ValueError):
                render.check_video(Path("test.mp4"), 292.00)
