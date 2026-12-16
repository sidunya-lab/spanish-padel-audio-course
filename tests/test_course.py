import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import build_course
from prepare_course import chapters, clip_key, plan, seed


class CourseTests(unittest.TestCase):
    def test_russian_cache_stops_after_one_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            scripts = base / "scripts_2026-11-17"
            scripts.mkdir()
            chapter = chapters()[1][0]
            (scripts / chapter.name).write_bytes(chapter.read_bytes())
            args = build_course.build_arg_parser().parse_args([
                "--project-dir", tmp, "--out-dir", str(base / "out"), "--ru-cache-only"])
            with (patch.dict("os.environ", {"GEMINI_API_KEY": "offline-test"}),
                  patch.object(build_course, "ASRVerifier"),
                  patch.object(build_course, "synth_gemini_tts") as gemini,
                  patch.object(build_course, "synth_edge_tts") as edge,
                  patch.object(build_course, "copy_to_cloud_folders") as upload,
                  patch("scene_tts.synth_ru_scenes") as record):
                record.return_value = ["failed"]
                with self.assertRaises(SystemExit) as stop:
                    build_course.run_pipeline(args)
                self.assertEqual(stop.exception.code, 4)
                record.assert_called_once()
                self.assertEqual(record.call_args.kwargs["separate_intro"], build_course.COURSE_IDENT)
                self.assertEqual(record.call_args.kwargs["rounds"], 1)
                record.return_value = []
                build_course.run_pipeline(args)
                gemini.assert_not_called()
                edge.assert_not_called()
                upload.assert_not_called()

    def test_recording_plan(self):
        items = chapters()
        self.assertEqual(len(items), 27)
        segments = []
        for path, seq in items:
            with self.subTest(chapter=path.stem):
                self.assertEqual((seq[0].lang, seq[0].text, seq[0].pause_after), ('es', '¡Hola, amigos!', 0.3))
                self.assertEqual((seq[1].lang, seq[1].text), ('ru', 'Испанский для падела. Сделано для Падел Амбассадора.'))
                self.assertEqual(sum(s.text == build_course.COURSE_IDENT for s in seq), 1)
                self.assertTrue(seq[2].text.startswith(('Глава ', 'Бонусная глава.')))
                self.assertFalse(any('Создано для' in s.text for s in seq))
            segments.extend(seq)
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            self.assertEqual(seed(cache, segments), 8)
            self.assertEqual(seed(cache, segments), 0)
            self.assertEqual(sum((cache / (clip_key(s) + '_trim.wav')).exists() for s in segments), 230)
            for file in cache.glob('*.wav'):
                with wave.open(str(file)) as wav:
                    self.assertEqual((wav.getnchannels(), wav.getframerate(), wav.getsampwidth()), (1, 24000, 2))
                    self.assertGreater(wav.getnframes(), 3600)
            scenes = plan(cache, segments)
            self.assertEqual(scenes[0], [build_course.COURSE_IDENT])
            phrases = [line for scene in scenes for line in scene]
            self.assertEqual(len(set(phrases)), len(phrases))
            self.assertLessEqual(len(scenes), 90)
