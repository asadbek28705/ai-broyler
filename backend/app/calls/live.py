"""Jonli suhbat qo'ng'irog'i: boshliq gapiradi -> matn (Whisper) -> javob -> o'zbekcha ovoz.

Ovoz 16 kHz mono PCM bo'laklarida keladi. Gap tugaganini sukut (0.9 s) bo'yicha aniqlaymiz.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

import numpy as np

from app.brain.roles import activity
from app.calls import intents
from app.calls.voice import audio_duration, pad_silence, tts, voice

log = logging.getLogger("calls.live")

RATE = 16000
SPEECH_RMS = 700          # (eski qat'iy chegara - diagnostika uchun)
MIN_SPEECH_RMS = 300      # gap chegarasi: fon shovqinining 3 baravari, lekin kamida shuncha
END_SILENCE = 0.9         # gapdan keyin shuncha sukut - savol tugadi
MIN_SPEECH = 0.5          # bundan qisqa - shovqin
MAX_UTTER = 20.0
BARGE_RMS = 2000           # agentning gapini bo'lish uchun ovoz balandligi
BARGE_FRAMES = 40          # ~0.4 s (kadr 10 ms)
IDLE_HANGUP = 45.0        # shuncha jimlik - xayrlashadi
MAX_CALL = 600.0
WHISPER_MODEL = "mlx-community/whisper-large-v3-turbo"


FW_MODEL = "large-v3-turbo"   # serverda (Linux, CPU): faster-whisper
_fw = None


def _faster():
    global _fw
    if _fw is None:
        import os

        from faster_whisper import WhisperModel
        _fw = WhisperModel(FW_MODEL, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 2)
    return _fw


def stt(audio) -> str:
    """Nutqni matnga o'giradi. audio: float32 massiv (16 kHz) yoki fayl yo'li.

    Mac'da - mlx-whisper (Apple GPU), serverda - faster-whisper (CPU, int8)."""
    try:
        import mlx_whisper
    except ImportError:
        mlx_whisper = None
    if mlx_whisper is not None:
        r = mlx_whisper.transcribe(audio, path_or_hf_repo=WHISPER_MODEL, language="uz", fp16=True,
                                   condition_on_previous_text=False)
        return (r.get("text") or "").strip()
    if isinstance(audio, str):
        audio = _decode_file(audio)  # faster-whisper'ning PyAV o'quvchisi yangi av bilan buzilgan
    segs, _ = _faster().transcribe(audio, language="uz", beam_size=1, vad_filter=True,
                                   condition_on_previous_text=False)
    return " ".join(s.text.strip() for s in segs).strip()


