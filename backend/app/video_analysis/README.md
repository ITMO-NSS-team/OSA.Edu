# Video Analysis Module

Automated analysis pipeline for student defense recordings in OSA.Edu (Issue #28).

## What it does
1. **Slide extraction (`slide_extractor.py`)**: extracts 1 FPS frames with `ffmpeg`, detects slide transitions and Q&A revisits via SSIM, and runs `Tesseract OCR (rus+eng)` on unique keyframes.
2. **Audio analysis (`audio_pipeline.py`)**: transcribes speech with `faster-whisper` (`large-v3-turbo`), detects pauses and SNR/RMS/clipping with `Silero-VAD`, measures pitch variation with `librosa.pyin`, and separates student vs committee turns in Q&A with `SpeechBrain ECAPA-TDNN` (or `pyannote`).
3. **Alignment & signals**: aligns transcript segments with slides, computes exact/stemmed ROUGE-1/2/L and elaboration ratio, and classifies signals into `tech_filter`, `core_signals`, and `soft_tips` (`affects_grade: false`).
4. **Report (`report.py`)**: builds a structured `.json` and `.md` report using an LLM provider (if configured in `.env`) or the calibrated offline rule engine.

## Setup
Install the optional video dependencies and system tools:

```bash
pip install -r requirements-video.txt
# System binaries required for full video + OCR runs:
# ffmpeg, tesseract-ocr, tesseract-ocr-rus
```

## API Endpoints
- `GET /api/video-analysis/status` - environment check (`ffmpeg`, ML deps, CPU/CUDA)
- `POST /api/video-analysis/jobs` - upload video/audio and start background processing
- `GET /api/video-analysis/jobs` - list jobs
- `GET /api/video-analysis/jobs/{job_id}` - job status and progress
- `GET /api/video-analysis/jobs/{job_id}/result` - full JSON output
- `GET /api/video-analysis/jobs/{job_id}/report.json` - download JSON file
- `GET /api/video-analysis/jobs/{job_id}/report.md` - download Markdown report
- `POST /api/video-analysis/jobs/{job_id}/cancel` - cancel queued/running job
- `POST /api/video-analysis/jobs/{job_id}/retry` - retry job
- `DELETE /api/video-analysis/jobs/{job_id}` - remove job and files

## CLI Usage
```bash
python -m backend.app.video_analysis.pipeline path/to/defense.mp4 --track Research -o result.json
```
