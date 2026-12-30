# Video Analysis

Defense video/audio analysis module for OSA.Edu (#28).

## Pipeline
- `segmenter.py` — splits long recordings (>30 min in `auto` mode) into per-speaker clips using chunked ASR, LLM/heuristic boundary detection, and `ffmpeg -c copy`.
- `slide_extractor.py` — 1 FPS frame extraction, SSIM slide transitions, Tesseract OCR (`rus+eng`).
- `audio_pipeline.py` — transcription (`faster-whisper` on GPU or `tinyasr` on CPU), Silero-VAD pauses/SNR, `librosa.pyin` pitch variation, Q&A diarization (`ecapa` / `pyannote`), slide alignment and ROUGE.
- `report.py` — structured `.json` and `.md` reports (LLM or offline calibrated thresholds from `config/video_analysis/criteria_config.json`).

## Setup
```bash
pip install -r requirements-video.txt
# System packages: ffmpeg, ffprobe, tesseract-ocr, tesseract-ocr-rus

# Optional CPU-only ASR (34 MB, 0 VRAM, Python 3.12+):
pip install --only-binary=:all: tinyasr
```

## CLI
```bash
# Default (Whisper large-v3-turbo)
python -m backend.app.video_analysis.pipeline recording.mp4 --segment auto --track Research -o result.json

# CPU-only (Telegram TinyASR)
python -m backend.app.video_analysis.pipeline recording.mp4 --asr-model tinyasr --track Research -o result.json

# Segmentation only
python -m backend.app.video_analysis.segmenter session.mp4 --chunk-min 10 --cut-dir ./clips -o plan.json
```

## API
- `GET /api/video-analysis/status` — runtime check (`ffmpeg`, `ffprobe`, ML deps, GPU/CPU)
- `POST /api/video-analysis/jobs` — upload recording and start analysis
- `GET /api/video-analysis/jobs` / `GET /api/video-analysis/jobs/{id}` — job list and status
- `GET /api/video-analysis/jobs/{id}/result` — full JSON result
- `GET /api/video-analysis/jobs/{id}/report.{json|md}` — download report
- `GET /api/video-analysis/jobs/{id}/reports.zip` — session summary + per-speaker reports
- `GET /api/video-analysis/jobs/{id}/defenses/{index}/report.{md|json}` — individual speaker report
- `GET /api/video-analysis/jobs/{id}/defenses/{index}/clip` — cut speaker clip
- `POST /api/video-analysis/jobs/{id}/{cancel|retry}` / `DELETE /api/video-analysis/jobs/{id}` — job control
