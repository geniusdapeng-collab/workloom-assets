"""Bounded PCM audio mastering. Does not learn or imitate a speaker's voice."""

import io
import math
import struct
import wave

import numpy as np

from .common import artifact, ensure, fields, number


def load(data):
    try:
        with wave.open(io.BytesIO(data), "rb") as source:
            channels = source.getnchannels()
            n = source.getnframes()
            rate = source.getframerate()
            ensure(
                source.getsampwidth() == 2 and channels in (1, 2) and 8000 <= rate <= 48000,
                "需要 8–48 kHz、单声道或双声道的 16 位 PCM WAV",
            )
            ensure(16 <= n <= rate * 60, "音频时长应在 16 个采样帧至 60 秒之间")
            raw = source.readframes(n)
            ensure(len(raw) == 2 * channels * n, "WAV 数据不完整")
            return rate, np.frombuffer(raw, dtype="<i2").reshape(n, channels).astype(
                np.float32
            ) / 32768
    except (wave.Error, EOFError, OSError, struct.error, OverflowError, ZeroDivisionError) as exc:
        raise ValueError("WAV 头部或媒体内容无效") from exc


def amp(db):
    return 10 ** (db / 20)


def equalize(signal, rate, low, high):
    if low == high == 0:
        return
    # Half-overlapping Hann windows eliminate circular seams at block boundaries.
    frame = 2048
    hz = np.fft.rfftfreq(frame, 1 / rate)
    shelf = low / (1 + (hz / 180) ** 4) + high * (1 - 1 / (1 + (hz / 4000) ** 4))
    curve = amp(shelf)[:, None]
    padded = np.pad(signal, ((frame, frame), (0, 0)))
    summed = np.zeros_like(padded)
    window = np.hanning(frame + 1)[:-1, None]
    for i in range(0, len(padded) - frame + 1, frame // 2):
        band = np.fft.rfft(padded[i : i + frame] * window, axis=0)
        summed[i : i + frame] += np.fft.irfft(band * curve, axis=0)
    signal[:] = summed[frame : frame + len(signal)]


def compress(signal, rate, threshold, ratio):
    if ratio == 1:
        return
    step = max(1, int(0.01 * rate))
    index = np.arange(0, len(signal), step)
    power = np.add.reduceat((signal**2).mean(axis=1), index)
    db = 10 * np.log10(np.maximum(1e-10, power / np.diff(np.append(index, len(signal)))))
    reduction = np.maximum(db - threshold, 0) * (1 - 1 / ratio)
    for i in range(1, len(index)):
        # Linked channels, one 10 ms attack block and a slower release.
        reduction[i] = max(reduction[i], reduction[i - 1] * 0.91)
    gain = amp(-np.interp(np.arange(len(signal)), index + step / 2, reduction))
    signal *= gain[:, None]


def mix(params, inputs):
    fields(
        params,
        "gainDb",
        "bedDb",
        "fadeMs",
        "lowDb",
        "highDb",
        "peakDb",
        "thresholdDb",
        "ratio",
        "room",
        "startMs",
        "endMs",
    )
    gain = number(params.get("gainDb", 0), -60, 18, "gainDb")
    bed = number(params.get("bedDb", -16), -60, 12, "bedDb")
    low = number(params.get("lowDb", 0), -12, 12, "lowDb")
    high = number(params.get("highDb", 0), -12, 12, "highDb")
    peak = number(params.get("peakDb", -1), -20, 0, "peakDb")
    threshold = number(params.get("thresholdDb", -15), -50, 0, "thresholdDb")
    ratio = number(params.get("ratio", 2), 1, 20, "ratio")
    room = number(params.get("room", 0), 0, 0.8, "room")
    rate, signal = load(inputs[0])
    start = round(rate * number(params.get("startMs", 0), 0, 60000, "startMs") / 1000)
    end = round(rate * number(params.get("endMs", 60000), 0, 60000, "endMs") / 1000)
    signal = signal[start:end]
    ensure(len(signal) >= 16, "裁切后声音不足 16 个采样帧")
    equalize(signal, rate, low, high)
    compress(signal, rate, threshold, ratio)
    signal *= amp(gain)
    if room:
        dry = signal.copy()
        for delay, decay in (
            (0.029, 0.41),
            (0.047, 0.25),
            (0.079, 0.15),
            (0.127, 0.12),
            (0.201, 0.06),
        ):
            frames = round(rate * delay)
            signal[frames:] += dry[:-frames] * room * decay
    if len(inputs) == 2:
        rate2, music = load(inputs[1])
        ensure(rate == rate2, "混音采样率必须一致")
        if signal.shape[1] < music.shape[1]:
            signal = np.repeat(signal, 2, axis=1)
        n = min(len(music), len(signal))
        signal[:n] += music[:n] * amp(bed)
    fade = min(
        len(signal) // 2, round(number(params.get("fadeMs", 60), 0, 10000, "fadeMs") * rate / 1000)
    )
    if fade:
        ramp = np.linspace(0, 1, fade, dtype=np.float32)[:, None]
        signal[:fade] *= ramp
        signal[-fade:] *= ramp[::-1]
    highest = float(np.abs(signal).max())
    ensure(highest > 1 / 32768, "结果无有效声音")
    limiter = min(1, amp(peak) / highest)
    pcm = np.rint(signal * limiter * 32767).clip(-32768, 32767).astype("<i2")
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(signal.shape[1])
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(pcm.tobytes())
    return [
        artifact(
            out.getvalue(),
            "audio/wav",
            "master",
            sampleRate=rate,
            frames=len(signal),
            channels=signal.shape[1],
            tracks=len(inputs),
            peakDbFS=20 * math.log10(highest * limiter),
            limiterDb=20 * math.log10(limiter),
        )
    ]
