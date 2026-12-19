# ClipGenius AI upgrade
Includes password-protected FastAPI app, Groq Whisper transcription, AI highlight suggestions, MP4 trimming, vertical 9:16 center-crop export, original-ratio export, and a health endpoint.

## Render environment variables
- APP_PASSWORD: choose a strong password. Basic-auth username is `clipgenius`.
- GROQ_API_KEY: your Groq API key.
Keep secrets in Render Environment only. Never commit them to GitHub or share them in chat.

## Limitations
This version does not yet burn subtitles into clips, track faces for smart reframing, generate video from text/images, or publish to social platforms. AI highlight scores are editorial estimates, not virality predictions. Processing depends on Render resources and request timeouts.
