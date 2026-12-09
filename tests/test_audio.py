"""Tests for the PCM helpers."""

import math
import struct

from app.stt.audio import duration_seconds, is_silent, rms, to_float32_list


def pcm(samples: list[int]) -> bytes:
    return struct.pack(f"<{len(samples)}h", *samples)


def tone(n: int, amplitude: int = 8000, period: int = 40) -> bytes:
    """A sine wave, standing in for speech."""
    return pcm([int(amplitude * math.sin(2 * math.pi * i / period)) for i in range(n)])


class TestDuration:
    def test_one_second_at_16k(self):
        assert duration_seconds(b"\x00" * 32000, 16000) == 1.0

    def test_half_second(self):
        assert duration_seconds(b"\x00" * 16000, 16000) == 0.5

    def test_empty(self):
        assert duration_seconds(b"", 16000) == 0.0


class TestRms:
    def test_silence_is_zero(self):
        assert rms(pcm([0] * 100)) == 0.0

    def test_constant_amplitude_equals_that_amplitude(self):
        assert abs(rms(pcm([1000] * 50)) - 1000.0) < 1e-6

    def test_sine_is_about_amplitude_over_root_two(self):
        value = rms(tone(4000, amplitude=10000))
        assert abs(value - 10000 / math.sqrt(2)) < 150

    def test_empty_is_zero(self):
        assert rms(b"") == 0.0

    def test_single_stray_byte_is_zero_not_a_crash(self):
        # A truncated frame is a real possibility on a socket, and an odd byte
        # count would make array.frombytes raise.
        assert rms(b"\x01") == 0.0

    def test_odd_trailing_byte_is_dropped(self):
        assert abs(rms(pcm([1000] * 10) + b"\x7f") - 1000.0) < 1e-6


class TestIsSilent:
    def test_zeros_are_silent(self):
        assert is_silent(pcm([0] * 1000))

    def test_room_noise_is_silent(self):
        assert is_silent(pcm([40, -35, 20, -15] * 250))

    def test_speech_level_is_not_silent(self):
        assert not is_silent(tone(2000, amplitude=6000))

    def test_threshold_is_adjustable(self):
        quiet_speech = tone(2000, amplitude=300)
        assert not is_silent(quiet_speech, threshold=100)
        assert is_silent(quiet_speech, threshold=5000)


class TestToFloat32:
    def test_scales_into_minus_one_to_one(self):
        values = to_float32_list(pcm([32767, -32768, 0]))
        assert values[0] < 1.0
        assert values[1] == -1.0
        assert values[2] == 0.0
        assert all(-1.0 <= v <= 1.0 for v in values)

    def test_length_matches_sample_count(self):
        assert len(to_float32_list(pcm([1] * 128))) == 128

    def test_empty_input(self):
        assert to_float32_list(b"") == []
