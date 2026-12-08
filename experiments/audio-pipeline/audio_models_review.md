# Overview of Alternative Models for the Audio Pipeline

Short comparison of candidate models for each stage of the audio branch, considering our dataset specifics (Russian speech mixed with English ML terms, occasional full-English talks, and varying microphone quality).

## 1. Speech Recognition (ASR)

| Model | Russian Quality | English & ML Terms | Filler Preservation | Speed (RTF, lower = faster) | GPU VRAM | Notes |
|---|---|---|---|---|---|---|
| `faster-whisper large-v3` | Good | Great (with `multilingual=True`) | Low (cleans some vocal hesitations) | ~0.12 - 0.18 | ~4.5 - 5 GB | Solid baseline, slower on large batches. Needs `condition_on_previous_text=False` to prevent repetition loops. |
| `faster-whisper large-v3-turbo` | Close to `large-v3` | Great | Keeps discourse fillers well | ~0.04 - 0.07 | ~2.5 - 3 GB | Best speed/quality trade-off on our data (4x faster than `large-v3`). |
| `GigaAM` (`v2` / `v3_e2e`) | Very good | Weak (Cyrillic only) | `v3_e2e` aggressively cleans fillers | ~0.04 - 0.06 | ~0.5 - 1.5 GB | Very fast and light for Russian-only audio, but misses English ML terms and bilingual talks. Needs ~20 s chunking. |
| `CrisperWhisper` (`nyralabs`) | Moderate | Good | Designed for verbatim speech | ~0.93 (transformers v1) | ~4.7 GB | Built to keep hesitations, but was much slower and scored lower on ML terms in our test clips. |
| `WhisperX` | Same as `faster-whisper` | Great | Same as `faster-whisper` | ~0.10 - 0.15 | ~5 - 6 GB | Adds forced alignment for sharper word-level timestamps (useful for tight slide synchronization). |
| Cloud APIs (Yandex / SaluteSpeech) | Very good | Moderate | Mode-dependent | API | 0 GB | Paid and unsuitable for local processing of student recordings due to data privacy. |

**Choice for ASR:** `faster-whisper large-v3-turbo` with `condition_on_previous_text=False`, `multilingual=True`, and a domain glossary in `initial_prompt`.

## 2. Pause Detection (VAD)

| Model | Pros | Cons | Speed |
|---|---|---|---|
| `Silero-VAD` | Fast even on CPU, noise-robust, no HF token required | Needs threshold selection (`0.35` vs `0.50`) | Very fast (RTF ~0.039) |
| `librosa.effects.split` | Zero neural deps | Purely energy-based; sensitive to quiet endings and noise | Fast (RTF ~0.044) |
| `pyannote VAD` | Handles speech overlaps well | Requires GPU and gated HF token; heavier than Silero | Moderate |

**Choice for VAD:** `Silero-VAD (threshold = 0.50)`.

## 3. Q&A Speaker Diarization (Student vs Committee)

| Approach | How It Works | Pros | Cons |
|---|---|---|---|
| `pyannote/speaker-diarization-3.1` + student anchor | Prepends 45 s of student presentation audio before Q&A; dominant anchor speaker becomes `STUDENT`, others become `COMMITTEE_1..N` | Separates individual committee members | Needs HF token, ~1.8 GB VRAM, slower (`RTF ~0.074`) |
| `SpeechBrain ECAPA-TDNN` | Computes one voice embedding for the student from the presentation and scores cosine similarity for each Q&A segment | 18.5x faster (`RTF ~0.004`), lighter (~0.73 GB VRAM), fully open | Binary split only (`STUDENT` vs `COMMITTEE`) |

**Choice for Diarization:** `pyannote-3.1 + anchor` when multi-speaker committee labels are needed; `SpeechBrain ECAPA-TDNN` as a lightweight, fast alternative for binary student/committee separation.

## 4. Additional Audio Signals

- **Audio quality:** `SNR` (speech vs silence via Silero-VAD mask), `RMS` loudness, and mean ASR log-probability (`avg_logprob`) to flag poor recordings without penalizing the student.
- **Prosody:** pitch variation in semitones (`pitch_std_st` via `librosa.pyin`), gender-invariant indicator for monotone reading from slides.
