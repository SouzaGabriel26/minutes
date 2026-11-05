"""Removes the other participants from the mic channel when they leak in from
the speakers (no headphones).

The "them" channel is exactly what the speakers played, so it's a perfect
reference for an acoustic echo canceller (speexdsp, the same kind of
algorithm calls use). Steps for each mic segment:

1. Build the matching stretch of "them" audio from the system segments.
2. Estimate the speaker→mic delay by correlating energy envelopes.
3. Run speexdsp echo cancellation + residual echo suppression.
4. Decide with the linear canceller alone, which can only remove sound that
   matches the reference (residual suppression would also "reduce" plain mic
   noise). Only if it finds real echo, keep the fully cleaned audio, so
   headset recordings pass through untouched.

Originals are moved to audio/original/ so re-running is safe.

Usage: aec.py <meeting-folder>
"""

import array
import audioop
import ctypes
import math
import shutil
import sys
import wave
from pathlib import Path

RATE = 16_000
FRAME = 320                 # 20 ms
TAIL = 8_000                # 500 ms of echo path (room reverb + device latency)
LEAD_MS = 40                # feed the reference slightly ahead of the echo
ENVELOPE_MS = 10
MAX_DELAY_MS = 2_000
MIN_ECHO_REDUCTION_DB = 6.0
REFERENCE_ACTIVE_RMS = 300  # int16 RMS above which "them" is playing
MIN_ECHO_RMS = 100          # about -50 dBFS
NOISE_MARGIN = 4            # 12 dB above the mic's noise floor
MIN_ECHO_FRAMES = 250       # 5 s of audible echo before trusting the measurement

SPEEX_ECHO_SET_SAMPLING_RATE = 24
SPEEX_PREPROCESS_SET_DENOISE = 0
SPEEX_PREPROCESS_SET_ECHO_STATE = 24


def load_speex():
    for path in ("/opt/homebrew/lib/libspeexdsp.dylib", "/usr/local/lib/libspeexdsp.dylib"):
        if Path(path).exists():
            lib = ctypes.CDLL(path)
            lib.speex_echo_state_init.restype = ctypes.c_void_p
            lib.speex_echo_state_init.argtypes = [ctypes.c_int, ctypes.c_int]
            lib.speex_echo_cancellation.argtypes = [ctypes.c_void_p] + [ctypes.c_void_p] * 3
            lib.speex_echo_ctl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
            lib.speex_echo_state_destroy.argtypes = [ctypes.c_void_p]
            lib.speex_preprocess_state_init.restype = ctypes.c_void_p
            lib.speex_preprocess_state_init.argtypes = [ctypes.c_int, ctypes.c_int]
            lib.speex_preprocess_ctl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
            lib.speex_preprocess_run.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            lib.speex_preprocess_state_destroy.argtypes = [ctypes.c_void_p]
            return lib
    return None


def read_wav(path):
    with wave.open(str(path)) as w:
        assert w.getframerate() == RATE and w.getnchannels() == 1 and w.getsampwidth() == 2, path
        samples = array.array("h")
        samples.frombytes(w.readframes(w.getnframes()))
        return samples


def write_wav(path, samples):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(samples.tobytes())


def segment_offset(path):
    return int(path.stem.split(".", 1)[1]) * RATE // 1000


def reference_for(start, length, system_segments):
    """The system audio that played during [start, start + length) samples."""
    ref = array.array("h", bytes(2 * length))
    for offset, samples in system_segments:
        lo, hi = max(start, offset), min(start + length, offset + len(samples))
        if lo < hi:
            ref[lo - start:hi - start] = samples[lo - offset:hi - offset]
    return ref


def envelope(samples):
    step = RATE * ENVELOPE_MS // 1000
    data = samples.tobytes()
    return [math.log10(audioop.rms(data[i:i + 2 * step], 2) + 1) for i in range(0, len(data) - 2 * step, 2 * step)]


def estimate_delay(mic, ref):
    """Samples by which the echo in the mic trails the reference, or None."""
    mic_env, ref_env = envelope(mic), envelope(ref)
    n = min(len(mic_env), len(ref_env))
    max_lag = MAX_DELAY_MS // ENVELOPE_MS
    if n < 10 * max_lag:
        return None
    # Correlate up to three 60 s windows where the reference is busiest.
    window = min(n - 2 * max_lag, 6_000)
    starts = sorted(range(max_lag, n - window - max_lag + 1, window),
                    key=lambda s: -sum(ref_env[s:s + window]))[:3]
    scores = [0.0] * (2 * max_lag + 1)
    for s in starts:
        r = ref_env[s:s + window]
        r_mean = sum(r) / window
        r = [x - r_mean for x in r]
        for i, lag in enumerate(range(-max_lag, max_lag + 1)):
            m = mic_env[s + lag:s + lag + window]
            m_mean = sum(m) / window
            scores[i] += sum(a * (b - m_mean) for a, b in zip(r, m))
    best = max(range(len(scores)), key=scores.__getitem__)
    return (best - max_lag) * RATE * ENVELOPE_MS // 1000