def _decode_file(path: str) -> np.ndarray:
    """Istalgan audio faylni ffmpeg bilan 16 kHz mono float32 massivga o'giradi."""
    import shutil
    import subprocess
    exe = shutil.which("ffmpeg")
    if not exe:
        import static_ffmpeg
        static_ffmpeg.add_paths()
        exe = shutil.which("ffmpeg") or "ffmpeg"
    out = subprocess.run([exe, "-nostdin", "-loglevel", "error", "-i", path, "-f", "s16le", "-ac", "1",
                          "-ar", str(16000), "-"], capture_output=True, check=True).stdout
    return np.frombuffer(out, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe(pcm: bytes) -> str:
    return stt(np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0)


def _silence_file():
    import wave
    from pathlib import Path
    p = Path(__file__).resolve().parents[3] / "data" / "calls" / "_jimlik.wav"
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(p), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(b"\x00\x00" * RATE)
    return pad_silence(p)


def _save_wav(user_id: int, pcm: bytes):
    """Qo'ng'iroqdagi har bir gapni diskka yozadi (eshitish sifatini tekshirish uchun)."""
    import wave
    from pathlib import Path
    d = Path(__file__).resolve().parents[3] / "data" / "calls"
    d.mkdir(parents=True, exist_ok=True)
    with wave.open(str(d / f"{time.strftime('%Y%m%d-%H%M%S')}-{user_id}.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm)


@dataclass
class LiveSession:
    user_id: int
    voice_name: str = "uz"
    buf: bytearray = field(default_factory=bytearray)
    in_speech: bool = False
    speech_start: float = 0.0
    last_voice: float = 0.0
    agent_speaking: bool = True
    busy: bool = False
    ever_rms: float = 0.0       # butun qo'ng'iroq davomida eng baland ovoz (0 - ovoz umuman kelmayapti)
    no_audio_since: float = 0.0
    no_audio_asked: bool = False
    silent_line: bool = False
    barge_frames: int = 0      # agent gapirayotganda odam gapirib yuborsa - agentni to'xtatamiz
    barge: bool = False
    ending: bool = False
    started: float = field(default_factory=time.time)
    last_activity: float = field(default_factory=time.time)
    transcript: list[tuple[str, str]] = field(default_factory=list)
    done: asyncio.Event = field(default_factory=asyncio.Event)
    stats_frames: int = 0
    stats_bytes: int = 0
    stats_rms: float = 0.0
    stats_device: str = "-"
    speak_until: float = 0.0
    noise: float = 150.0
    employee_id: int | None = None
    role: str = "nazoratchi"

    def feed(self, chunk: bytes) -> bytes | None:
        """Ovoz bo'lagini qabul qiladi. Savol tugagan bo'lsa - uning ovozini qaytaradi."""
        now_t = time.time()
        if self.agent_speaking and self.speak_until and now_t >= self.speak_until and not self.ending:
            self.agent_speaking = False          # agent gapini tugatdi - endi tinglaymiz
            self.last_activity = now_t
        rms = float(np.sqrt(np.mean(np.frombuffer(chunk, dtype=np.int16).astype(np.float32) ** 2))) if chunk else 0.0
        if self.agent_speaking and not self.busy and not self.ending:
            # Gapni bo'lish: odam ~0.4 s baland gapirsa, agent jim bo'ladi va uni tinglaydi
            loud = rms >= max(BARGE_RMS, self.noise * 6.0)
            self.barge_frames = self.barge_frames + 1 if loud else max(0, self.barge_frames - 2)
            if self.barge_frames >= BARGE_FRAMES:
                self.barge, self.barge_frames = True, 0
                self.agent_speaking, self.speak_until = False, now_t
                self.in_speech, self.speech_start, self.last_voice = True, now_t, now_t
                self.buf.clear()
            return None
        if self.agent_speaking or self.busy or self.ending:
            return None
        if not self.in_speech:                    # fon shovqinini o'rganamiz
            self.noise = 0.98 * self.noise + 0.02 * rms
        threshold = max(MIN_SPEECH_RMS, self.noise * 3.0)
        if rms >= threshold:
            if not self.in_speech:
                self.in_speech, self.speech_start = True, now_t
                self.buf.clear()
            self.last_voice = now_t
        if self.in_speech:
            self.buf.extend(chunk)
            long_enough = self.last_voice - self.speech_start >= MIN_SPEECH
            if (now_t - self.last_voice >= END_SILENCE and long_enough) or now_t - self.speech_start > MAX_UTTER:
                self.in_speech = False
                pcm = bytes(self.buf)
                self.buf.clear()
                return pcm
            if now_t - self.last_voice >= END_SILENCE:   # juda qisqa shovqin
                self.in_speech = False
                self.buf.clear()
        return None


class LiveCalls:
    def __init__(self):
        self.sessions: dict[int, LiveSession] = {}
        self._hooked = False
        self._warm = False
        self._warm_lock = asyncio.Lock()
        self.last_session: LiveSession | None = None

    async def talk(self, user_id: int, greeting: str, voice_name: str = "uz", employee_id: int | None = None,
                   role: str = "nazoratchi", max_wait: float = 900) -> dict:
        """Navbat bilan jonli suhbat: qo'ng'iroq tugaguncha liniyani band qiladi."""
        async with voice.line:
            r = await self.start(user_id, greeting, voice_name, employee_id=employee_id, role=role)
            if r.get("status") == "answered" and self.last_session is not None:
                try:
                    await asyncio.wait_for(self.last_session.done.wait(), max_wait)
                except asyncio.TimeoutError:
                    self.ended(user_id, "vaqt tugadi")
                r = {**r, "heard": [t for who, t in self.last_session.transcript if who == "suhbatdosh"],
                     "no_audio": self.last_session.silent_line}
            return r

    async def _hook(self):
        app = await voice._ensure()
        if self._hooked:
            return app
        from pytgcalls import filters
        from pytgcalls.types import Direction, StreamFrames

        @app.on_update(filters.stream_frame(Direction.INCOMING))
        async def _frames(_, upd: StreamFrames):
            try:
                s = self.sessions.get(upd.chat_id)
                if not s:
                    return
                s.stats_device = str(upd.device)
                for f in upd.frames:
                    s.stats_frames += 1
                    s.stats_bytes += len(f.frame)
                    if f.frame:
                        rms = float(np.sqrt(np.mean(np.frombuffer(f.frame, dtype=np.int16).astype(np.float32) ** 2)))
                        s.stats_rms = max(s.stats_rms, rms)
                        s.ever_rms = max(s.ever_rms, rms)
                    pcm = s.feed(f.frame)
                    if s.barge:
                        s.barge = False
                        log.info("Suhbatdosh gapni bo'ldi - agent jim bo'lib tinglayapti")
                        asyncio.create_task(self._hush(s))
                    if pcm:
                        asyncio.create_task(self._handle(s, pcm))
            except Exception:  # noqa: BLE001
                log.exception("ovoz bo'lagini qayta ishlashda xato")

        voice.live_hook = self._on_stream_end
        voice.live_end_hook = self.ended
        self._hooked = True
        return app

    async def _on_stream_end(self, chat_id: int) -> bool:
        """Agent gapirib bo'ldi. True - qo'ng'iroqni davom ettirish (yopmaslik)."""
        s = self.sessions.get(chat_id)
        if not s:
            return False
        if s.ending:
            return False
        s.agent_speaking = False
        s.last_activity = time.time()
        return True

    async def _active(self, user_id: int) -> bool:
        app = await voice._ensure()
        return user_id in await app.calls

    def ended(self, chat_id: int, why: str):
        """Qo'ng'iroq tugadi (boshliq qo'yib qo'ydi yoki uzildi) - sessiya yopiladi, qayta terilmaydi."""
        s = self.sessions.pop(chat_id, None)
        if s:
            s.ending = True
            log.info("Qo'ng'iroq tugadi (%s). Suhbat: %s", why, s.transcript)
            s.done.set()

    async def _hush(self, s: LiveSession):
        """Agentning ovozini to'xtatish (jimlik qo'yiladi, qo'ng'iroq uzilmaydi)."""
        from pytgcalls.types import MediaStream
        try:
            app = await voice._ensure()
            await app.play(s.user_id, MediaStream(str(await asyncio.to_thread(_silence_file)),
                                                  video_flags=MediaStream.Flags.IGNORE))
        except Exception:  # noqa: BLE001
            log.exception("agent ovozini to'xtatib bo'lmadi")

    async def _say(self, s: LiveSession, text: str):
        from pytgcalls.types import MediaStream
        app = await voice._ensure()
        if not await self._active(s.user_id):   # qo'ng'iroq tugagan - qayta TERMAYMIZ
            self.ended(s.user_id, "faol qo'ng'iroq yo'q")
            return
        s.agent_speaking = True
        audio = await tts(text, s.voice_name)
        dur = await asyncio.to_thread(audio_duration, audio)
        padded = await asyncio.to_thread(pad_silence, audio)
        await app.play(s.user_id, MediaStream(str(padded), video_flags=MediaStream.Flags.IGNORE))
        s.speak_until = time.time() + dur + 0.3

    async def _handle(self, s: LiveSession, pcm: bytes):
        s.busy = True
        try:
            t0 = time.time()
            if len(pcm) / 2 / RATE >= 1.0 and not s.ending:
                await self._say(s, "Xo'p, bir soniya.")       # eshitganini darhol bildiradi (tanish sekin)
            await asyncio.to_thread(_save_wav, s.user_id, pcm)
            text = await asyncio.to_thread(transcribe, pcm)
            log.info("BOSHLIQ (%.1f s ovoz, %.1f s tanildi): %s", len(pcm) / 2 / RATE, time.time() - t0, text)
            if not text or len(text) < 2:
                if len(pcm) / 2 / RATE >= 1.0 and not s.ending:
                    await self._say(s, "Kechirasiz, yaxshi eshitmadim. Iltimos, qaytadan aytib bering.")
                return
            s.transcript.append(("suhbatdosh", text))
            await self._remember_heard(s, text)
            reply, end = await self._think(s, text)
            if not reply:
                return
            log.info("AGENT: %s", reply)
            s.transcript.append(("agent", reply))
            await activity("tool", f"qo'ng'iroq: \"{text[:80]}\" -> {reply[:120]}", agent="yordamchi")
            s.ending = end
            s.last_activity = time.time()
            await self._say(s, reply)
        except Exception:  # noqa: BLE001
            log.exception("jonli suhbat xatosi")
        finally:
            s.busy = False

    async def _remember_heard(self, s: LiveSession, text: str):
        """Qo'ng'iroqda aytilgan gap ham "javob berdi" deb hisoblanadi (Telegramdagi xabar kabi)."""
        from app.db import session
        from app.models import InboundMessage
        async with session() as db:
            db.add(InboundMessage(tg_chat_id=s.user_id, tg_message_id=0, tg_user_id=s.user_id,
                                  employee_id=s.employee_id, text=f"📞 [qo'ng'iroqda] {text}"))

    async def _think(self, s: LiveSession, text: str) -> tuple[str, bool]:
        """Erkin suhbat: Claude agenti (kalit bo'lsa). Kalitsiz - oddiy kalit so'zlar."""
        from app.config import settings
        if not settings().anthropic_api_key:
            return await intents.answer(text)
        t = intents.norm(text)
        bye = intents.has(t, "xayr", "rahmat", "bo'ldi", "boldi", "tamom", "спасибо", "пока") and len(t.split()) <= 6
        from app.brain import agent
        from app.brain.tools import Ctx
        from app.db import session
        from app.models import Employee
        async with session() as db:
            emp = await db.get(Employee, s.employee_id) if s.employee_id else None
        ctx = Ctx(chat_id=s.user_id, sender=emp, voice=True)
        await agent.run(f"Telefon qo'ng'irog'ida {emp.full_name if emp else 'suhbatdosh'} dedi: \"{text}\""
                        + (" (u xayrlashyapti - qisqa xayrlashing)" if bye else ""), ctx, role=s.role)
        reply = " ".join(x for x in ctx.sent if not x.startswith("[")).strip()
        if bye and not reply:
            reply = "Rahmat, yaxshi kun! Xayr."
        return reply, bye

    async def opening_line(self, user_id: int, employee_id: int | None, purpose: str, role: str = "nazoratchi") -> str:
        """Qo'ng'iroq boshidagi gapni agent o'zi tuzadi (kim, nega qo'ng'iroq qilyapti, birinchi savol)."""
        from app.config import settings
        if not settings().anthropic_api_key:
            return purpose
        from app.brain import agent
        from app.brain.tools import Ctx
        from app.db import session
        from app.models import Employee
        async with session() as db:
            emp = await db.get(Employee, employee_id) if employee_id else None
        ctx = Ctx(chat_id=user_id, sender=emp, voice=True)
        await agent.run(f"Siz {emp.full_name if emp else 'suhbatdosh'}ga Telegram orqali qo'ng'iroq qildingiz va u "
                        f"telefonni ko'tardi. Maqsad: {purpose}. Juda qisqa gapiring (jami 20 so'zdan "
                        f"oshmasin): salom, kimligingiz bir necha so'zda, keyin darhol bitta savol. Uzun tushuntirmang.", ctx, role=role)
        return " ".join(ctx.sent).strip() or purpose

    async def start(self, user_id: int, greeting: str, voice_name: str = "uz", employee_id: int | None = None,
                    role: str = "nazoratchi") -> dict:
        from pytgcalls.types import RecordStream
        from pytgcalls.types.raw import AudioParameters
        app = await self._hook()
        # Whisper modelini oldindan xotiraga yuklash (aks holda birinchi javob 20 s kechikadi) - bir marta
        async with self._warm_lock:
            if not self._warm:
                await asyncio.to_thread(transcribe, b"\x00\x00" * RATE)
                self._warm = True
        s = LiveSession(user_id=user_id, voice_name=voice_name, employee_id=employee_id, role=role)
        self.sessions[user_id] = s
        audio = await tts(greeting, voice_name)
        dur = await asyncio.to_thread(audio_duration, audio)
        padded = await asyncio.to_thread(pad_silence, audio)
        r = await voice.call(user_id, padded, ring_timeout=45)
        s.speak_until = time.time() + dur + 0.3
        self.last_session = s
        if r.status != "answered":
            self.sessions.pop(user_id, None)
            return {"status": r.status, "detail": r.detail}
        await app.record(user_id, RecordStream(audio=True, audio_parameters=AudioParameters(RATE, 1)))
        s.transcript.append(("agent", greeting))
        asyncio.create_task(self._watch(s))
        return {"status": "answered"}

    async def _watch(self, s: LiveSession):
        """Uzoq jimlik yoki juda uzoq qo'ng'iroqda xayrlashib yopadi."""
        app = await voice._ensure()
        tick = 0
        while s.user_id in self.sessions:
            await asyncio.sleep(2)
            tick += 1
            if not await self._active(s.user_id):
                self.ended(s.user_id, "boshliq qo'yib qo'ydi")
                break
            if tick % 3 == 0:   # har 6 soniyada diagnostika
                log.info("OVOZ: %s bo'lak (%s), %s bayt, eng baland %.0f (chegara %s), agent gapiryapti=%s, band=%s",
                         s.stats_frames, s.stats_device, s.stats_bytes, s.stats_rms, SPEECH_RMS,
                         s.agent_speaking, s.busy)
                s.stats_frames = s.stats_bytes = 0
                s.stats_rms = 0.0
            # Ovoz umuman kelmayapti (mikrofon o'chiq yoki aloqa yomon) - so'raymiz, bo'lmasa yopib, yozamiz
            if not s.ending and not s.agent_speaking and s.ever_rms < 1:
                if not s.no_audio_since:
                    s.no_audio_since = time.time()
                elif not s.no_audio_asked and time.time() - s.no_audio_since > 6:
                    s.no_audio_asked = True
                    await self._say(s, "Allo, meni eshityapsizmi? Ovozingiz menga kelmayapti.")
                    s.no_audio_since = time.time() + 4
                elif s.no_audio_asked and time.time() - s.no_audio_since > 10:
                    s.silent_line, s.ending = True, True
                    await self._say(s, "Ovozingiz kelmayapti. Sizga Telegramda yozaman. Xayr.")
            idle = time.time() - s.last_activity
            if not s.ending and not s.agent_speaking and not s.busy and not s.in_speech and (
                    idle > IDLE_HANGUP or time.time() - s.started > MAX_CALL):
                s.ending = True
                await self._say(s, "Savollar bo'lmasa, xayr. Yaxshi kun!")
            if s.ending and time.time() >= s.speak_until:
                await asyncio.sleep(1)
                try:
                    await app.leave_call(s.user_id)
                except Exception:  # noqa: BLE001
                    pass
                self.sessions.pop(s.user_id, None)
                log.info("Suhbat yakunlandi: %s", s.transcript)
                s.done.set()


live = LiveCalls()
