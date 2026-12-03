"""Voice tools and the existing push-to-talk integration."""

from module_system import HOOK_AUDIO_RECORDER, HOOK_STARTUP, HOOK_TRANSCRIBE, ModuleContext

from .audio import AudioDevice, WindowsAudio
from .recorder import Recorder
from .rime import Rime, RimeError
from .transcribe import preload, transcribe

DESCRIPTION = "голос: запись, распознавание и озвучивание через Rime"
VERSION = "1.1"
DEFAULT_ENABLED = True

__all__ = ["Recorder", "preload", "transcribe", "setup"]


def setup(ctx: ModuleContext) -> None:
    cfg = ctx.config
    device: AudioDevice = WindowsAudio()

    def allowed() -> bool:
        return ctx.tools is not None and ctx.tools.is_live_owner_request()

    async def speak(text: str) -> str:
        if not allowed():
            return 'Озвучивание доступно только владельцу в личном чате или локальном меню.'
        try:
            wav = await Rime(cfg.setting('RIME_API_KEY', '')).synthesize(
                text.strip(), cfg.setting('VOICE_TTS_LANGUAGE', 'en').strip(),
                cfg.setting('VOICE_TTS_SPEAKER', 'astra').strip(),
                float(cfg.setting('VOICE_TTS_TIME_SCALE', '1.0')),
            )
            await device.play(wav)
            return 'Текст озвучен.'
        except (OSError, ValueError, RuntimeError) as exc:
            detail = str(exc) if isinstance(exc, RimeError) else type(exc).__name__
            return f'Не удалось озвучить текст: {detail}'

    async def listen(seconds: int | None = None) -> str:
        if not allowed():
            return 'Запись доступна только владельцу в личном чате или локальном меню.'
        try:
            if seconds is None:
                seconds = int(cfg.setting('VOICE_RECORD_SECONDS', '5'))
            if type(seconds) is not int or not 1 <= seconds <= 15:
                return 'Длительность записи должна быть целым числом от 1 до 15 секунд.'
            if cfg.WHISPER_MODE == 'rime' and not cfg.setting('RIME_API_KEY', '').strip():
                return 'Укажи RIME_API_KEY в .env.'
            wav = await device.record(seconds)
            text = await transcribe(wav)
            return f'Распознанная речь: {text}' if text else 'В записи не удалось распознать речь.'
        except (OSError, ValueError, RuntimeError) as exc:
            detail = str(exc) if isinstance(exc, RimeError) else type(exc).__name__
            return f'Не удалось записать или распознать речь: {detail}'

    async def on_startup() -> None:
        preload()

    ctx.register_hook(HOOK_STARTUP, on_startup)
    ctx.register_hook(HOOK_TRANSCRIBE, transcribe)
    ctx.register_hook(HOOK_AUDIO_RECORDER, Recorder)
    ctx.register_tool('voice_speak', speak,
                      'Озвучить текст на выбранном языке через аудиоустройство владельца. '
                      'Только по явной просьбе владельца; русский в Rime Coda недоступен.',
                      {'text': {'type': 'string'}}, required=['text'])
    ctx.register_tool('voice_listen', listen,
                      'Записать речь с аудиоустройства владельца и вернуть текст. '
                      'Вызывай только по явной просьбе владельца начать запись, один раз на запрос.',
                      {'seconds': {'type': 'integer', 'minimum': 1, 'maximum': 15}})
    ctx.register_capability(
        'voice_speak и voice_listen: озвучивание и запись по просьбе владельца. '
        'Ctrl+Alt+Space в локальном меню записывает речь и переводит её в текст.'
    )
