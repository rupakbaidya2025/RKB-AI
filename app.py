import os, json, tempfile, subprocess, base64, secrets
from pathlib import Path
from fastapi import FastAPI, UploadFile, File, Header, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
import httpx

APP_PASSWORD = os.getenv("APP_PASSWORD", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
TRANSCRIBE_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
app = FastAPI(title="ClipGenius AI")
app.mount("/static", StaticFiles(directory="static"), name="static")

@app.middleware("http")
async def require_site_password(request, call_next):
    """Protect every route (homepage, static files, and API) with HTTP Basic Auth."""
    if not APP_PASSWORD:
        return PlainTextResponse("Server is not configured: APP_PASSWORD is missing.", status_code=503)
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Basic "):
        return PlainTextResponse(
            "Sign in to ClipGenius AI.", status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="ClipGenius AI", charset="UTF-8"'}
        )
    try:
        decoded = base64.b64decode(auth[6:], validate=True).decode("utf-8")
        username, password = decoded.split(":", 1)
    except Exception:
        username, password = "", ""
    valid = secrets.compare_digest(username, "clipgenius") and secrets.compare_digest(password, APP_PASSWORD)
    if not valid:
        return PlainTextResponse(
            "Incorrect username or password.", status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="ClipGenius AI", charset="UTF-8"'}
        )
    return await call_next(request)

@app.get("/", response_class=HTMLResponse)
async def home():
    return Path("static/index.html").read_text(encoding="utf-8")

def check_tools():
    for tool in ("ffmpeg", "ffprobe"):
        if subprocess.run(["which", tool], capture_output=True).returncode != 0:
            raise HTTPException(500, f"{tool} is not installed on this server.")

async def groq_transcribe(path):
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}"}
    async with httpx.AsyncClient(timeout=300) as client:
        with open(path, "rb") as f:
            response = await client.post(
                TRANSCRIBE_URL,
                headers=headers,
                data={"model": "whisper-large-v3-turbo", "response_format": "verbose_json", "timestamp_granularities[]": "segment"},
                files={"file": ("audio.mp3", f, "audio/mpeg")}
            )
        response.raise_for_status()
        return response.json()

async def choose_highlights(transcript):
    headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"}
    prompt = """Review this timestamped transcript and select up to 8 engaging short clips.
Return ONLY valid JSON: {"clips":[{"start":0,"end":30,"title":"...","reason":"...","hook":"...","score":85}]}
Use timestamps in seconds. Prefer self-contained moments with a strong hook, useful insight, story, surprise, humour, or emotion. Keep each clip 15-90 seconds and do not invent content."""
    payload = {
        "model": "openai/gpt-oss-20b",
        "messages": [{"role": "system", "content": "You are an expert short-form video editor. Follow the requested JSON format exactly."},
                     {"role": "user", "content": prompt + "\n\nTRANSCRIPT:\n" + transcript[:45000]}],
        "temperature": 0.2
    }
    async with httpx.AsyncClient(timeout=180) as client:
        response = await client.post(CHAT_URL, headers=headers, json=payload)
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
    content = content.strip()
    if content.startswith("```"):
        content = content.split("\n", 1)[1].rsplit("```", 1)[0]
    return json.loads(content)

@app.post("/api/analyze")
async def analyze(video: UploadFile = File(...)):
    if not GROQ_API_KEY:
        raise HTTPException(500, "GROQ_API_KEY is missing from server Secrets.")
    check_tools()
    suffix = Path(video.filename or "video.mp4").suffix or ".mp4"
    with tempfile.TemporaryDirectory() as tmp:
        source = os.path.join(tmp, "upload" + suffix)
        audio = os.path.join(tmp, "audio.mp3")
        with open(source, "wb") as out:
            while chunk := await video.read(1024 * 1024):
                out.write(chunk)
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", source], capture_output=True, text=True)
        if probe.returncode != 0:
            raise HTTPException(400, "Could not read this video file.")
        duration = float(probe.stdout.strip() or 0)
        subprocess.run(["ffmpeg", "-y", "-i", source, "-vn", "-ac", "1", "-ar", "16000", "-b:a", "64k", audio], check=True, capture_output=True)
        # Split into 9-minute pieces to stay comfortably below common upload limits.
        chunk_paths = []
        part = 0
        while True:
            chunk_path = os.path.join(tmp, f"part{part}.mp3")
            result = subprocess.run(["ffmpeg", "-y", "-i", audio, "-ss", str(part * 540), "-t", "540", "-c", "copy", chunk_path], capture_output=True)
            if result.returncode != 0 or not os.path.exists(chunk_path) or os.path.getsize(chunk_path) < 1000:
                break
            chunk_paths.append(chunk_path)
            part += 1
            if part * 540 >= duration + 1:
                break
        segments = []
        async with httpx.AsyncClient(timeout=300) as client:
            for path in chunk_paths:
                with open(path, "rb") as f:
                    r = await client.post(TRANSCRIBE_URL,
                        headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
                        data={"model": "whisper-large-v3-turbo", "response_format": "verbose_json", "timestamp_granularities[]": "segment"},
                        files={"file": ("audio.mp3", f, "audio/mpeg")})
                r.raise_for_status()
                data = r.json()
                offset = chunk_paths.index(path) * 540
                for seg in data.get("segments", []):
                    segments.append({"start": float(seg["start"]) + offset, "end": float(seg["end"]) + offset, "text": seg["text"]})
        transcript = "\n".join(f"[{s['start']:.1f}-{s['end']:.1f}] {s['text']}" for s in segments)
        if not transcript.strip():
            raise HTTPException(422, "No speech was detected in this video.")
        clips = await choose_highlights(transcript)
        return {"duration": duration, "transcript": transcript, "clips": clips.get("clips", [])}
