# Audio Pipeline for Student Defense Analysis

Experiments and notebooks for issue #39 (parent: #28). This folder contains scripts for labeling and splitting recordings, extracting speech metrics, Q&A speaker diarization, threshold calibration, and comparing alternative audio models.

## Folder Contents

- `00_split_days_and_make_clips.ipynb` - finds presentation boundaries (`start`, `qa_start`, `end`) and splits multi-hour defense recordings into 16 kHz mono WAV files.
- `01_batch_metrics_and_manual_eval.ipynb` - main audio pipeline run on 23 defenses:
  - transcription with `faster-whisper large-v3-turbo` (anti-hallucination settings + `multilingual=True`),
  - audio quality check (`SNR`, `RMS`, `avg_logprob`),
  - pause detection with `Silero-VAD`,
  - Q&A diarization with `pyannote-3.1` using a 45-second student voice anchor (`STUDENT` vs `COMMITTEE`),
  - speech metrics extraction, JSON export, manual evaluation on 23 defenses, Spearman correlations, and threshold calibration.
- `02_model_benchmark.ipynb` - comparison of alternative models on our recordings (ASR, VAD, and Q&A diarization).
- `report_audio_stage.md` - summary report with evaluation results on 23 defenses, calibrated thresholds, and benchmark numbers.
- `audio_models_review.md` - short overview of alternative models for each step of the audio pipeline.
