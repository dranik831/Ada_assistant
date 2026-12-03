"""Audio device contract and Windows implementation."""
import asyncio
import sys
from typing import Protocol

from .recorder import DEVICE_LOCK, Recorder


class AudioDevice(Protocol):
    async def record(self, seconds: int) -> bytes:
        """Capture a mono PCM16 WAV at 16 kHz."""
        ...

    async def play(self, wav: bytes) -> None:
        """Play the supplied PCM WAV and wait for playback to finish."""
        ...


class WindowsAudio:
    async def record(self, seconds: int) -> bytes:
        recorder = Recorder()
        recorder.start()
        try:
            await asyncio.sleep(seconds)
            return recorder.stop()
        finally:
            recorder.cancel()

    async def play(self, wav: bytes) -> None:
        await asyncio.to_thread(self._play, wav)

    @staticmethod
    def _play(wav: bytes) -> None:
        if sys.platform != 'win32':
            raise OSError('Озвучивание на ПК доступно только на Windows.')
        import winsound

        if not DEVICE_LOCK.acquire(blocking=False):
            raise OSError('Уже идёт запись или воспроизведение.')
        try:
            winsound.PlaySound(wav, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        finally:
            DEVICE_LOCK.release()
