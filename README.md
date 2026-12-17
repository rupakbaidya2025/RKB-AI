# ClipGenius AI V3 — private starter

## What it does
- Uploads a video to the hosted Python backend.
- Uses FFmpeg to extract and compress audio.
- Uses Groq Whisper Large V3 Turbo for timestamped speech transcription.
- Uses Groq `openai/gpt-oss-20b` to suggest up to eight highlight ranges.
- Shows clip start/end timestamps, titles, reasons, hooks and the transcript.

## Setup
1. Create a private Replit project and import this ZIP.
2. Add these values in Replit Secrets (never in frontend code):
   - `GROQ_API_KEY`: your Groq API key
   - `APP_PASSWORD`: a long password you choose for this app
3. Ensure the environment has Python 3.11 and FFmpeg/FFprobe.
4. Install dependencies from `requirements.txt`.
5. Run: `uvicorn app:app --host 0.0.0.0 --port 8000`

## Important limitations
This version finds suggested timestamps; it does not yet render or download trimmed MP4 clips. It does not yet perform visual scene understanding, face tracking, vertical reframing, or animated captions. AI scores are editorial estimates, not guarantees of virality.

Keep the Replit project private. A private source project does not automatically make a deployed website private. Before public deployment, add platform-level access restrictions or a proper login/session system. The analysis API requires `APP_PASSWORD`, but the homepage itself is not a complete authentication system.

The video is uploaded to your hosted server and audio is sent to Groq for transcription. Review provider privacy and retention terms before using sensitive videos.
