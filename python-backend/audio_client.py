"""
Fake audio client — streams a PCM16 WAV file to the voice pipeline.

Usage
-----
    python audio_client.py --file sample.wav [--call-id test-001]
                           [--server ws://localhost:8000]

The script:
  1. Opens the WAV file and reads its header to derive chunk size.
  2. Connects to ws://<server>/ws/call/<call-id>.
  3. Streams audio in 20 ms real-time chunks.
  4. Simultaneously receives and logs any audio/messages from the server.

Note: the server expects mono PCM16 at 24 000 Hz. If your WAV has different
parameters the audio will reach OpenAI in the wrong format — use
generate_test_audio.py to create a correctly spec'd file.
"""

import argparse
import asyncio
import sys
import wave
from pathlib import Path

import websockets


SAMPLE_RATE = 24_000      # Hz — must match server SAMPLE_RATE
CHANNELS = 1
SAMPLE_WIDTH = 2          # bytes (16-bit PCM)
CHUNK_MS = 20             # ms per frame
CHUNK_FRAMES = SAMPLE_RATE * CHUNK_MS // 1000          # 480 samples
CHUNK_BYTES = CHUNK_FRAMES * CHANNELS * SAMPLE_WIDTH   # 960 bytes


async def _receive_loop(ws) -> None:
    """Print control messages; discard raw audio bytes."""
    async for message in ws:
        if isinstance(message, bytes):
            sys.stdout.write(f"\r[AUDIO] received {len(message)} bytes of agent audio   ")
            sys.stdout.flush()
        else:
            print(f"\n[MSG] {message}")


async def _stream_wav(ws, wav_path: Path) -> None:
    with wave.open(str(wav_path), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()

        if n_channels != CHANNELS or sampwidth != SAMPLE_WIDTH or framerate != SAMPLE_RATE:
            print(
                f"[WARN] WAV params ({framerate} Hz, {n_channels}ch, {sampwidth*8}-bit) "
                f"differ from expected ({SAMPLE_RATE} Hz, {CHANNELS}ch, 16-bit). "
                "Audio may be misinterpreted by OpenAI.",
                file=sys.stderr,
            )
            # Derive chunk size from actual file params for correct real-time pacing
            chunk_frames = framerate * CHUNK_MS // 1000
            chunk_bytes = chunk_frames * n_channels * sampwidth
        else:
            chunk_bytes = CHUNK_BYTES

        total_sent = 0
        while True:
            pcm = wf.readframes(chunk_bytes // (n_channels * sampwidth))
            if not pcm:
                break
            await ws.send(pcm)
            total_sent += len(pcm)
            await asyncio.sleep(CHUNK_MS / 1000)

    print(f"\n[INFO] Finished streaming ({total_sent} bytes sent).")


async def run(server: str, call_id: str, wav_path: Path) -> None:
    url = f"{server}/ws/call/{call_id}"
    print(f"[INFO] Connecting to {url}")
    async with websockets.connect(url) as ws:
        print(f"[INFO] Connected. Streaming {wav_path} ...")
        receive_task = asyncio.create_task(_receive_loop(ws))
        try:
            await _stream_wav(ws, wav_path)
            # Give the server a moment to finish responding after audio ends
            await asyncio.sleep(5)
        finally:
            receive_task.cancel()
            try:
                await receive_task
            except asyncio.CancelledError:
                pass
    print("[INFO] Connection closed.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Stream a WAV file to the voice pipeline.")
    parser.add_argument("--file", required=True, help="Path to a PCM16 WAV file")
    parser.add_argument("--call-id", default=None, help="Call ID (default: auto UUID)")
    parser.add_argument("--server", default="ws://localhost:8000", help="Server base URL")
    args = parser.parse_args()

    wav_path = Path(args.file)
    if not wav_path.exists():
        print(f"[ERROR] File not found: {wav_path}", file=sys.stderr)
        sys.exit(1)

    call_id = args.call_id
    if call_id is None:
        import uuid
        call_id = str(uuid.uuid4())
        print(f"[INFO] Auto call-id: {call_id}")

    asyncio.run(run(args.server, call_id, wav_path))


if __name__ == "__main__":
    main()
