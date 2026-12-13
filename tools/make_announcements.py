"""Busy aur no-answer ki announcements (company jaisi awaaz + peeche music) banata hai."""
import asyncio
import io
import os
import wave

import av
import edge_tts
import numpy as np

RATE = 16000
HI = "hi-IN-SwaraNeural"
EN = "en-IN-NeerjaNeural"
OUT_DIRS = ["app/src/main/res/raw", "windows/assets"]

LINES = {
    "busy": [
        (HI, "आपके द्वारा डायल किया गया नंबर अभी व्यस्त है। कृपया कुछ समय बाद प्रयास करें।"),
        (EN, "The number you have dialled is currently busy. Please try again later."),
    ],
    "noanswer": [
        (HI, "आप जिस व्यक्ति से संपर्क करना चाहते हैं, वे अभी व्यस्त हैं और कॉल का उत्तर नहीं दे रहे हैं। "
             "कृपया कुछ समय बाद प्रयास करें।"),
        (EN, "The person you are calling is busy and is not answering your call. Please try again later."),
    ],
}


def decode(data: bytes) -> np.ndarray:
    c = av.open(io.BytesIO(data))
    rs = av.AudioResampler(format="s16", layout="mono", rate=RATE)
    out = []
    for fr in c.decode(audio=0):
        for f in rs.resample(fr):
            out.append(f.to_ndarray().reshape(-1))
    try:
        for f in rs.resample(None):
            out.append(f.to_ndarray().reshape(-1))
    except Exception:
        pass
    c.close()
    if not out:
        return np.zeros(1600, np.float32)
    return np.concatenate(out).astype(np.float32) / 32768.0


async def speak(text: str, voice: str) -> np.ndarray:
    data = b""
    async for ch in edge_tts.Communicate(text, voice, rate="-6%").stream():
        if ch["type"] == "audio":
            data += ch["data"]
    if not data:
        raise RuntimeError("edge-tts se awaaz nahi mili")
    return decode(data)


def silence(sec: float) -> np.ndarray:
    return np.zeros(int(RATE * sec), np.float32)


def music(seconds: float) -> np.ndarray:
    """Halki corporate hold-music: soft pad + chhoti arpeggio (C - Am - F - G)."""
    n = int(RATE * seconds)
    out = np.zeros(n, np.float64)
    chords = [
        [261.63, 329.63, 392.00],
        [220.00, 261.63, 329.63],
        [174.61, 220.00, 261.63],
        [196.00, 246.94, 293.66],
    ]
    step = 2.0
    i = 0
    while True:
        s = int(i * step * RATE)
        if s >= n:
            break
        e = min(n, int((i + 1) * step * RATE))
        ch = chords[i % 4]
        tt = np.arange(e - s) / RATE
        env = np.minimum(1.0, tt / 0.3) * np.minimum(1.0, (step - tt) / 0.4)
        pad = np.zeros(e - s)
        for f in ch:
            pad += np.sin(2 * np.pi * f * tt) * 0.5 + np.sin(2 * np.pi * f * 1.003 * tt) * 0.3
        out[s:e] += pad / len(ch) * env * 0.5
        for k in range(8):
            ns = s + int(k * 0.25 * RATE)
            if ns >= e:
                break
            ne = min(e, ns + int(0.6 * RATE))
            nt = np.arange(ne - ns) / RATE
            f = ch[k % 3] * 2
            out[ns:ne] += np.sin(2 * np.pi * f * nt) * np.exp(-nt * 5) * 0.22
        i += 1
    peak = np.max(np.abs(out))
    return (out / peak if peak > 0 else out).astype(np.float32)


async def build(name: str) -> np.ndarray:
    parts = [silence(1.2)]
    for voice, text in LINES[name]:
        parts.append(await speak(text, voice))
        parts.append(silence(0.7))
    parts.append(silence(1.8))
    voice = np.concatenate(parts)
    n = len(voice)
    bed = music(n / RATE)
    bed = np.pad(bed, (0, max(0, n - len(bed))))[:n]
    fade = int(1.5 * RATE)
    bed[-fade:] *= np.linspace(1.0, 0.0, fade)
    mix = voice * 0.95 + bed * 0.17
    peak = np.max(np.abs(mix))
    if peak > 0.95:
        mix = mix / peak * 0.95
    return (mix * 32767).astype(np.int16)


def write(path: str, pcm: np.ndarray) -> None:
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())


def main() -> None:
    for d in OUT_DIRS:
        os.makedirs(d, exist_ok=True)
    for name in LINES:
        pcm = asyncio.run(build(name))
        for d in OUT_DIRS:
            write(os.path.join(d, f"ann_{name}.wav"), pcm)
        print(f"ann_{name}.wav bana ({len(pcm) / RATE:.1f} sec)")


if __name__ == "__main__":
    main()
