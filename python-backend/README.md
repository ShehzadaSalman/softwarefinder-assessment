# Voice AI Pipeline

Real-time voice pipeline built on top of the existing FastAPI service.
It bridges audio between a WebSocket caller and the **OpenAI Realtime API**,
producing an aligned transcript with barge-in (interruption) support.

---

## 1. How to run

### Prerequisites
- Python 3.11+
- An OpenAI API key with access to `gpt-realtime` (the GA Realtime model)

### Steps

```bash
# 1. Clone / enter the project
cd python-backend

# 2. Create and activate a virtual environment
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment
cp .env.example .env
# Edit .env and set OPENAI_API_KEY=sk-...

# 5. Start the server
python main.py
# Server listens on http://localhost:8000
```

### Run the fake client

Place a recorded WAV file at the project root (e.g. `sample.wav`). It must be
**mono PCM16 at 24 000 Hz** to match the server — see the format note below.

```bash
python audio_client.py --file sample.wav --call-id demo-001
```

> **Audio format:** the server expects mono 16-bit PCM at 24 000 Hz. If your
> recording is in a different format, convert it first, for example:
> `ffmpeg -i recording.wav -ac 1 -ar 24000 -sample_fmt s16 sample.wav`
> The client will still stream a mismatched file but will print a warning and
> OpenAI may misinterpret the audio.

### Read back the transcript

This Python service only *writes* transcripts to SQLite. Reads are served by the
separate Fastify service (`transcript-api`), which listens on port `3001` and
reads the same database file:

```bash
curl http://localhost:3001/calls/demo-001
curl http://localhost:3001/calls         # list all calls
```

---

## 2. Architecture

### Why OpenAI Realtime API instead of a chained pipeline?

A traditional voice pipeline chains three separate models:

```
PCM audio → Whisper (STT) → GPT-4o (LLM) → TTS → PCM audio
```

Each hop adds latency: a request must complete before the next begins.
End-to-end voice-to-voice typically takes 1.5–3 s this way.

The **OpenAI Realtime API** fuses all three stages into a single streaming
WebSocket session.  Text and audio tokens interleave in one response stream,
so the first audio byte can arrive before the model has finished generating
the full sentence.  Observed voice-to-voice latency drops to ~600–900 ms.

Additional benefits relevant to this use case:
- **Server-side VAD** — OpenAI detects speech start/stop, saving us from
  running a local VAD model.
- **Turn detection built in** — `server_vad` mode automatically triggers a
  response when silence is detected, removing our need to manage turn logic.
- **Barge-in via `response.cancel`** — we can abort the current response the
  moment the user starts speaking again.

### Module responsibilities

| Module | Responsibility |
|---|---|
| `app/main.py` | FastAPI app + lifespan (initialises the SQLite schema) |
| `app/router.py` | WebSocket endpoint; owns the asyncio task structure |
| `app/realtime_client.py` | OpenAI Realtime event loop; transcript state machine |
| `app/transcript_store.py` | aiosqlite persistence; upsert-safe writes |
| `app/models.py` | Pydantic types shared across modules |
| `app/config.py` | Single environment-driven settings object via pydantic-settings |
| `audio_client.py` | Standalone fake caller for manual testing |

---

## 3. Trade-offs

| Decision | Alternative | Why this way |
|---|---|---|
| Single `TranscriptStore` instance shared across connections | Per-connection instance | SQLite is append-heavy; sharing avoids per-call schema-init overhead. aiosqlite serialises writes, so no corruption risk. |
| `deque` for pending user turns | Keyed by `item_id` from the event | OpenAI's `speech_started` / `speech_stopped` events do not include item IDs. A FIFO queue is correct because Realtime API enforces turn ordering. |
| Barge-in handled in `speech_started`, `response.cancelled` is a guard | Handle only in `response.cancelled` | `speech_started` is the canonical moment we *know* the user interrupted. Acting there gives the tightest end_ms for the interrupted utterance. `response.cancelled` is a safety net. |
| Overlap in barge-in timestamps preserved as-is | Clamp user start_ms to agent end_ms | The ~100 ms overlap is real detection latency. Normalising it would lie about when events happened. |
| `openai` SDK Realtime client for the OpenAI connection | Raw `websockets` | The SDK owns the transport (auth, framing, protocol version), which eliminated version-churn bugs like the `extra_headers`->`additional_headers` rename. Our event-handling state machine stays explicit and provider-agnostic; only the plumbing is delegated. |
| GA `gpt-realtime` model + GA session/event shape | Beta `gpt-4o-realtime-preview` + beta shape | GA is the current production model. GA nests audio config under `audio.input`/`audio.output` and renames agent events to `response.output_audio*`. |
| No retry on OpenAI disconnect | Exponential-backoff reconnect | Out of scope per requirements; transcript is finalised on disconnect so no data is lost. |

---

## 4. Latency numbers

**Important caveat:** OpenAI Realtime collapses STT + LLM + TTS into one
streaming pipeline.  The individual stage numbers logged by this service
(`STT=`, `LLM=`, `TTS=`) are **wall-clock deltas between observable events**,
not true stage latencies:

- `STT` = wall time from `speech_started` to `transcription.completed`
  (includes VAD silence-padding and Whisper processing)
- `LLM` = wall time from `transcription.completed` to first transcript delta
  (in practice near-zero because Realtime starts generating before
   transcription is finalised — so this may appear as 0 or even negative)
- `TTS` = wall time from first transcript delta to first audio delta
  (usually very small; audio and text stream nearly in sync)
- `V2V` = wall time from `speech_started` to first audio byte reaching the caller

Example output from a test run against `gpt-realtime`
with a pre-recorded WAV file (not a live microphone, added network latency):

```
[demo-001] [LATENCY] STT=410ms | LLM=0ms | TTS=12ms | V2V=422ms
```

Real-world numbers with a live microphone and low-latency connection are
typically V2V ≈ 500–900 ms.

---

## 5. What to build next

1. **Reconnect on OpenAI drop** — exponential backoff, restore session state,
   replay any buffered audio so the caller doesn't notice a blip.

2. **Real phone integration** — replace `audio_client.py` with a Twilio Media
   Stream handler (`wss://`); Twilio sends μ-law 8 kHz which needs resampling
   to PCM16 24 kHz before forwarding to OpenAI.

3. **Streaming transcript webhooks** — push each `Utterance` to a caller-
   provided HTTP endpoint as it completes, rather than only persisting to SQLite.

4. **Multi-party calls** — fan a single OpenAI session across several caller
   WebSockets; or spawn one session per participant and mix transcripts.

5. **Observability** — emit OpenTelemetry spans for each pipeline stage so V2V
   latency is traceable end-to-end in Datadog / Jaeger without log scraping.

6. **Audio output file** — `audio_client.py` currently logs received bytes to
   stdout; saving them to a WAV lets a human listen to the agent response.
