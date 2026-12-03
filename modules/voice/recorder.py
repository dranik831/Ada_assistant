"""Запись с микрофона через WinMM MCI (Windows, без внешних зависимостей)."""
import ctypes
import sys
import tempfile
import threading
from pathlib import Path

_ALIAS = "ada_mic"
DEVICE_LOCK = threading.Lock()


def _mci(command: str) -> str:
    buf = ctypes.create_unicode_buffer(256)
    err = ctypes.windll.winmm.mciSendStringW(command, buf, 256, None)
    if err:
        msg = ctypes.create_unicode_buffer(256)
        ctypes.windll.winmm.mciGetErrorStringW(err, msg, 256)
        raise OSError(msg.value or f"MCI error {err}")
    return buf.value


class Recorder:
    """Запись в WAV 16 кГц моно; start/stop вызывать из одного потока."""

    def __init__(self):
        self.active = False

    def start(self):
        if sys.platform != 'win32':
            raise OSError('Запись с ПК доступна только на Windows.')
        if not DEVICE_LOCK.acquire(blocking=False):
            raise OSError('Уже идёт запись или воспроизведение.')
        try:
            _mci(f"open new type waveaudio alias {_ALIAS}")
        except OSError:
            DEVICE_LOCK.release()
            raise
        self.active = True
        try:
            _mci(f"set {_ALIAS} bitspersample 16 channels 1 samplespersec 16000 "
                 f"bytespersec 32000 alignment 2")
            _mci(f"record {_ALIAS}")
        except OSError:
            self.cancel()
            raise

    def stop(self) -> bytes:
        if not self.active:
            raise OSError('Запись не запущена.')
        try:
            with tempfile.TemporaryDirectory(prefix='ada-voice-') as directory:
                wav = Path(directory) / 'voice.wav'
                _mci(f"stop {_ALIAS}")
                _mci(f'save {_ALIAS} "{wav}"')
                return wav.read_bytes()
        finally:
            self.cancel()

    def cancel(self):
        if not self.active:
            return
        try:
            _mci(f"close {_ALIAS}")
        finally:
            self.active = False
            DEVICE_LOCK.release()
