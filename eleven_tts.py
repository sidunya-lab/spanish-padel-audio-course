"""Bounded ElevenLabs TTS. No secrets in source or logs."""
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

MODEL = "eleven_flash_v2_5"

def voices():
    options = {role: os.getenv("ELEVENLABS_VOICE_" + role, "").strip()
               for role in ("RU", "A", "F", "M")}
    if not os.getenv("ELEVENLABS_API_KEY") or not all(
        re.fullmatch(r"[A-Za-z0-9_-]{8,64}", v) for v in options.values()
    ):
        raise RuntimeError("Set the local ElevenLabs API key and RU, A, F, M voice identifiers.")
    return options

class Speech:
    def __init__(self, max_chars):
        if not 1 <= max_chars <= 40000:
            raise ValueError("Character cap must be 1–40000")
        self.max_chars = max_chars
        self.used = 0

    def render(self, text, voice, lang, rate, out_wav):
        if lang not in {"ru", "es"} or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", voice):
            raise ValueError("Invalid voice or language")
        if not text or self.used + len(text) > self.max_chars:
            raise RuntimeError("Character cap reached; existing audio cache is preserved.")
        self.used += len(text)
        speed = max(0.7, min(1.2, 1 + int(rate.rstrip("%") or "0") / 100))
        data = json.dumps({"text": text, "model_id": MODEL, "language_code": lang,
                           "voice_settings": {"stability": 0.55, "similarity_boost": 0.75,
                                              "speed": speed}}).encode()
        req = Request("https://api.elevenlabs.io/v1/text-to-speech/" + voice
                      + "?output_format=mp3_44100_128", data=data,
                      headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"],
                               "Content-Type": "application/json", "Accept": "audio/mpeg"})
        try:
            with urlopen(req, timeout=45) as response:
                audio = response.read(8 * 1024 * 1024 + 1)
        except HTTPError as exc:
            raise RuntimeError(f"Speech generation rejected (HTTP {exc.code}); stopped.") from None
        if not 40 < len(audio) <= 8 * 1024 * 1024:
            raise RuntimeError("Unexpected audio response size")
        with tempfile.TemporaryDirectory(prefix="eleven-padel-") as tmp:
            src = Path(tmp) / "speech.mp3"
            src.write_bytes(audio)
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src),
                            "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(out_wav)],
                           check=True, capture_output=True, timeout=30)
