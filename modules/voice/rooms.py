"""Room audio routing for trusted, in-process device adapters."""
import asyncio
import io
import time
import wave
from collections import OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Protocol
from uuid import uuid4

from .transcribe import recognize

MAX_WAV = 16_000 * 2 * 15 + 4096


class RoomSpeaker(Protocol):
    async def prepare(self, playback_id: str, wav: bytes) -> None: ...
    async def start(self, playback_id: str, start_at: float) -> None: ...
    async def cancel(self, playback_id: str) -> None: ...


@dataclass
class Capture:
    recordings: dict[str, bytes] = field(default_factory=dict)
    complete: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass
class Room:
    microphones: tuple[str, ...]
    speakers: tuple[RoomSpeaker, ...]
    pending: dict[str, Capture] = field(default_factory=dict)
    completed: OrderedDict[str, None] = field(default_factory=OrderedDict)
    turn: asyncio.Lock = field(default_factory=asyncio.Lock)
    playback_ends_at: float = 0.0


@dataclass
class ReplyRoute:
    room: Room
    playback_id: str
    used: bool = False

    async def play(self, wav: bytes) -> None:
        async def send(method, *args):
            return await asyncio.gather(*(getattr(speaker, method)(self.playback_id, *args)
                                          for speaker in self.room.speakers), return_exceptions=True)

        with wave.open(io.BytesIO(wav), 'rb') as audio:
            duration = audio.getnframes() / audio.getframerate()
        await asyncio.sleep(max(0, self.room.playback_ends_at - time.monotonic()))
        try:
            async with asyncio.timeout(5):
                if any(isinstance(result, BaseException) for result in await send('prepare', wav)):
                    raise OSError('Не все динамики комнаты приняли аудио.')
            # Adapters convert this host-clock deadline to the device clock.
            start_at = time.monotonic() + 1.0
            async with asyncio.timeout(0.75):
                if any(isinstance(result, BaseException) for result in await send('start', start_at)):
                    raise OSError('Не все динамики подтвердили старт.')
            self.room.playback_ends_at = start_at + duration
        except (OSError, TimeoutError, asyncio.CancelledError):
            try:
                async with asyncio.timeout(0.5):
                    await send('cancel')
            except TimeoutError:
                pass
            raise


class VoiceRooms:
    def __init__(self, handle_turn, collect_seconds: float = 0.6):
        self.handle_turn = handle_turn
        self.collect_seconds = collect_seconds
        self.rooms: dict[str, Room] = {}
        self.microphones: dict[str, str] = {}
        self.route: ContextVar[ReplyRoute | None] = ContextVar('voice_reply_route', default=None)

    def register(self, room_id: str, microphones: tuple[str, ...], speakers: tuple[RoomSpeaker, ...]) -> None:
        microphones, speakers = tuple(microphones), tuple(speakers)
        if (not room_id or room_id in self.rooms or not 1 <= len(microphones) <= 8
                or len(set(microphones)) != len(microphones)
                or any(not mic or mic in self.microphones for mic in microphones)
                or not 1 <= len(speakers) <= 2):
            raise ValueError('Invalid or duplicate room devices')
        self.rooms[room_id] = Room(microphones, speakers)
        self.microphones.update(dict.fromkeys(microphones, room_id))

    async def submit(self, mic_id: str, capture_id: str, wav: bytes) -> None:
        room_id = self.microphones.get(mic_id)
        if room_id is None or not capture_id or len(capture_id) > 128 or len(wav) > MAX_WAV:
            raise ValueError('Invalid room recording')
        with wave.open(io.BytesIO(wav), 'rb') as audio:
            if ((audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, 16000)
                    or not 0 < audio.getnframes() <= 240000
                    or len(audio.readframes(audio.getnframes())) != 2 * audio.getnframes()):
                raise ValueError('Expected up to 15 seconds of mono PCM16 WAV at 16 kHz')
        room = self.rooms[room_id]
        if capture_id in room.completed:
            return
        if capture := room.pending.get(capture_id):
            capture.recordings.setdefault(mic_id, wav)
            if len(capture.recordings) == len(room.microphones):
                capture.complete.set()
            return
        if len(room.pending) >= 4:
            raise RuntimeError('Too many pending captures for this room')
        capture = room.pending[capture_id] = Capture({mic_id: wav})
        try:
            if len(room.microphones) > 1:
                try:
                    await asyncio.wait_for(capture.complete.wait(), self.collect_seconds)
                except TimeoutError:
                    pass
            room.completed[capture_id] = None
            if len(room.completed) > 128:
                room.completed.popitem(last=False)
            async with room.turn:
                candidates = []
                for mic in room.microphones:
                    if mic in capture.recordings:
                        try:
                            text, score = await recognize(capture.recordings[mic])
                        except (OSError, RuntimeError, ValueError, ImportError):
                            continue
                        if text:
                            candidates.append((text, score))
                if candidates:
                    text, _ = max(candidates, key=lambda item: item[1])
                    token = self.route.set(ReplyRoute(room, uuid4().hex))
                    try:
                        await self.handle_turn(text)
                    finally:
                        self.route.reset(token)
        finally:
            room.pending.pop(capture_id, None)
