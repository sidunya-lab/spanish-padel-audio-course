#!/usr/bin/env python3
"""Build a private review video with captions timed from the final audio mix."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import textwrap

HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Main,Noto Sans,50,&H00FFFFFF,&H00FFFFFF,&H0016120B,&H00000000,-1,0,0,0,100,100,0,0,1,1,0,4,102,1040,0,1
Style: Indicator,Noto Sans,29,&H006BF4D5,&H006BF4D5,&H0016120B,&H00000000,-1,0,0,0,100,100,1,0,1,0,0,7,102,1040,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

def stamp(ms):
    cs=round(ms/10)
    h,rem=divmod(cs,360000)
    m,rem=divmod(rem,6000)
    s,c=divmod(rem,100)
    return f"{h}:{m:02d}:{s:02d}.{c:02d}"

def escaped(text):
    return text.replace("\\","＼").replace("{","｛").replace("}","｝").replace("\n"," ")

def assert_timing(payload):
    if payload["schema"] != 1:
        raise ValueError("Unsupported timeline version.")
    segments=payload["segments"]
    if not segments or segments[0]["start_ms"] != 0:
        raise ValueError("Timeline must start at 0.")
    for i,seg in enumerate(segments):
        if not 0 <= seg["start_ms"] < seg["speech_end_ms"] <= seg["end_ms"]:
            raise ValueError(f"Invalid timestamps at segment {i}.")
        if i and segments[i-1]["end_ms"] != seg["start_ms"]:
            raise ValueError(f"Timeline is discontinuous at segment {i}.")
        if seg["role"] in ("situation_prompt","recall_prompt") and seg["pause_after_ms"]>=1800:
            if i+1>=len(segments):
                raise ValueError("Missing answer in timeline.")
            expected_next={"situation_prompt":"situation_answer","recall_prompt":"recall_answer"}[seg["role"]]
            if segments[i+1]["role"]!=expected_next:
                raise ValueError(f"Exercise at segment {i} has no answer immediately afterward.")
    if abs(segments[-1]["end_ms"]-payload["audio_duration_ms"])>100:
        raise ValueError("Timeline duration differs from final mix.")

def write_ass(payload,path):
    assert_timing(payload)
    events=[]
    for seg in payload["segments"]:
        start,end=map(stamp,(seg["start_ms"],seg["end_ms"]))
        if start==end:
            continue
        body=textwrap.wrap(re.sub(r"\s+"," ",seg["text"]).strip(), width=28,
                           break_long_words=False,break_on_hyphens=False)
        if not body:
            continue
        # Size by measured line count; preserve the open left area of the course plate.
        size=50 if len(body)<=5 else 43 if len(body)<=7 else 37
        line="\\N".join(map(escaped,body))
        prompt={"situation_prompt":"ТВОЙ ОТВЕТ","recall_prompt":"ВСПОМНИ",
                "drill_chunk":"ПОВТОРИ ПО ЧАСТЯМ","phrase_slow":"МЕДЛЕННЕЕ"}.get(seg["role"])
        if not prompt:
            prompt="ESPAÑOL" if seg["language"]=="es" else "РУССКИЙ"
        events.append(f"Dialogue: 0,{start},{end},Indicator,,0,0,0,,{{\\pos(102,205)}}{prompt}")
        events.append(f"Dialogue: 0,{start},{end},Main,,0,0,0,,{{\\pos(102,530)\\fs{size}}}{line}")
    path.write_text(HEADER+"\n".join(events)+"\n",encoding="utf-8")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--timing",type=Path,required=True)
    parser.add_argument("--audio",type=Path,required=True)
    parser.add_argument("--plate",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    payload=json.loads(args.timing.read_text(encoding="utf-8"))
    actual=float(subprocess.check_output(["ffprobe","-v","error","-show_entries",
        "format=duration","-of","default=nk=1:nw=1",str(args.audio.resolve())],text=True))
    if args.audio.name != payload["audio"] or abs(actual*1000-payload["audio_duration_ms"])>100:
        raise ValueError("The audio file does not match the timing manifest.")
    with tempfile.TemporaryDirectory(prefix="padel-video-") as td:
        write_ass(payload,Path(td)/"captions.ass")
        subprocess.run(["ffmpeg","-hide_banner","-loglevel","error","-n","-loop","1","-framerate","25",
            "-i",str(args.plate.resolve()),"-i",str(args.audio.resolve()),"-filter_threads","1",
            "-vf","scale=1920:1080,setsar=1,ass=captions.ass","-map","0:v:0","-map","1:a:0",
            "-c:v","libx264","-preset","veryfast","-crf","19","-pix_fmt","yuv420p","-threads","4",
            "-c:a","aac","-b:a","192k","-movflags","+faststart","-t",f"{actual:.3f}",str(args.output.resolve())],
            cwd=td,env={**os.environ,"XDG_CACHE_HOME":td},check=True)
if __name__=="__main__":
    main()
