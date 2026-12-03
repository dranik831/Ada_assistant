"""Voice tools and the existing push-to-talk integration."""

from module_system import HOOK_AUDIO_RECORDER, HOOK_STARTUP, HOOK_TRANSCRIBE, ModuleContext

from .audio import AudioDevice, WindowsAudio
from .recorder import Recorder
from .rooms import VoiceRooms
from .silero_tts import SileroError, SileroTTS
from .transcribe import preload, transcribe

DESCRIPTION = "голос: запись, распознавание Whisper и озвучивание Silero"
VERSION = "1.2"
DEFAULT_ENABLED = True

__all__ = ["Recorder", "preload", "transcribe", "setup"]


def setup(ctx: ModuleContext) -> None:
    cfg = ctx.config
    device: AudioDevice = WindowsAudio()
    tts = SileroTTS()

    async def room_turn(text: str) -> None:
        await ctx.service('voice_room_turn')(text)

    rooms = VoiceRooms(room_turn)
    ctx.register_service('voice_rooms', rooms)

    def allowed() -> bool:
        return ctx.tools is not None and ctx.tools.is_live_owner_request()

    async def speak(text: str) -> str:
        route = rooms.route.get()
        if route is None and not allowed():
            return 'Озвучивание доступно только владельцу в личном чате или локальном меню.'
        if route is not None and route.used:
            return 'Ответ для этой записи уже передан на динамики комнаты.'
        try:
            wav = await tts.synthesize(
                text.strip(), cfg.setting('VOICE_TTS_SPEAKER', 'baya').strip().lower(),
            )
            if route is not None:
                await route.play(wav)
                route.used = True
                return 'Ответ передан на динамики комнаты.'
            await device.play(wav)
            return 'Текст озвучен.'
        except (OSError, ValueError, RuntimeError, ImportError) as exc:
            detail = str(exc) if isinstance(exc, SileroError) else type(exc).__name__
            return f'Не удалось озвучить текст: {detail}'

    async def listen(seconds: int | None = None) -> str:
        if rooms.route.get() is not None or not allowed():
            return 'Запись доступна только владельцу в личном чате или локальном меню.'
        try:
            if seconds is None:
                seconds = int(cfg.setting('VOICE_RECORD_SECONDS', '5'))
            if type(seconds) is not int or not 1 <= seconds <= 15:
                return 'Длительность записи должна быть целым числом от 1 до 15 секунд.'
            wav = await device.record(seconds)
            text = await transcribe(wav)
            return f'Распознанная речь: {text}' if text else 'В записи не удалось распознать речь.'
        except (OSError, ValueError, RuntimeError, ImportError) as exc:
            return f'Не удалось записать или распознать речь: {type(exc).__name__}'

    async def on_startup() -> None:
        preload()

    ctx.register_hook(HOOK_STARTUP, on_startup)
    ctx.register_hook(HOOK_TRANSCRIBE, transcribe)
    ctx.register_hook(HOOK_AUDIO_RECORDER, Recorder)
    ctx.register_tool('voice_speak', speak,
                      'Озвучить русский текст через аудиоустройство владельца. '
                      'Для комнатного голосового запроса это канал ответа в ту же комнату. '
                      'В личке и локальном меню вызывай по явной просьбе владельца.',
                      {'text': {'type': 'string'}}, required=['text'])
    ctx.register_tool('voice_listen', listen,
                      'Записать речь с аудиоустройства владельца и вернуть текст. '
                      'Вызывай только по явной просьбе владельца начать запись, один раз на запрос.',
                      {'seconds': {'type': 'integer', 'minimum': 1, 'maximum': 15}})
    ctx.register_capability(
        'voice_speak и voice_listen: озвучивание и запись по просьбе владельца. '
        'Ctrl+Alt+Space в локальном меню записывает речь и переводит её в текст.'
    )
