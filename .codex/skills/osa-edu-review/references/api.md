# OSA.Edu API used by this skill

Default base URL: `http://127.0.0.1:8787`.

## Health

- `GET /api/health`

## Formal and semantic review

- `POST /api/jobs` — multipart file upload; the skill sets `developerMode=true` for unattended execution.
- `GET /api/jobs` — locate and monitor the returned job IDs.
- `GET /api/jobs/{id}/report.json`
- `GET /api/jobs/{id}/report.md`
- `GET /api/jobs/{id}/report.pdf`

Terminal states: `completed`, `failed`, `cancelled`. The client also stops at
`awaiting_review`, because unattended structure confirmation could not finish.

## Literature

- `POST /api/literature/jobs` — multipart PDF upload; optional `origin` field (`web` by default, `skill` for skill client submissions).
- `GET /api/literature/jobs/{id}` — job and embedded result, including persisted `origin` when available.
- `POST /api/literature/check` — legacy one-shot PDF check; persists an `api` history record while returning the result body directly.

Terminal states: `done`, `failed`, `cancelled`.

## Norm control

- `POST /api/normcontrol/jobs` — multipart PDF upload.
- `GET /api/normcontrol/jobs/{id}`
- `GET /api/normcontrol/jobs/{id}/report.pdf`

Terminal states: `completed`, `failed`, `cancelled`.

## Reproducibility

- `GET /api/reproducibility/preflight?repository=...`
- `POST /api/reproducibility/jobs` — multipart PDF plus repository URL.
- `GET /api/reproducibility/jobs/{id}`
- `GET /api/reproducibility/jobs/{id}/result`
- `GET /api/reproducibility/jobs/{id}/log.txt`

Terminal states: `completed`, `failed`, `cancelled`.

## Video analysis

- `GET /api/video-analysis/status` — environment check (`audioReady`, `fasterWhisperReady`, `tinyasrReady`, `slidesReady`, `device`).
- `POST /api/video-analysis/jobs` — multipart video/audio upload (`track`, `asrModel`, `segmentationMode`, `llmProvider`, `analyzeSlides`, `chunkDurationMin`, `keepClips`).
- `GET /api/video-analysis/jobs/{id}`
- `GET /api/video-analysis/jobs/{id}/result`
- `GET /api/video-analysis/jobs/{id}/report.md`
- `GET /api/video-analysis/jobs/{id}/reports.zip` (multi-speaker sessions)

Terminal states: `completed`, `failed`, `cancelled`.

The queues are asynchronous. Do not treat successful submission as completed analysis.
