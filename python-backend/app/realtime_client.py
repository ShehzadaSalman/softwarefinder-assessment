"""
OpenAI Realtime client (GA `gpt-realtime`, via the official OpenAI Python SDK).

Bridges audio between the caller WebSocket and OpenAI, builds the aligned
transcript in memory, and persists each utterance as it completes.

Why the SDK instead of raw websockets
--------------------------------------
The GA Realtime API is reached through `client.realtime.connect(...)`. The SDK
owns the transport (auth headers, framing, protocol version) — which removed a
whole class of fragility we hit on raw websockets (the `extra_headers` ->
`additional_headers` rename between versions). The interesting part — the
transcript state machine below — is unchanged and provider-agnostic.

GA API shape notes
------------------
- `session.update` nests audio config under `audio.input` / `audio.output`.
- `output_modalities=["audio"]` yields audio plus its transcript.
- Event names gained an `output_` segment versus the old beta API:
    response.audio.delta            -> response.output_audio.delta
    response.audio_transcript.delta -> response.output_audio_transcript.delta
    response.audio_transcript.done  -> response.output_audio_transcript.done
  The user-side events (speech_started/stopped, input transcription completed)
  and response.cancelled keep their names.

Barge-in (interruption) flow
------------------------------
When input_audio_buffer.speech_started fires while the agent is speaking:
  1. response.cancel is sent to OpenAI immediately.
  2. The current agent utterance is sealed with interrupted=True and end_ms=now.
     The text is whatever was accumulated from the transcript deltas —
     NOT the full intended sentence.
  3. The subsequent response.cancelled from OpenAI is a no-op (state already reset).

Overlap between user start_ms and agent end_ms is intentional (RULE 4):
it represents real VAD detection latency. Do not normalise it.

Latency note
-------------
OpenAI Realtime collapses STT + LLM + TTS into a single streaming pipeline so
the individual stage numbers cannot be measured accurately from the outside.
The instrumentation is in the right places; the values reflect wall-clock
deltas between observable events, not true stage latencies.
"""

import asyncio
import base64
import logging
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional

from openai import AsyncOpenAI

from .config import settings
from .models import LatencyMetrics, Utterance
from .transcript_store import TranscriptStore

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = (
    "You are a helpful voice assistant. Speak in plain conversational text only. "
    "No markdown, no bullet points, no emoji. Keep responses to one or two sentences. "
    "Spell out all numbers and acronyms in full — for example, say "
    "'one hundred thirty thousand dollars' not '$130,000', and say "
    "'A P I' not 'API'."
)


