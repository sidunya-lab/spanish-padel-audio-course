"""Fixed, bounded production batches on the same Gemini TTS model. No automatic POST retries."""
import base64, hashlib, http.client, json, os, re, sys, time, wave
from pathlib import Path
MODEL = 'gemini-3.8-flash-tts'
MANIFEST = '84519fd266816a4d3fcfeb6bd911c9e800934961e477ed894cc8656fa6ac4655'
HOST = "generativelanguage.googleapis.com"
def api(method, resource, key, body=None):
    conn = http.client.HTTPSConnection(HOST,timeout=250)
    try:
        conn.request(method, '/v1beta/'+resource, json.dumps(body).encode() if body else None,
                     {'x-goog-api-key':key,'Content-Type':'application/json'})
        resp=conn.getresponse()
        data=json.loads(resp.read())
    except Exception as exc:
        raise RuntimeError(type(exc).__name__) from None
    finally:
        conn.close()
    if resp.status!=200:
        error=data.get('error',{})
        summary=error.get('message','').lower()
        flags=[w for w in ('quota','billing','per_day','limit','unknown name','input_config','batch',
            'requests','unrecognized','not supported','unsupported','not found','invalid','inline','output','audio',
            'maxoutputtokens','permission','size','enabled','too many','resource exhausted') if w in summary]
        raise RuntimeError('HTTP '+str(resp.status)+' '+repr(flags))
    return data

def write(i,data):
    c=data.get('candidates',[{}])[0]
    inline=next((v['inlineData'] for v in c.get('content',{}).get('parts',[]) if 'inlineData' in v),None)
    if not inline or c.get('finishReason','STOP')!='STOP': raise ValueError('Missing voice data')
    raw=base64.b64decode(inline['data'],validate=True)
    path=Path('take')/f'{i:03d}.wav'
    if raw.startswith(b'RIFF'):
        path.write_bytes(raw)
    else:
        mime=inline.get('mimeType','').lower()
        if 'audio/' not in mime or '24000' not in mime or len(raw)%2: raise ValueError('Unexpected PCM')
        with wave.open(str(path),'wb') as w:
            w.setparams((1,2,24000,0,'NONE','not compressed'))
            w.writeframes(raw)
    with wave.open(str(path),'rb') as w:
        if (w.getnchannels(),w.getsampwidth(),w.getframerate())!=(1,2,24000): raise ValueError('Unexpected WAV')
        length=w.getnframes()/24000
    meta=data.get('usageMetadata',{})
    rec={k:int(meta.get(k,0)) for k in ('promptTokenCount','candidatesTokenCount','totalTokenCount')}
    rec.update(seconds=round(length,3),complete=True,mode='batch')
    path.with_suffix('.json').write_text(json.dumps(rec))
    print('Received',i,rec,flush=True)

def run():
    key=os.environ.pop('GEMINI_API_KEY','').strip()
    if not key: raise SystemExit('Missing key')
    src=Path('cache_wav/scenes.json').read_bytes()
    if hashlib.sha256(src).hexdigest()!=MANIFEST: raise SystemExit('Plan mismatch')
    scenes=json.loads(src)
    selected=json.loads(Path('batch_selection.json').read_text())
    if not 1<=len(selected)<=48 or len({k for k,v in selected})!=len(selected): raise SystemExit('Batch size')
    items=[]
    for idx,selector in selected:
        assert 80<=idx<350 and isinstance(idx,int)
        text='\n\n'.join(scenes[idx]) if selector is None else selector
        assert len(text.encode())<4000
        body={'contents':[{'parts':[{'text':text}]}],
             'generationConfig':{'responseModalities':['AUDIO'],'maxOutputTokens':4096,
             'speechConfig':{'voiceConfig':{'prebuiltVoiceConfig':{'voiceName':'Charon'}}}}}
        items.append({'request':body,'metadata':{'key':'voice-'+str(idx)}})
    Path('take').mkdir()
    label='course-'+os.environ['GITHUB_SHA'][:14]
    req={'batch':{'display_name':label,'input_config':{'requests':{'requests':items}}}}
    reply=api('POST','models/'+MODEL+':batchGenerateContent',key,req)
    name=reply['name']
    if not re.fullmatch(r'batches/[0-9A-Za-z._-]+',name): raise SystemExit('Unexpected batch name')
    Path('take/job.txt').write_text(name)
    print('Submitted',len(items),'items',flush=True)
    for _ in range(310):
        try: result=api('GET',name,key)
        except RuntimeError as e:
            print('Status',e,flush=True);time.sleep(40);continue
        state=result.get('metadata',{}).get('state','')
        if state in ['JOB_STATE_FAILED','JOB_STATE_CANCELLED','JOB_STATE_EXPIRED'] or 'error' in result:
            print('Batch failed',state, result.get('error',{}).get('code'),flush=True)
            raise SystemExit(3)
        if result.get('done') or state in ['JOB_STATE_SUCCEEDED','JOB_STATE_PARTIALLY_SUCCEEDED']:break
        if _%3==0:print('Status',state,flush=True)
        time.sleep(30)
    else:raise SystemExit('Batch is pending')
    dest=result.get('response',result.get('dest',{}))
    resp=dest.get('inlinedResponses',dest.get('inlined_responses',[]))
    if isinstance(resp,dict):resp=resp.get('inlinedResponses',resp.get('inlined_responses',[]))
    if not resp:
        print('Unexpected output fields',sorted(dest.keys()),flush=True)
        raise SystemExit(4)
    done=set()
    for j,row in enumerate(resp):
        k=row.get('metadata',{}).get('key')
        idx=int(k.split('-')[-1]) if k else selected[j][0]
        if idx not in {i for i,_ in selected} or idx in done: raise ValueError('Unexpected index')
        try:
            write(idx,row.get('response',row))
            done.add(idx)
        except Exception as exc:print('Failed item',idx,type(exc).__name__,row.get('error',{}).get('code'),flush=True)
    if len(done)!=len(selected): raise SystemExit('Partial batch')
if __name__=='__main__':run()
