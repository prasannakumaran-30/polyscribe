"""Small audio helpers, written against the standard library only.

Deliberately free of numpy so that the WebSocket layer and its tests can reason
about buffering and silence without the optional Whisper dependencies installed.
"""

import array
import math

#: Bytes per sample for 16-bit mono PCM, which is what the browser sends.
BYTES_PER_SAMPLE = 2

#: Below this RMS a chunk counts as quiet. 16-bit samples run to 32768, so this
#: is a little under 1% of full scale: room noise sits below it, speech does not.
SILENCE_RMS_THRESHOLD = 280.0


def duration_seconds(pcm16: bytes, sample_rate: int) -> float:
    return len(pcm16) / BYTES_PER_SAMPLE / sample_rate


def rms(pcm16: bytes) -> float:
    """Root-mean-square amplitude of a 16-bit little-endian mono chunk."""
    if len(pcm16) < BYTES_PER_SAMPLE:
        return 0.0

    # An odd trailing byte would make array.array raise; drop it, because a half
    # sample carries no information worth keeping.
    usable = len(pcm16) - (len(pcm16) % BYTES_PER_SAMPLE)
    samples = array.array("h")
    samples.frombytes(pcm16[:usable])
    if not samples:
        return 0.0

    total = 0
    for sample in samples:
        total += sample * sample
    return math.sqrt(total / len(samples))


def is_silent(pcm16: bytes, threshold: float = SILENCE_RMS_THRESHOLD) -> bool:
    return rms(pcm16) < threshold


def to_float32_list(pcm16: bytes) -> list[float]:
    """Convert to the -1.0..1.0 range speech models expect.

    Returns a plain list; the Whisper backend turns it into a numpy array, and
    keeping that conversion there is what lets this module stay dependency-free.
    """
    usable = len(pcm16) - (len(pcm16) % BYTES_PER_SAMPLE)
    samples = array.array("h")
    samples.frombytes(pcm16[:usable])
    return [s / 32768.0 for s in samples]