class RealtimeClient:
    def __init__(
        self,
        call_id: str,
        call_start_time: datetime,
        store: TranscriptStore,
        send_audio_to_client: Callable[[bytes], Awaitable[None]],
    ) -> None:
        self.call_id = call_id
        self.call_start_time = call_start_time
        self.store = store
        self._send_audio_to_client = send_audio_to_client

        self._client = AsyncOpenAI(api_key=settings.openai_api_key)
        self._cm: Any = None        # AsyncRealtimeConnectionManager
        self._conn: Any = None      # AsyncRealtimeConnection

        # Queue of pending user turns: each entry is {"start_ms": int, "end_ms": Optional[int]}
        # speech_started pushes, speech_stopped fills end_ms, transcription.completed pops left.
        self._pending_user_turns: deque[dict] = deque()

        # Agent utterance state
        self._agent_speaking: bool = False
        self._agent_start_ms: int = 0
        self._agent_text_acc: str = ""

        # Latency probes (reset per agent turn)
        self._stt_start_epoch: Optional[float] = None
        self._transcription_done_epoch: Optional[float] = None
        self._first_delta_epoch: Optional[float] = None
        self._first_audio_epoch: Optional[float] = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        self._cm = self._client.realtime.connect(model=settings.openai_realtime_model)
        self._conn = await self._cm.__aenter__()
        await self._send_session_update()
        logger.info("[%s] Connected to OpenAI Realtime API (%s)",
                    self.call_id, settings.openai_realtime_model)

    async def close(self) -> None:
        if self._cm is not None:
            try:
                await self._cm.__aexit__(None, None, None)
            except Exception:
                pass
            self._cm = None
            self._conn = None

    async def send_audio(self, audio_bytes: bytes) -> None:
        """Forward a PCM16 chunk from the caller to OpenAI."""
        if self._conn is None:
            return
        encoded = base64.b64encode(audio_bytes).decode()
        await self._conn.input_audio_buffer.append(audio=encoded)

    async def run_event_loop(self) -> None:
        """Consume events from OpenAI until the connection closes."""
        try:
            async for event in self._conn:
                await self._dispatch(event)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.info("[%s] OpenAI event stream ended: %s", self.call_id, exc)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _now_ms(self) -> int:
        delta = datetime.now(timezone.utc) - self.call_start_time
        return int(delta.total_seconds() * 1000)

    async def _send_session_update(self) -> None:
        await self._conn.session.update(session={
            "type": "realtime",
            "instructions": _SYSTEM_PROMPT,
            "output_modalities": ["audio"],
            "audio": {
                "input": {
                    "format": {"type": "audio/pcm", "rate": settings.sample_rate},
                    "transcription": {"model": "whisper-1"},
                    "turn_detection": {
                        "type": "server_vad",
                        "threshold": 0.5,
                        "prefix_padding_ms": 300,
                        "silence_duration_ms": 500,
                    },
                },
                "output": {
                    "format": {"type": "audio/pcm", "rate": settings.sample_rate},
                    "voice": "alloy",
                },
            },
        })

    async def _cancel_response(self) -> None:
        if self._conn is not None:
            try:
                await self._conn.response.cancel()
            except Exception:
                pass

    async def _dispatch(self, event: Any) -> None:
        t = getattr(event, "type", "")
        handlers = {
            "input_audio_buffer.speech_started": self._on_speech_started,
            "input_audio_buffer.speech_stopped": self._on_speech_stopped,
            "conversation.item.input_audio_transcription.completed": self._on_transcription_completed,
            "response.output_audio_transcript.delta": self._on_audio_transcript_delta,
            "response.output_audio.delta": self._on_audio_delta,
            "response.output_audio_transcript.done": self._on_audio_transcript_done,
            "response.cancelled": self._on_response_cancelled,
            "error": self._on_error,
        }
        handler = handlers.get(t)
        if handler:
            await handler(event)

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    async def _on_speech_started(self, event: Any) -> None:
        now_ms = self._now_ms()
        self._stt_start_epoch = time.monotonic()

        # Push a new pending user turn
        self._pending_user_turns.append({"start_ms": now_ms, "end_ms": None})
        logger.debug("[%s] speech_started at %dms (pending turns: %d)",
                     self.call_id, now_ms, len(self._pending_user_turns))

        # Barge-in: agent was speaking — cancel and seal the interrupted utterance
        if self._agent_speaking:
            await self._cancel_response()
            interrupted = Utterance(
                speaker="agent",
                text=self._agent_text_acc,
                start_ms=self._agent_start_ms,
                end_ms=now_ms,      # overlaps with user start_ms — intentional (RULE 4)
                interrupted=True,
            )
            await self.store.upsert_utterance(self.call_id, interrupted)
            logger.info("[%s] Barge-in at %dms — agent interrupted, partial text=%r",
                        self.call_id, now_ms, self._agent_text_acc)
            self._reset_agent_state()

    async def _on_speech_stopped(self, event: Any) -> None:
        now_ms = self._now_ms()
        if self._pending_user_turns:
            self._pending_user_turns[-1]["end_ms"] = now_ms
        logger.debug("[%s] speech_stopped at %dms", self.call_id, now_ms)

    async def _on_transcription_completed(self, event: Any) -> None:
        text = getattr(event, "transcript", "") or ""
        epoch_now = time.monotonic()
        now_ms = self._now_ms()

        stt_ms: Optional[int] = None
        if self._stt_start_epoch is not None:
            stt_ms = int((epoch_now - self._stt_start_epoch) * 1000)
        self._transcription_done_epoch = epoch_now

        if self._pending_user_turns:
            turn = self._pending_user_turns.popleft()
            utterance = Utterance(
                speaker="user",
                text=text,
                start_ms=turn["start_ms"],
                end_ms=turn["end_ms"] if turn["end_ms"] is not None else now_ms,
                interrupted=False,
            )
            await self.store.upsert_utterance(self.call_id, utterance)
            logger.debug("[%s] User utterance saved: %r (start=%d, end=%d)",
                         self.call_id, text, utterance.start_ms, utterance.end_ms)

        if stt_ms is not None:
            logger.info("[%s] STT transcription completed in %dms", self.call_id, stt_ms)

    async def _on_audio_transcript_delta(self, event: Any) -> None:
        delta = getattr(event, "delta", "") or ""
        epoch_now = time.monotonic()

        if not self._agent_speaking:
            self._agent_speaking = True
            self._agent_start_ms = self._now_ms()
            self._first_delta_epoch = epoch_now

        self._agent_text_acc += delta

    async def _on_audio_delta(self, event: Any) -> None:
        epoch_now = time.monotonic()

        if self._first_audio_epoch is None and self._first_delta_epoch is not None:
            self._first_audio_epoch = epoch_now

        audio_bytes = base64.b64decode(getattr(event, "delta", "") or "")
        try:
            await self._send_audio_to_client(audio_bytes)
        except Exception as exc:
            logger.warning("[%s] Could not forward audio to client: %s", self.call_id, exc)

    async def _on_audio_transcript_done(self, event: Any) -> None:
        if not self._agent_speaking:
            return
        now_ms = self._now_ms()
        completed = Utterance(
            speaker="agent",
            text=self._agent_text_acc,
            start_ms=self._agent_start_ms,
            end_ms=now_ms,
            interrupted=False,
        )
        await self.store.upsert_utterance(self.call_id, completed)
        logger.debug("[%s] Agent utterance completed: %r", self.call_id, self._agent_text_acc)
        self._log_latency()
        self._reset_agent_state()

    async def _on_response_cancelled(self, event: Any) -> None:
        # If barge-in already handled this in _on_speech_started, _agent_speaking is False.
        # Guard here handles the rare case where response.cancelled arrives without prior barge-in.
        if not self._agent_speaking:
            return
        now_ms = self._now_ms()
        cancelled = Utterance(
            speaker="agent",
            text=self._agent_text_acc,
            start_ms=self._agent_start_ms,
            end_ms=now_ms,
            interrupted=True,
        )
        await self.store.upsert_utterance(self.call_id, cancelled)
        self._reset_agent_state()

    async def _on_error(self, event: Any) -> None:
        error = getattr(event, "error", event)
        # Expected during barge-in: OpenAI often finishes generating the response
        # (server-side) before the audio finishes playing on the client, so by the
        # time we send response.cancel there is no active response left to cancel.
        # The interruption is still recorded correctly from our own agent state.
        if getattr(error, "code", None) == "response_cancel_not_active":
            logger.debug("[%s] response.cancel had no active response (expected on barge-in)",
                         self.call_id)
            return
        logger.error("[%s] OpenAI error event: %s", self.call_id, error)

    # ------------------------------------------------------------------
    # State management & latency
    # ------------------------------------------------------------------

    def _reset_agent_state(self) -> None:
        self._agent_speaking = False
        self._agent_start_ms = 0
        self._agent_text_acc = ""
        self._first_delta_epoch = None
        self._first_audio_epoch = None

    def _log_latency(self) -> None:
        m = self._compute_latency()
        stt = f"{m.stt_first_final_ms}ms" if m.stt_first_final_ms is not None else "?"
        llm = f"{m.llm_first_token_ms}ms" if m.llm_first_token_ms is not None else "?"
        tts = f"{m.tts_first_byte_ms}ms" if m.tts_first_byte_ms is not None else "?"
        v2v = f"{m.voice_to_voice_ms}ms" if m.voice_to_voice_ms is not None else "?"
        logger.info("[%s] [LATENCY] STT=%s | LLM=%s | TTS=%s | V2V=%s",
                    self.call_id, stt, llm, tts, v2v)

    def _compute_latency(self) -> LatencyMetrics:
        stt = (
            int((self._transcription_done_epoch - self._stt_start_epoch) * 1000)
            if self._stt_start_epoch and self._transcription_done_epoch
            else None
        )
        llm = (
            int((self._first_delta_epoch - self._transcription_done_epoch) * 1000)
            if self._transcription_done_epoch and self._first_delta_epoch
            else None
        )
        tts = (
            int((self._first_audio_epoch - self._first_delta_epoch) * 1000)
            if self._first_delta_epoch and self._first_audio_epoch
            else None
        )
        v2v = (
            int((self._first_audio_epoch - self._stt_start_epoch) * 1000)
            if self._stt_start_epoch and self._first_audio_epoch
            else None
        )
        return LatencyMetrics(
            stt_first_final_ms=stt,
            llm_first_token_ms=llm,
            tts_first_byte_ms=tts,
            voice_to_voice_ms=v2v,
        )
