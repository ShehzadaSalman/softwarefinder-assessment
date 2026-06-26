from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel


class Utterance(BaseModel):
    speaker: Literal["user", "agent"]
    text: str
    start_ms: int
    end_ms: int
    interrupted: bool = False


class CallTranscript(BaseModel):
    call_id: str
    start_time: datetime
    duration_ms: int
    utterances: list[Utterance]


class LatencyMetrics(BaseModel):
    stt_first_final_ms: Optional[int] = None
    llm_first_token_ms: Optional[int] = None
    tts_first_byte_ms: Optional[int] = None
    voice_to_voice_ms: Optional[int] = None
