# Voice AI Pipeline — Full Stack

A real-time voice pipeline with an aligned, barge-in-aware transcript, plus a
read API and UI to inspect calls. Three services share a single SQLite database.

| Service | Port | Stack | Role |
|---|---|---|---|
| `python-backend` | 8000 | FastAPI / Python | WebSocket voice bridge → OpenAI Realtime API; **writes** transcripts |
| `transcript-api` | 3001 | Fastify / TypeScript | **Reads** transcripts from the shared DB |
| `transcript-ui` | 5173 | Vite | Frontend to browse calls |

Each service has its own README with deeper detail; this is the run guide for
the whole stack.

## Run with Docker

```bash
# 1. Provide secrets (compose auto-loads .env from this directory)
cp .env.example .env
# Edit .env and set OPENAI_API_KEY=sk-...

# 2. Build and start all three services
docker compose up --build
```

Then open the UI at http://localhost:5173, and stream a test call:

```bash
cd python-backend
python audio_client.py --file sample.wav --call-id demo-001
```

Read the transcript back via the API:

```bash
curl http://localhost:3001/calls/demo-001
curl http://localhost:3001/calls         # list all calls
```

## Notes

- `OPENAI_API_KEY` is **required** — the Python service fails fast on startup
  without it. The other env vars have defaults baked into `docker-compose.yml`.
- The three services share one SQLite file via the `db-data` volume mounted at
  `/data`. The Python service is the only writer; `transcript-api` only reads.
- `.env` is gitignored. Only `.env.example` (no secrets) is committed.
