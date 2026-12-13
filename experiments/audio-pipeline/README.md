# Audio & Slide Alignment Pipeline

Notebooks and experiments for issues #39 and #40 (parent: #28).

## Files

- `00_split_days_and_make_clips.ipynb` — finds defense timestamps and cuts recordings into 16 kHz WAV files.
- `01_batch_metrics_and_manual_eval.ipynb` — Whisper transcription, Silero-VAD pauses, Q&A diarization (`pyannote-3.1`), speech metrics, and threshold calibration on 23 defenses.
- `02_model_benchmark.ipynb` — comparison of ASR, VAD, and diarization models.
- `03_slide_transcript_alignment.ipynb` — splits video into slides (`SSIM`), reads slide text (`Tesseract OCR`), aligns transcript segments with slides into unified JSON, and checks correlations with speech metrics.
- `report_audio_stage.md` — summary report for the audio stage (#39).
- `audio_models_review.md` — short overview of audio models.
