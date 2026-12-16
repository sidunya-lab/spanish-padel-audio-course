"""One HTTP attempt per selected Charon scene. Only raw audio and token counts leave the job."""
import base64
import hashlib
import http.client
import json
import os
import sys
import time
import wave
from pathlib import Path

MODEL = 'gemini-3.8-flash-tts'
MANIFEST = '84519fd266816a4d3fcfeb6bd911c9e800934961e477ed894cc8656fa6ac4655'
HOST = "generativelanguage.googleapis.com"


def run(first, end):
    plan = Path('cache_wav/scenes.json').read_bytes()
    if hashlib.sha256(plan).hexdigest() != MANIFEST:
        raise SystemExit('Plan mismatch')
    scenes = json.loads(plan)
    if len(scenes) != 88:
        raise SystemExit('Unexpected manifest length')
    # Take 88. Check phonetic spellings in one recording, retaining only the
    # clearest reading for the shared ident. Editorial text is unchanged.
    scenes.append([
        'Испанский для па́-дела. Сделано для Па́-дел Амбассадо́ра.',
        'Испанский для па́дэ́ла. Сделано для Па́дэ́л Амбассадо́ра.',
        'Испанский для Падела. Сделано для Padel Ambassador’а.',
        'Испанский для па́-дэ-ла. Сделано для Па́-дэл Амбассадора.',
        'Испанский для па́дела. Сделано для Па́дел Амбассадора.',
        'Испанский для па-дэла. Сделано для Па-дэл Амбассадора.',
    ])
    if not 0 <= first < end <= len(scenes) or end - first > 10:
        raise SystemExit('Invalid range')
    key = os.environ.pop('GEMINI_API_KEY', '').strip()
    if not key:
        raise SystemExit('Missing key')
    out = Path('take')
    out.mkdir(exist_ok=False)
    for i in range(first,end):
        prompt = '\n\n'.join(scenes[i])
        # Pronunciation for the shared ident. Display the original spelling.
        if i == 0:
            prompt = 'Испанский для па́дэла.\n\nСделано для Па́дэл Амбассадо́ра.'
        if i >= 88:
            prompt = '\n<long pause>\n'.join(scenes[i])
        if len(prompt.encode()) > 4000:
            raise SystemExit('Text too long')
        body = json.dumps({"contents":[{"parts":[{"text":prompt}]}],
            "generationConfig":{"responseModalities":["AUDIO"],"maxOutputTokens":4096,
            "speechConfig":{"voiceConfig":{"prebuiltVoiceConfig":{"voiceName":"Charon"}}}}}).encode()
        print("Request",i,flush=True)
        start = time.monotonic()
        conn = http.client.HTTPSConnection(HOST,timeout=200)
        try:
            conn.request('POST', '/v1beta/models/'+MODEL+':generateContent',body,
                         {'x-goog-api-key':key,'Content-Type':'application/json'})
            resp = conn.getresponse()
            data = json.loads(resp.read())
        except Exception as exc:
            raise SystemExit(type(exc).__name__) from None
        finally:
            conn.close()
        if resp.status != 200:
            err = data.get('error',{})
            msg = err.get('message','').lower()
            tags = ['api key not valid', 'api key expired','leaked','user location','billing',
                    'disabled','permission','quota','per_day','per_minute','maxoutputtokens',
                    'not supported','not found','invalid authentication','not enabled','blocked',
                    'api key was reported', 'callers with unregistered identity']
            print('HTTP',resp.status, [t for t in tags if t in msg],flush=True)
            for item in err.get('details',[]):
                reason = item.get('reason','')
                if reason and reason.replace('_','').isalpha() and reason.isupper():
                    print(reason[:70],flush=True)
            raise SystemExit(2)
        candidate = data.get('candidates', [{}])[0]
        inline = next((x['inlineData'] for x in candidate.get('content',{}).get('parts',[]) if 'inlineData' in x),None)
        if not inline:
            raise SystemExit('No voice in response')
        raw = base64.b64decode(inline['data'],validate=True)
        dst = out / f'{i:03d}.wav'
        if raw[:4] == b'RIFF':
            dst.write_bytes(raw)
        else:
            mime = inline.get('mimeType','').lower()
            if 'audio/' not in mime or '24000' not in mime or len(raw)%2:
                raise SystemExit('Unexpected PCM encoding')
            with wave.open(str(dst),'wb') as w:
                w.setparams((1,2,24000,0,'NONE','not compressed'))
                w.writeframes(raw)
        with wave.open(str(dst),'rb') as w:
            if (w.getnchannels(),w.getsampwidth(),w.getframerate()) != (1,2,24000):
                raise SystemExit('Unexpected WAV format')
            duration = w.getnframes()/24000
        meta = data.get('usageMetadata',{})
        report = {k:int(meta.get(k,0)) for k in ['promptTokenCount','candidatesTokenCount','totalTokenCount']}
        report['seconds'] = round(duration,3)
        report['complete'] = candidate.get('finishReason','STOP') == 'STOP'
        dst.with_suffix('.json').write_text(json.dumps(report))
        print("Received", i, report,flush=True)
        if not report['complete'] or duration < 0.25 or duration > 170 or report['totalTokenCount'] > 8192:
            raise SystemExit('Check scene before continuing')
        if i+1 < end:
            time.sleep(max(0,7-time.monotonic()+start))


if __name__ == '__main__':
    run(int(sys.argv[1]),int(sys.argv[2]))
