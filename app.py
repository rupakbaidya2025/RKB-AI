import os, json, tempfile, subprocess, base64, secrets, shutil
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, HTTPException, Form
from fastapi.responses import HTMLResponse, PlainTextResponse, FileResponse
from fastapi.staticfiles import StaticFiles
import httpx

APP_PASSWORD=os.getenv("APP_PASSWORD","")
GROQ_API_KEY=os.getenv("GROQ_API_KEY","")
TRANSCRIBE_URL="https://api.groq.com/openai/v1/audio/transcriptions"
CHAT_URL="https://api.groq.com/openai/v1/chat/completions"
app=FastAPI(title="ClipGenius AI")
app.mount("/static",StaticFiles(directory="static"),name="static")

@app.middleware("http")
async def auth(request,call_next):
    if not APP_PASSWORD:
        return PlainTextResponse("APP_PASSWORD is missing.",status_code=503)
    h=request.headers.get("authorization","")
    if not h.startswith("Basic "):
        return PlainTextResponse("Sign in to ClipGenius AI.",status_code=401,headers={"WWW-Authenticate":'Basic realm="ClipGenius AI"'})
    try: user,pw=base64.b64decode(h[6:],validate=True).decode().split(":",1)
    except Exception: user,pw="",""
    if not (secrets.compare_digest(user,"clipgenius") and secrets.compare_digest(pw,APP_PASSWORD)):
        return PlainTextResponse("Incorrect username or password.",status_code=401,headers={"WWW-Authenticate":'Basic realm="ClipGenius AI"'})
    return await call_next(request)

@app.get("/",response_class=HTMLResponse)
async def home(): return Path("static/index.html").read_text(encoding="utf-8")

@app.get("/api/health")
async def health(): return {"status":"ok","ffmpeg":shutil.which("ffmpeg") is not None,"groq_configured":bool(GROQ_API_KEY)}

def check_tools():
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"): raise HTTPException(500,"FFmpeg/FFprobe is not installed.")

async def get_highlights(transcript):
    prompt="Select up to 8 self-contained short-form moments from this timestamped transcript. Return JSON only: {\"clips\":[{\"start\":0,\"end\":30,\"title\":\"...\",\"reason\":\"...\",\"hook\":\"...\",\"score\":85}]}. Use seconds. Each clip 15-90 seconds. Do not invent content."
    async with httpx.AsyncClient(timeout=180) as client:
        r=await client.post(CHAT_URL,headers={"Authorization":f"Bearer {GROQ_API_KEY}","Content-Type":"application/json"},json={"model":"openai/gpt-oss-20b","messages":[{"role":"system","content":"Return valid JSON only."},{"role":"user","content":prompt+"\n"+transcript[:45000]}],"temperature":0.2})
    if r.status_code>=400: raise HTTPException(502,"AI highlight service failed; check Groq key, quota and model access.")
    s=r.json()["choices"][0]["message"]["content"].strip()
    if s.startswith("```"): s=s.split("\n",1)[1].rsplit("```",1)[0]
    try: return json.loads(s)
    except Exception: raise HTTPException(502,"AI returned invalid highlight data.")

