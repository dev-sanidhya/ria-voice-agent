"""Audio plumbing: resampling, voice activity detection, and the call recorder."""
from __future__ import annotations

import time
import wave
from pathlib import Path

import numpy as np
import soxr
import webrtcvad

SR = 16_000  # line rate in both directions (INTERFACE.md)
BYTES_PER_MS = SR * 2 // 1000  # 32 bytes per ms, s16 mono


class Resampler:
    """Streaming PCM16 resampler (Gemini speaks 24 kHz, the line is 16 kHz)."""

    def __init__(self, src: int = 24_000, dst: int = SR):
        self.rs = soxr.ResampleStream(src, dst, 1, dtype="int16", quality="HQ")

    def __call__(self, pcm: bytes, last: bool = False) -> bytes:
        if not pcm and not last:
            return b""
        x = np.frombuffer(pcm, dtype=np.int16) if pcm else np.zeros(0, dtype=np.int16)
        return self.rs.resample_chunk(x, last=last).astype(np.int16).tobytes()


class VAD:
    """webrtcvad + an energy floor, with hysteresis. Feed arbitrary-sized chunks.

    Used for: knowing whether the caller spoke first, caller turn timestamps, the silence
    watchdog. Gemini's own server-side VAD still decides turns for the model.
    """

    FRAME = 480  # 30 ms at 16 kHz, in samples

    def __init__(self, aggressiveness: int = 2, start_ms: int = 120, end_ms: int = 700, min_rms: float = 300.0):
        self.v = webrtcvad.Vad(aggressiveness)
        self.buf = b""
        self.pos = 0  # samples consumed
        self.speaking = False
        self.voiced_run = 0
        self.unvoiced_run = 0
        self.start_frames = max(1, start_ms // 30)
        self.end_frames = max(1, end_ms // 30)
        self.min_rms = min_rms
        self.last_voice_sample = 0
        self.speech_start_sample = 0

    def feed(self, pcm: bytes) -> list[tuple[str, int]]:
        """Returns events [("start", sample_pos) | ("end", sample_pos)]."""
        events = []
        self.buf += pcm
        fb = self.FRAME * 2
        while len(self.buf) >= fb:
            frame, self.buf = self.buf[:fb], self.buf[fb:]
            x = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
            rms = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
            voiced = rms >= self.min_rms and self.v.is_speech(frame, SR)
            if voiced:
                self.voiced_run += 1
                self.unvoiced_run = 0
                self.last_voice_sample = self.pos + self.FRAME
                if not self.speaking and self.voiced_run >= self.start_frames:
                    self.speaking = True
                    self.speech_start_sample = self.pos - (self.voiced_run - 1) * self.FRAME
                    events.append(("start", max(0, self.speech_start_sample)))
            else:
                self.unvoiced_run += 1
                self.voiced_run = 0
                if self.speaking and self.unvoiced_run >= self.end_frames:
                    self.speaking = False
                    events.append(("end", self.last_voice_sample))
            self.pos += self.FRAME
        return events


class CallRecorder:
    """Builds the stereo line recording 'as heard on the line', aligned to connect time.

    Left = caller, placed by arrival time (gaps padded, so a caller who starts streaming late
    or drops packets stays aligned). Right = Ria, placed where the caller's player would play
    it: each chunk starts at max(now, end of previously queued audio). On `clear` (barge-in)
    everything queued after `now` is erased, exactly what the caller never heard.
    """

    def __init__(self, t0: float | None = None):
        self.t0 = time.monotonic() if t0 is None else t0
        self.left = bytearray()
        self.right = bytearray()
        self.play_cursor = 0  # bytes, end of Ria audio queued on the line

    def now_bytes(self, now: float | None = None) -> int:
        t = (time.monotonic() if now is None else now) - self.t0
        return max(0, int(t * SR)) * 2

    def now_ms(self, now: float | None = None) -> int:
        return self.now_bytes(now) // BYTES_PER_MS

    def caller_audio(self, pcm: bytes, now: float | None = None) -> int:
        """Append caller audio; returns the byte offset where it was placed."""
        expected_start = self.now_bytes(now) - len(pcm)
        if expected_start > len(self.left) + 100 * BYTES_PER_MS:  # >100 ms gap: pad silence
            self.left.extend(b"\x00" * (expected_start - len(self.left)))
        start = len(self.left)
        self.left.extend(pcm)
        return start

    def agent_audio(self, pcm: bytes, now: float | None = None) -> int:
        """Queue Ria audio; returns the byte offset where it starts playing."""
        start = max(self.play_cursor, self.now_bytes(now))
        end = start + len(pcm)
        if len(self.right) < end:
            self.right.extend(b"\x00" * (end - len(self.right)))
        self.right[start:end] = pcm
        self.play_cursor = end
        return start

    def clear(self, now: float | None = None) -> int:
        """Caller interrupted: drop Ria audio not yet played. Returns cut point (bytes)."""
        cut = self.now_bytes(now)
        if cut < len(self.right):
            del self.right[cut:]
        self.play_cursor = min(self.play_cursor, cut)
        return cut

    def agent_playing(self, now: float | None = None) -> bool:
        return self.play_cursor > self.now_bytes(now)

    def playback_remaining_s(self, now: float | None = None) -> float:
        return max(0, self.play_cursor - self.now_bytes(now)) / (SR * 2)

    def write_wav(self, path: Path, end_now: float | None = None) -> float:
        # line duration = connect -> end; Ria audio queued past the end was never heard
        n = max(len(self.left), self.now_bytes(end_now))
        n -= n % 2
        left = np.frombuffer(bytes(self.left[:n]).ljust(n, b"\x00"), dtype=np.int16)
        right = np.frombuffer(bytes(self.right[:n]).ljust(n, b"\x00"), dtype=np.int16)
        stereo = np.empty(left.size * 2, dtype=np.int16)
        stereo[0::2] = left
        stereo[1::2] = right
        with wave.open(str(path), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(stereo.tobytes())
        return left.size / SR
