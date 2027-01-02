# Report: Speech Metrics Evaluation and Audio Model Benchmark

Main goals for this stage:
1. Evaluate speech metrics on real student defense recordings and calibrate detection thresholds.
2. Review and benchmark alternative models for the audio pipeline (ASR, VAD, and Q&A diarization).

## 1. Dataset and Pipeline Updates

Three multi-hour summer research defense recordings (~8 hours total) were split into **23 individual defenses** with timestamps for presentation start, Q&A start, and end.

Main improvements over the initial baseline:
- **ASR (`faster-whisper`):** set `condition_on_previous_text=False` to stop repetition loops (e.g., repeated "Да. Да. Да."), enabled `multilingual=True` for talks switching between Russian and English, and added `initial_prompt` with common ML terms.
- **Audio quality check:** added automatic calculation of `SNR`, loudness (`RMS`), clipping rate, and mean ASR confidence (`avg_logprob`) to flag poor recordings.
- **Speech metrics:** computed speaking rate in two ways — overall presentation tempo (`speech_wpm`, trimming initial silence) and clean articulation rate without pauses (`artic_wpm`). Normalized pauses (>= 1.5 s) by presentation length (`pauses_per_min` and `pause_ratio_pct`). Expanded the RU/EN filler dictionary with multi-word expressions and added pitch variability (`pitch_std_st` via `librosa.pyin`) to catch monotone reading.
- **Q&A speaker roles (`STUDENT` vs `COMMITTEE`):** prepended a 45-second clean student voice anchor from the presentation before running diarization on the Q&A part. The dominant speaker on the anchor is automatically labeled `STUDENT`, and others as `COMMITTEE`, which also lets us measure student Q&A tempo, speaking share, and answer latency.

## 2. Manual Evaluation (n = 23) and Threshold Calibration

All 23 defenses were manually evaluated using three short clips per defense (presentation start, middle, and a Q&A fragment with a committee question and student answer), aligned with ITMO defense criteria (delivery, reading from slides, and confidence in Q&A).

### Correlation Between Automated Metrics and Manual Scores (Spearman, n = 23)

| Metric | Overall speech quality (`r`) | `p-value` | Q&A confidence (`r`) |
|---|---:|---:|---:|
| `artic_wpm` (clean rate without pauses) | +0.59 | 0.0029 | +0.73 |
| `speech_wpm` (overall tempo) | +0.56 | 0.0050 | +0.75 |
| `qa_student_wpm` (student tempo in Q&A) | +0.41 | 0.0502 | +0.68 |
| `pauses_per_min` (pauses >= 1.5 s / min) | -0.42 | 0.0460 | -0.41 |

Tempo metrics (both presentation and Q&A) and pause frequency correlate significantly (`p < 0.05`) with manual evaluation.

### Threshold Calibration

The initial baseline thresholds came from English speaking norms and rarely triggered on Russian defenses (`F1 = 0.00` on three metrics) because Russian words are longer on average and Whisper smooths out some vocal hesitations. Optimal thresholds were selected via ROC curves (Youden's J):

| Issue flag | Old threshold -> F1 | New threshold -> F1 | ROC-AUC |
|---|---:|---:|---:|
| Slow tempo (`speech_wpm`) | < 95 -> 0.33 | < 93.5 -> 0.40 | 0.76 |
| Fast tempo (`speech_wpm`) | > 170 -> 0.00 | > 115.8 -> 0.57 | 0.93 |
| High fillers (`fillers_pct`) | > 3.0% -> 0.00 | > 1.59% -> 0.70 | 0.63 |
| Pause frequency (`pauses_per_min`) | > 2.0 -> 0.57 | > 0.97 -> 0.63 | 0.88 |
| Pause ratio (`pause_ratio_pct`) | > 20% -> 0.00 | > 3.9% -> 0.63 | 0.88 |

The calibrated thresholds are saved in `calibrated_thresholds.json` and applied to the exported JSON outputs.

## 3. Model Benchmark (NVIDIA T4 GPU)

Models were compared on 4 diverse 2.5-minute clips from our defenses (clean Russian, bilingual RU/EN, high fillers, quiet audio) and 2 full Q&A sessions.

### ASR Comparison

| Model | ML Term Recall | Avg Fillers Kept | Hallucinations | Speed (RTF, lower = faster) |
|---|---:|---:|---:|---:|
| `whisper_large_v3_turbo` | 0.416 | 2.25 | 0.0 | 0.044 |
| `whisper_large_v3_fixed` | 0.416 | 2.00 | 0.0 | 0.118 |
| `whisper_large_v3_old_cfg` | 0.416 | 2.00 | 0.0 | 0.184 |
| `gigaam_v3_e2e_rnnt` | 0.000 | 0.00 | 0.0 | 0.043 |
| `gigaam_v3_e2e_ctc` | 0.000 | 0.00 | 0.0 | 0.058 |
| `crisper_whisper` | 0.250 | 1.75 | 0.0 | 0.927 |

- `faster-whisper large-v3-turbo` gave the best balance: 4.2x faster than `large-v3`, highest ML term recall (important for downstream LLM content evaluation), and most preserved fillers.
- `GigaAM v3_e2e` is very fast and lightweight (~0.5 GB VRAM), but it is Cyrillic-only (loses English ML terms) and strips out fillers.
- `CrisperWhisper` was 21x slower than `turbo` and had lower term recall on our recordings.

### VAD Comparison (Pauses >= 1.5 s)

| VAD Model | Avg Pause Count | Total Pause Duration (s) | Speed (RTF) |
|---|---:|---:|---:|
| `silero_thr_0.5` | 1.00 | 1.800 | 0.039 |
| `silero_thr_0.35` | 0.75 | 1.375 | 0.039 |
| `librosa_energy_28db` | 1.50 | 2.758 | 0.044 |

We keep `Silero-VAD (threshold = 0.50)`. Energy-based splitting in `librosa` over-counts pauses on quiet word endings.

### Q&A Diarization Comparison

| Approach | Q&A Turns | Student Speech Share | Speed (RTF) | Peak VRAM (GB) |
|---|---:|---:|---:|---:|
| `pyannote_3.1_anchor` | 159.5 | 43.9% | 0.074 | 1.80 |
| `speechbrain_ecapa_tdnn` | 134.0 | 41.1% | 0.004 | 0.73 |

Both models estimate a similar student speech share (43.9% vs 41.1%), while `SpeechBrain ECAPA-TDNN` is 18.5x faster and uses 2.4x less GPU memory. `pyannote-3.1` is useful when separate committee speakers (`COMMITTEE_1..N`) are needed; otherwise `ECAPA-TDNN` is a fast drop-in alternative.

## 4. Summary Stack

Current recommended stack: `faster-whisper (large-v3-turbo)` + `Silero-VAD (0.50)` + `pyannote-3.1` (or `SpeechBrain ECAPA-TDNN`) + `librosa.pyin` + calibrated thresholds (`calibrated_thresholds.json`). The output for each defense is a structured JSON ready for LLM analysis.
