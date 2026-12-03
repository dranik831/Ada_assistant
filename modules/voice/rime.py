"""Rime network client. Independent of local or wireless audio devices."""
import asyncio
import base64

import aiohttp

STT_URL = 'wss://stt.api.rime.ai/ws'
TTS_URL = 'https://coda.api.rime.ai/'
STT_LANGUAGES = frozenset('ar cmn de en es fr hi id it ja ko nl pt zh und'.split())
TTS_LANGUAGES = frozenset('en es fr pt de ja ar hi it nl'.split())
MAX_AUDIO_BYTES = 16 * 1024 * 1024
MAX_TEXT = 1000


class RimeError(RuntimeError):
    pass


class Rime:
    def __init__(self, api_key: str):
        self.api_key = api_key.strip()

    def _headers(self):
        if not self.api_key:
            raise RimeError('Укажи RIME_API_KEY в .env.')
        return {'Authorization': f'Bearer {self.api_key}'}

    async def transcribe(self, pcm: bytes, language: str) -> str:
        if not pcm:
            return ''
        if len(pcm) % 2 or len(pcm) > MAX_AUDIO_BYTES:
            raise RimeError('Rime STT ожидает PCM16 mono 16 кГц размером до 16 МиБ.')
        if language.lower().split('-', 1)[0] not in STT_LANGUAGES:
            raise RimeError('Rime STT не поддерживает этот язык. Для русского выбери Whisper.')

        async def send(socket):
            for offset in range(0, len(pcm), 3200):
                chunk = base64.b64encode(pcm[offset:offset + 3200]).decode('ascii')
                await socket.send_json({'audio': chunk})
            await socket.send_json({'end': {}})

        headers = self._headers()
        try:
            async with asyncio.timeout(45), aiohttp.ClientSession() as session:
                async with session.ws_connect(STT_URL, headers=headers, protocols=('rime.v1.json',)) as socket:
                    await socket.send_json({'start': {
                        'outputContract': 'STREAMING_OUTPUT_CONTRACT_REVISED_HYPOTHESES',
                        'language': language,
                    }})
                    sender = asyncio.create_task(send(socket))
                    try:
                        async for frame in socket:
                            if frame.type != aiohttp.WSMsgType.TEXT:
                                break
                            event = frame.json()
                            if 'done' in event:
                                await sender
                                return event['done'].get('text', '').strip()
                            if 'error' in event or 'cancelled' in event:
                                raise RimeError('Rime STT отклонил запись или прервал распознавание.')
                        raise RimeError('Соединение с Rime закрыто до получения текста.')
                    finally:
                        sender.cancel()
                        await asyncio.gather(sender, return_exceptions=True)
        except aiohttp.ClientResponseError as exc:
            raise RimeError(f'Rime STT: HTTP {exc.status}.') from None
        except (aiohttp.ClientError, OSError, ValueError) as exc:
            raise RimeError(f'Ошибка Rime STT ({type(exc).__name__}).') from None

    async def synthesize(self, text: str, language: str, speaker: str, time_scale: float) -> bytes:
        if not 0 < len(text) <= MAX_TEXT:
            raise RimeError(f'Укажи текст длиной от 1 до {MAX_TEXT} символов.')
        if language.lower().split('-', 1)[0] not in TTS_LANGUAGES:
            raise RimeError('Rime Coda не поддерживает этот язык, в том числе русский.')
        if not speaker or not 0.4 <= time_scale <= 2.5:
            raise RimeError('Укажи голос Rime и VOICE_TTS_TIME_SCALE от 0.4 до 2.5.')
        headers = {**self._headers(), 'Accept': 'audio/wav'}
        payload = {'text': text, 'lang': language, 'speaker': speaker,
                   'timeScaleFactor': time_scale, 'samplingRate': 24000}
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
                async with session.post(TTS_URL, headers=headers, json=payload, allow_redirects=False) as response:
                    if response.status != 200:
                        raise RimeError(f'Rime TTS: HTTP {response.status}.')
                    audio = bytearray()
                    async for chunk in response.content.iter_chunked(65536):
                        audio.extend(chunk)
                        if len(audio) > MAX_AUDIO_BYTES:
                            raise RimeError('Ответ Rime превысил лимит размера аудио.')
                    if audio[:4] != b'RIFF' or audio[8:12] != b'WAVE':
                        raise RimeError('Rime не вернул WAV.')
                    return bytes(audio)
        except (aiohttp.ClientError, OSError) as exc:
            raise RimeError(f'Ошибка Rime TTS ({type(exc).__name__}).') from None