def shifted(samples, shift):
    """samples delayed by `shift` (negative = advanced), same length."""
    n = len(samples)
    out = array.array("h", bytes(2 * n))
    if shift >= 0:
        out[shift:] = samples[:n - shift] if shift < n else array.array("h")
    else:
        out[:n + shift] = samples[-shift:]
    return out


def cancel(lib, mic, ref, suppress_residual=True):
    echo = lib.speex_echo_state_init(FRAME, TAIL)
    pre = lib.speex_preprocess_state_init(FRAME, RATE)
    rate, off = ctypes.c_int(RATE), ctypes.c_int(0)
    lib.speex_echo_ctl(echo, SPEEX_ECHO_SET_SAMPLING_RATE, ctypes.byref(rate))
    lib.speex_preprocess_ctl(pre, SPEEX_PREPROCESS_SET_DENOISE, ctypes.byref(off))
    if suppress_residual:
        lib.speex_preprocess_ctl(pre, SPEEX_PREPROCESS_SET_ECHO_STATE, ctypes.c_void_p(echo))

    usable = len(mic) - len(mic) % FRAME
    out = array.array("h", bytes(2 * len(mic)))
    out[usable:] = mic[usable:]
    mic_addr, ref_addr, out_addr = (a.buffer_info()[0] for a in (mic, ref, out))
    for i in range(0, usable, FRAME):
        byte = 2 * i
        lib.speex_echo_cancellation(echo, mic_addr + byte, ref_addr + byte, out_addr + byte)
        if suppress_residual:
            lib.speex_preprocess_run(pre, out_addr + byte)

    lib.speex_preprocess_state_destroy(pre)
    lib.speex_echo_state_destroy(echo)
    return out


def echo_reduction_db(mic, cleaned, ref):
    """Median energy removed per frame while the reference was playing and the
    mic actually picked something up. Real echo is audible energy; near-silent
    frames (a headset mic while others talk) would give meaningless ratios.
    The median ignores the minority of frames where you talk over them, which
    rightly stay in the mic."""
    step = FRAME * 2
    m, c, r = mic.tobytes(), cleaned.tobytes(), ref.tobytes()
    frames = [(audioop.rms(m[i:i + step], 2), audioop.rms(c[i:i + step], 2), audioop.rms(r[i:i + step], 2))
              for i in range(0, len(m) - step, step)]
    levels = sorted(f[0] for f in frames)
    noise_floor = levels[len(levels) // 5]
    audible = max(MIN_ECHO_RMS, NOISE_MARGIN * noise_floor)
    reductions = sorted(20 * math.log10(mic_rms / (out_rms + 1))
                        for mic_rms, out_rms, ref_rms in frames
                        if ref_rms > REFERENCE_ACTIVE_RMS and mic_rms > audible)
    if len(reductions) < MIN_ECHO_FRAMES:
        return 0.0
    return reductions[len(reductions) // 2]


def main(meeting):
    audio = Path(meeting, "audio")
    originals = audio / "original"
    system_segments = [(segment_offset(p), read_wav(p)) for p in sorted(audio.glob("them.*.wav"))]
    mic_paths = sorted(audio.glob("me.*.wav"))
    if not system_segments or not mic_paths:
        return
    lib = load_speex()
    if lib is None:
        print("speexdsp not installed, skipping echo removal (run setup.sh)", flush=True)
        return

    for path in mic_paths:
        source = originals / path.name if (originals / path.name).exists() else path
        mic = read_wav(source)
        ref = reference_for(segment_offset(path), len(mic), system_segments)
        delay = estimate_delay(mic, ref)
        if delay is None:
            print(f"{path.name}: too short to check for echo", flush=True)
            continue
        ref = shifted(ref, delay - LEAD_MS * RATE // 1000)
        reduction = echo_reduction_db(mic, cancel(lib, mic, ref, suppress_residual=False), ref)
        delay_ms = delay * 1000 // RATE
        if reduction < MIN_ECHO_REDUCTION_DB:
            print(f"{path.name}: no echo found ({reduction:.1f} dB), kept original", flush=True)
            if source != path:  # an earlier run cleaned it; restore
                shutil.move(str(source), path)
            continue
        originals.mkdir(exist_ok=True)
        if source == path:
            shutil.move(str(path), originals / path.name)
        write_wav(path, cancel(lib, mic, ref))
        print(f"{path.name}: removed echo ({reduction:.1f} dB, delay {delay_ms} ms)", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
