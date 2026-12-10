import time
import wave

import numpy as np
import sounddevice as sd

import store

CACHE_DIR = store.APP_DIR / "cache"


class VoiceRec:
    """Mic se awaaz record karke 16 kHz WAV file banata hai (chat ke voice message ke liye)."""

    def __init__(self):
        self.frames = []
        self.stream = None
        self.t0 = 0.0

    def start(self):
        self.frames = []
        self.stream = sd.InputStream(samplerate=16000, channels=1, dtype="int16",
                                     blocksize=800, callback=self._cb)
        self.stream.start()
        self.t0 = time.time()

    def _cb(self, indata, frames, time_info, status):
        self.frames.append(indata[:, 0].copy())

    def elapsed(self):
        return time.time() - self.t0 if self.t0 else 0.0

    def _close(self):
        try:
            if self.stream:
                self.stream.stop()
                self.stream.close()
        except Exception:
            pass
        self.stream = None

    def cancel(self):
        self._close()
        self.frames = []

    def stop(self):
        """(path, duration_ms) lautata hai; bahut chhota ho to None."""
        self._close()
        if not self.frames:
            return None
        data = np.concatenate(self.frames)
        dur = int(len(data) / 16000 * 1000)
        if dur < 700:
            return None
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path = CACHE_DIR / f"voice_{int(time.time())}.wav"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(data.tobytes())
        return str(path), dur
