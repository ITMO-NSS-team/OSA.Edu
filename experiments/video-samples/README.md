# Video Samples — Transcription and Cutting Pipeline

Pipeline for audio transcription and cutting for the MVP audio pipeline.

Issue: #31

## How to run
1. Open the notebook `transcrib+cut.ipynb`
2. Run all cells in order

## What's inside
Notebook that transcribes audio with faster-whisper and cuts it into segments (pairs).

## Transcript review MVP

The **Видеодоклад (транскрипт, MVP)** rule set uses the 15 criteria in
`rules-data/video.csv`. It checks only what the transcript supports. Rule V1
needs both speech and slides, so it stays unchecked. V13–V15 apply only when
the recording includes the relevant committee exchange. Results refer to the
PDF text layer and its timestamps, not to the original video.

Convert timestamped TXT files to PDF with:

```bash
.venv/bin/python experiments/video-samples/transcript_to_pdf.py path/to/pair_01.txt path/to/pair_02.txt
```

The script writes PDFs to `experiments/video-samples/generated/` by default.
Select the video rule set in **Thesis check** and upload the generated PDFs.
The video profile checks the complete transcript directly; it does not request
thesis chapters or a manual structure confirmation. Generated PDFs are local
artifacts and are excluded from Git. The numeric thesis score is omitted for
this experimental profile; review the per-criterion evidence and uncertainties.
