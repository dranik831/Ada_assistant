"""Local Russian speech synthesis, independent of the audio device."""
import asyncio
import io
import logging
import threading
import wave

from settings_store import CACHE_DIR

MODEL_FILE = 'v5_2_ru.pt'
MODEL_URL = f'https://models.silero.ai/models/tts/ru/{MODEL_FILE}'
MODEL_SHA256 = '2e637606092c9947617004a19c55782e59393a368cff52a2aec5ccdaf9810ada'
SAMPLE_RATE = 24000
SPEAKERS = frozenset(('aidar', 'baya', 'eugene', 'kseniya', 'xenia'))
logger = logging.getLogger('Ada.Silero')


class SileroError(RuntimeError):
    pass


class SileroTTS:
    def __init__(self):
        self._model = None
        self._lock = threading.Lock()

    async def synthesize(self, text: str, speaker: str) -> bytes:
        if not 0 < len(text) <= 1000:
            raise SileroError('Укажи текст длиной от 1 до 1000 символов.')
        if speaker not in SPEAKERS:
            raise SileroError('Выбери голос Silero: ' + ', '.join(sorted(SPEAKERS)) + '.')
        return await asyncio.to_thread(self._synthesize, text, speaker)

    def _synthesize(self, text: str, speaker: str) -> bytes:
        import torch

        with self._lock, torch.inference_mode():
            if self._model is None:
                self._model = self._load_model(torch)
            audio = self._model.apply_tts(text=text, speaker=speaker, sample_rate=SAMPLE_RATE)
            if audio.numel() == 0:
                raise SileroError('Silero не смог озвучить этот текст.')
            pcm = (audio.detach().cpu().clamp(-1, 1) * 32767).round().to(torch.int16)
        output = io.BytesIO()
        with wave.open(output, 'wb') as wav:
            wav.setparams((1, 2, SAMPLE_RATE, 0, 'NONE', 'not compressed'))
            wav.writeframes(pcm.numpy().astype('<i2', copy=False).tobytes())
        return output.getvalue()

    @staticmethod
    def _load_model(torch):
        import hashlib

        path = CACHE_DIR / 'silero' / MODEL_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            logger.info('Загружаю русскую модель Silero v5.')
            torch.hub.download_url_to_file(MODEL_URL, str(path), hash_prefix=MODEL_SHA256, progress=False)
        with path.open('rb') as checkpoint:
            if hashlib.file_digest(checkpoint, 'sha256').hexdigest() != MODEL_SHA256:
                raise SileroError(f'Модель Silero повреждена. Удали {path.name} из кэша Silero и повтори озвучку.')
            checkpoint.seek(0)
            model = torch.package.PackageImporter(checkpoint).load_pickle('tts_models', 'model')
        model.to(torch.device('cpu'))
        return model