@app.post("/api/analyze")
async def analyze(video:UploadFile=File(...)):
    check_tools()
    if not GROQ_API_KEY: raise HTTPException(503,"GROQ_API_KEY is missing from server Secrets.")
    suffix=Path(video.filename or "video.mp4").suffix or ".mp4"
    with tempfile.TemporaryDirectory(prefix="cg_analyze_") as tmp:
        source,audio=os.path.join(tmp,"source"+suffix),os.path.join(tmp,"audio.mp3")
        total=0
        with open(source,"wb") as f:
            while chunk:=await video.read(1024*1024):
                total+=len(chunk)
                if total>1024*1024*1024: raise HTTPException(413,"Maximum upload size is 1 GB.")
                f.write(chunk)
        p=subprocess.run(["ffprobe","-v","error","-show_entries","format=duration","-of","default=noprint_wrappers=1:nokey=1",source],capture_output=True,text=True)
        if p.returncode: raise HTTPException(400,"Could not read this video.")
        duration=float(p.stdout.strip() or 0)
        p=subprocess.run(["ffmpeg","-y","-i",source,"-vn","-ac","1","-ar","16000","-b:a","64k",audio],capture_output=True)
        if p.returncode: raise HTTPException(400,"Could not extract video audio.")
        segments=[]
        async with httpx.AsyncClient(timeout=300) as client:
            part=0
            while part*540<duration+1:
                piece=os.path.join(tmp,f"part{part}.mp3")
                p=subprocess.run(["ffmpeg","-y","-ss",str(part*540),"-i",audio,"-t","540","-c","copy",piece],capture_output=True)
                if p.returncode or not os.path.exists(piece) or os.path.getsize(piece)<1000: break
                with open(piece,"rb") as f:
                    r=await client.post(TRANSCRIBE_URL,headers={"Authorization":f"Bearer {GROQ_API_KEY}"},data={"model":"whisper-large-v3-turbo","response_format":"verbose_json","timestamp_granularities[]":"segment"},files={"file":("audio.mp3",f,"audio/mpeg")})
                if r.status_code>=400: raise HTTPException(502,"Groq transcription failed; check key and quota.")
                for x in r.json().get("segments",[]): segments.append({"start":float(x["start"])+part*540,"end":float(x["end"])+part*540,"text":x["text"]})
                part+=1
        transcript="\n".join(f"[{x['start']:.1f}-{x['end']:.1f}] {x['text']}" for x in segments)
        if not transcript.strip(): raise HTTPException(422,"No speech detected in this video.")
        data=await get_highlights(transcript)
        clips=[]
        for x in data.get("clips",[]):
            try:
                a=max(0,float(x["start"])); b=min(duration,float(x["end"]))
                if b>a: clips.append({"start":a,"end":b,"title":str(x.get("title","Suggested clip")),"reason":str(x.get("reason","")),"hook":str(x.get("hook","")),"score":max(0,min(100,int(x.get("score",0))))})
            except Exception: pass
        return {"duration":duration,"transcript":transcript,"clips":clips}

@app.post("/api/render")
async def render(video:UploadFile=File(...),start:float=Form(...),end:float=Form(...),aspect:str=Form("9:16")):
    check_tools()
    if start<0 or end<=start or end-start>180: raise HTTPException(400,"Clip must be between 1 and 180 seconds.")
    if aspect not in ("9:16","original"): raise HTTPException(400,"Unsupported aspect ratio.")
    tmp=tempfile.mkdtemp(prefix="cg_render_")
    source=os.path.join(tmp,"source"+(Path(video.filename or "video.mp4").suffix or ".mp4"))
    output=os.path.join(tmp,"clip.mp4")
    with open(source,"wb") as f:
        while chunk:=await video.read(1024*1024): f.write(chunk)
    p=subprocess.run(["ffprobe","-v","error","-show_entries","format=duration","-of","default=noprint_wrappers=1:nokey=1",source],capture_output=True,text=True)
    if p.returncode: raise HTTPException(400,"Could not read uploaded video.")
    if end>float(p.stdout.strip() or 0)+0.5: raise HTTPException(400,"Clip end is beyond video duration.")
    cmd=["ffmpeg","-y","-ss",str(start),"-i",source,"-t",str(end-start)]
    if aspect=="9:16": cmd += ["-vf","scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"]
    cmd += ["-c:v","libx264","-preset","veryfast","-crf","23","-c:a","aac","-b:a","128k","-movflags","+faststart",output]
    p=subprocess.run(cmd,capture_output=True)
    if p.returncode or not os.path.exists(output): raise HTTPException(500,"Video rendering failed.")
    return FileResponse(output,media_type="video/mp4",filename=f"clipgenius_{int(start)}_{int(end)}.mp4")
