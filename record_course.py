"""Render original takes once. Chapter packages are private, including all resumable partial takes."""
import dataclasses, hashlib, io, json, os, sys, time, zipfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from build_course import expand_chapter_to_segments, parse_dsl

recipient = serialization.load_pem_public_key(b"""-----BEGIN PUBLIC KEY-----
MIIBojANBgkqhkiG9w0BAQEFAAOCAY8AMIIBigKCAYEAw4b1bPUz9v9vPtbe0/rJ
mW8V177eCc0Qu0EIy2G6tCCGTwhOyq1Uq0/qp9Fs770/Z40rnStcfwLJf59oSHFR
gLfglQw3u75KXbbHVg20sWX3/FaHxxhbp6M0LhQ+fAwtg4SjgcORe4mbmKMfh+1t
lPt+REAGxP/1Ipd9ZL8vghOvag7WFZwbEVMWWrg+ta6vSvn+Q1P9ShaCtpKd5CF9
8Z+kobBDRoAltcxLWGt1GZZ5wMD1X4w0Qoy7lcyuySbToTidonGQSzT6n28GwsSI
dUV9wxkcdrKLoy0FAeZu1Wj950nXGIcoBfFJW8Ac4MRAOfxy/p3bchRWgY8Us8Eh
wYwFL7/RBv3HaUHgXrXmpttrKKDmAVY1JWNsNlApREoqGrCwZmGCd9P8pbmvpYxG
wgeTurBq0Mr3N8n5pVuSTKIbxNALXokmMY+hHWKotMTdy6uyJbiUh2KajKkF4pnG
CDhcqPRvdA8ilMLlR5d6KHeK3Ujf+H3kYo1jrhU39H+NAgMBAAE=
-----END PUBLIC KEY-----
""")
voices = dict(RU="h3BAqzEON9FukwNT9K05", A="j1FA2WmkBpQd2hSw1caE",
              M="j41pQugxGaKleSQLIyG2", F="EXAVITQu4vr4xnSDxMaL")
model = "eleven_v4"
ceiling = 86000
base = Path(os.environ.get("RUNNER_TEMP", "temp")) / "padel_takes"
cache = base / "cache"
api = "https://api.elevenlabs.io/v1/"
def ceiling_now():
    # Respect the included character allowance. A full credit per character
    # (or unknown conversion) is handled conservatively.
    samples = [p for p in base.glob("cost-*.json")]
    if samples:
        data=[json.loads(p.read_text()) for p in samples]
        length=sum(x[0] for x in data)
        charged=sum(x[1] for x in data)
        if length >= 2700 and 0 < charged <= length * .42:
            return 49645
    return 5957
def safe_remaining():
    # Character reservations persist across all recording steps on one runner.
    pointer = base/"reserved.txt"
    return ceiling_now() - (int(pointer.read_text()) if pointer.exists() else 0)
def key(s):
    source = [s.lang, voices[s.voice_key], s.text, model]
    return hashlib.sha256(json.dumps(source,ensure_ascii=False).encode()).hexdigest()
def segments(i):
    path = Path("scripts_2026-11-17")/f"ch{i:02}.txt"
    ss = expand_chapter_to_segments(parse_dsl(path),concise_narration=True)
    if i == 1:
        ss = [s for s in ss if s.text in ["показывает процесс прямо в настоящий период.", "Как тебя зовут?"]]
        assert len(ss)==2
    return ss
def save_package(i,ss):
    names = {}
    records = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf,"w",zipfile.ZIP_STORED) as z:
        for s in ss:
            k = key(s)
            p = cache/k
            if k not in names and p.is_file():
                fn = f"{len(names):03}.mp3"
                z.write(p,fn)
                names[k]=fn
            records.append(dict(dataclasses.asdict(s),file=names.get(k)))
        z.writestr("segments.json",json.dumps(records,ensure_ascii=False,indent=1).encode())
    secret=AESGCM.generate_key(bit_length=256)
    iv=os.urandom(12)
    wrap=recipient.encrypt(secret,padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
    wrapped=wrap+iv+AESGCM(secret).encrypt(iv,buf.getvalue(),f"lesson-{i:02}".encode())
    out=base/f"lesson-{i:02}.bin"
    out.write_bytes(wrapped)
def synth(s):
    req = Request(api+"text-to-speech/"+voices[s.voice_key]+"?output_format=mp3_44100_128",
          data=json.dumps(dict(text=s.text,model_id=model,language_code=s.lang,
              voice_settings=dict(stability=.5,similarity_boost=.75))).encode(),
          headers={"xi-api-key":os.environ["ELEVENLABS_API_KEY"],"Content-Type":"application/json","Accept":"audio/mpeg"})
    for delay in [3,10,25,None]:
        try:
            with urlopen(req,timeout=65) as res:
                b=res.read(8*1024*1024+1)
            if len(b)<128 or len(b)>8*1024*1024 or not (b.startswith(b"ID3") or b[0]==255):
                raise RuntimeError("No valid MP3 received")
            (cache/key(s)).write_bytes(b)
            # No identifiers, credentials or account data are logged.
            try:
                cost=float(res.headers.get("character-cost"))
                if 0 <= cost <= len(s.text)*3:
                    (base/f"cost-{key(s)}.json").write_text(json.dumps([len(s.text),cost]))
            except (TypeError, ValueError):
                pass
            return
        except HTTPError as ex:
            if ex.code==429 and delay:
                time.sleep(delay)
                continue
            try:
                reason = json.loads(ex.read(8192))["detail"]["status"]
            except Exception:
                reason = None
            safe_codes = {"quota_exceeded","voice_not_found","missing_permissions","rate_limit_exceeded","too_many_concurrent_requests","invalid_api_key","model_not_found","payment_required","voice_not_available"}
            raise RuntimeError(f"TTS stopped (HTTP {ex.code}, {reason if reason in safe_codes else 'rejected'})") from None
def main(start,end,check):
    assert 1<=start<=end<=26
    billed={}
    for i in range(1,27):
        for s in segments(i): billed[key(s)]=len(s.text)
    estimated=sum(billed.values())
    assert estimated<=ceiling
    if check:
        print("Unique characters",estimated)
        return
    cache.mkdir(parents=True,exist_ok=True)
    for i in range(start,end+1):
        ss=segments(i)
        todo={key(s):s for s in ss if not (cache/key(s)).exists()}
        needed=sum(len(s.text) for s in todo.values())
        assert start>=9
        left = safe_remaining()
        if left < needed:
            raise SystemExit("Recording allowance exhausted before next complete chapter.")
        (base/"reserved.txt").write_text(str(ceiling_now() - left + needed))
        print(f"Recording {i:02} ({len(todo)} new takes)",flush=True)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                work=list(todo.values())
                for j in range(0,len(work),2):
                    list(pool.map(synth,work[j:j+2]))
        finally:
            save_package(i,ss)
        print(f"Complete: {i:02}",flush=True)
        if i==9:
            print("Rate checked:", "reduced" if ceiling_now()>5957 else "standard or unknown",flush=True)
if __name__ == "__main__":
    main(int(sys.argv[1]),int(sys.argv[2]),"--check" in sys.argv)
