"""Offline regressions for mastering and named chapter markers."""
import shutil
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path


import build_course as bc
from prepare_course import chapters, clip_key, seed


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "requires FFmpeg and FFprobe")
class AssemblyTests(unittest.TestCase):
    def test_audio_path(self):
        import assemble_verified as av
        from record_spanish import render_pcm
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            segments = [s for _, seq in chapters() for s in seq]
            seed(folder, segments)
            # A short recording with high peaks previously missed the LUFS target.
            line = next(s for s in segments if s.role_tag == "dialog_intro")
            sample = folder / (clip_key(line) + "_trim.wav")
            raw = subprocess.check_output(["ffmpeg", "-loglevel", "error", "-i", str(sample),
                                           "-f", "mp3", "-"])
            clip = folder / "roundtrip.wav"
            render_pcm(raw, clip)
            with wave.open(str(clip)) as source:
                self.assertEqual((source.getnchannels(), source.getframerate(), source.getsampwidth()),
                                 (1, bc.SAMPLE_RATE, 2))
            items = av.plans(folder, folder, False, set())
            self.assertEqual([i.number for i in items], list(range(27)))
            items[0].path.parent.mkdir()
            records = []
            for item in items[:2]:
                intro = item.clips[:3]
                task = next(x for x in item.clips if x[0].pause_after == 2.5)
                item.clips = [(s, clip) for s, _ in [*intro, task, intro[0]]]
                result = av.assemble(item, folder)
                self.assertEqual(len(result["windows"]), 1)
                records.append(result)
            full = av.combine(records, folder, folder, False)
            self.assertEqual(full["chapters"], 2)
            self.assertEqual(full["frames"], sum(r["frames"] for r in records))
            self.assertLessEqual(full["peak"], bc.TARGET_TP)
            self.assertLessEqual(round(abs(full["lufs"] - bc.TARGET_LUFS), 1), .4)

    def test_pauses_and_silence(self):
        import assemble_verified as av
        av.check_pauses([(4.03, 2.49)], [4])
        for gaps in ([], [(4, 3.1)], [(6, 2.5)], [(4, 2.5), (18, 2.5)]):
            with self.assertRaises(ValueError):
                av.check_pauses(gaps, [4])
        with tempfile.TemporaryDirectory() as work:
            silent = Path(work) / "silent.wav"
            bc.write_silence_wav(silent, 1)
            with self.assertRaisesRegex(ValueError, "Не обнаружено речи"):
                av.checked_clip(silent, None, -19)
