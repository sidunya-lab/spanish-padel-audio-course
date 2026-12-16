"""Prepare the es-ES cache independently of the Russian speech service."""
from __future__ import annotations

import argparse
import asyncio
import io
import tempfile
import wave
from pathlib import Path

import edge_tts
import numpy as np

from build_course import EDGE_ES_VOICES, EDGE_PITCH, SAMPLE_RATE
from prepare_course import BASE, chapters, clip_key


def render_pcm(data: bytes, path: Path) -> None:
    import av
    resample = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    with av.open(io.BytesIO(data), format="mp3") as src:
        blocks = [f.to_ndarray().ravel() for a in src.decode(audio=0)
                  for f in resample.resample(a)]
        blocks.extend(f.to_ndarray().ravel() for f in resample.resample(None))
    pcm = np.concatenate(blocks)
    hop = SAMPLE_RATE // 200
    frames = np.pad(pcm.astype(np.float32), (0, -len(pcm) % hop)).reshape(-1, hop)
    active = np.flatnonzero((frames ** 2).mean(axis=1) >= (32768 * 10 ** (-45 / 20)) ** 2)
    if len(active) < 9 or np.max(np.abs(frames)) < 500:
        raise ValueError("empty or silent speech")
    a = max(0, (active[0] - 2) * hop)
    b = min(len(pcm), (active[-1] + 3) * hop)
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, SAMPLE_RATE, 0, 'NONE', 'not compressed'))
        out.writeframes(pcm[a:b].astype('<i2').tobytes())


async def main(cache: Path, concurrency: int) -> None:
    cache.mkdir(exist_ok=True, parents=True)
    segments = [s for _, seq in chapters() for s in seq if s.lang == "es"]
    segments.sort(key=lambda s: not s.include_in_shadowing)
    needed = {clip_key(s): s for s in segments}
    waiting = [(key, s) for key, s in needed.items() if not (cache / f"{key}_trim.wav").exists()]
    print("Total", len(needed), "missing", len(waiting), flush=True)
    sem = asyncio.Semaphore(concurrency)
    done = len(needed) - len(waiting)
    failed = []

    async def record(key, segment):
        nonlocal done
        for attempt in range(4):
            try:
                async with sem:
                    voice = EDGE_ES_VOICES[segment.voice_key]
                    request = edge_tts.Communicate(segment.text, voice=voice, rate=segment.rate,
                                                   pitch=EDGE_PITCH[segment.voice_key])
                    async def collect():
                        return b"".join([m["data"] async for m in request.stream() if m["type"] == "audio"])
                    data = await asyncio.wait_for(collect(), 45)
                    with tempfile.TemporaryDirectory(dir=cache) as tmp:
                        out = Path(tmp) / "clip.wav"
                        await asyncio.to_thread(render_pcm, data, out)
                        out.replace(cache / f"{key}_trim.wav")
                    done += 1
                    if done <= 3 or done % 25 == 0:
                        print(f"ready {done}/{len(needed)}", flush=True)
                    return
            except Exception as exc:
                print("Failed", key, type(exc).__name__, getattr(exc, 'status', ''), "attempt", attempt+1, flush=True)
                if attempt < 3:
                    await asyncio.sleep(5 * 2**attempt)
        failed.append(key)

    await asyncio.gather(*(record(*item) for item in waiting))
    print("Finished", done, "missing", len(failed), flush=True)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache-dir", type=Path, default=BASE / "cache_wav")
    ap.add_argument("--jobs", type=int, choices=range(1,9), default=4)
    args = ap.parse_args()
    asyncio.run(main(args.cache_dir, args.jobs))
