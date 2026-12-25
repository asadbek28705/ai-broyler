"""Telegram qo'ng'irog'i: agent akkaunti boshliqqa (yoki xodimga) qo'ng'iroq qilib, ovozli xabar aytadi.

Hozirgi bosqich: tayyor matn -> ovoz (TTS) -> qo'ng'iroqda eshittiriladi.
Keyingi bosqich: jonli suhbat (ovozni matnga o'girish + "Yordamchi" agent + javob ovozi).
"""
from __future__ import annotations

import asyncio
import logging
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from app.config import ROOT
from app.telegram.messenger import clients

log = logging.getLogger("calls")
AUDIO_DIR = ROOT / "data" / "calls"


def _ensure_ffmpeg() -> None:
    """py-tgcalls ovoz fayllari uchun ffmpeg/ffprobe ishlatadi (serverda tizimga o'rnatiladi)."""
    import shutil
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        return
    try:
        import static_ffmpeg
        static_ffmpeg.add_paths()
    except ImportError:
        raise RuntimeError("ffmpeg topilmadi: serverda `apt install ffmpeg` yoki `pip install static-ffmpeg`")


VOICES = {"uz": "uz-UZ-SardorNeural", "uz_f": "uz-UZ-MadinaNeural", "ru": "ru-RU-DmitryNeural",
          "ru_f": "ru-RU-SvetlanaNeural"}


_UZ_CYR = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "j", "з": "z", "и": "i",
           "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
           "у": "u", "ф": "f", "х": "x", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "'", "ы": "i", "ь": "",
           "э": "e", "ю": "yu", "я": "ya", "ў": "o'", "қ": "q", "ғ": "g'", "ҳ": "h"}


def uz_latin(text: str) -> str:
    """O'zbek kirill matnini lotinga o'giradi (o'zbek neyron ovozi lotin yozuvini to'g'ri o'qiydi)."""
    out = []
    for i, ch in enumerate(text):
        lo = ch.lower()
        if lo not in _UZ_CYR:
            out.append(ch)
            continue
        r = _UZ_CYR[lo]
        if lo == "е" and (i == 0 or not text[i - 1].isalpha()):
            r = "ye"                                  # so'z boshidagi "е" - "ye"
        if ch.isupper() and r:
            r = r[0].upper() + r[1:]
        out.append(r)
    return "".join(out)


async def tts(text: str, lang: str = "uz") -> Path:
    """Matn -> ovoz fayli (Microsoft neyron ovozlari: o'zbek Sardor/Madina, rus Dmitry/Svetlana)."""
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    if lang == "uz":
        text = uz_latin(text)
    out = AUDIO_DIR / f"tts_{uuid.uuid4().hex[:8]}.mp3"
    try:
        import edge_tts
        await edge_tts.Communicate(text, VOICES.get(lang, VOICES["uz"]), rate="-5%").save(str(out))
        return out
    except Exception as e:  # noqa: BLE001
        log.warning("neyron TTS ishlamadi (%s), zaxira ovoz ishlatiladi", e)
        out = out.with_suffix(".aiff")
        subprocess.run(["say", "-v", "Milena", "-o", str(out), text], check=True, timeout=60)
        return out


def audio_duration(path: Path) -> float:
    _ensure_ffmpeg()
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, timeout=30)
    try:
        return float(out.stdout.strip())
    except ValueError:
        return 5.0


def pad_silence(path: Path, seconds: int = 900) -> Path:
    """Gapdan keyin uzun sukut qo'shadi: ovoz fayli tugasa qo'ng'iroq yopilib qolmasin (jonli suhbat uchun)."""
    _ensure_ffmpeg()
    out = path.with_name(path.stem + "_pad.mp3")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-af", f"apad=pad_dur={seconds}",
                    "-ac", "1", "-ar", "48000", "-b:a", "48k", str(out)], check=True, timeout=120)
    return out


@dataclass
class CallResult:
    user_id: int
    status: str = "calling"   # calling | answered | declined | missed | busy | failed
    detail: str | None = None
    events: list[str] = field(default_factory=list)


class VoiceCalls:
    def __init__(self):
        self.app = None
        self._results: dict[int, CallResult] = {}
        # Telegram akkaunti bir vaqtda faqat BITTA qo'ng'iroqda bo'la oladi - qo'ng'iroqlar navbat bilan
        self.line = asyncio.Lock()

    async def say_and_wait(self, user_id: int, audio: Path, ring_timeout: int = 45) -> CallResult:
        """Navbat bilan: qo'ng'iroq qilib xabarni aytadi va u tugaguncha kutadi."""
        async with self.line:
            r = await self.call(user_id, audio, ring_timeout)
            if r.status == "answered":
                await asyncio.sleep(audio_duration(audio) + 2)
            return r

    async def _ensure(self):
        if self.app is not None:
            return self.app
        if clients.userbot is None:
            raise RuntimeError("Telegram akkaunt ulanmagan")
        _ensure_ffmpeg()
        from pytgcalls import PyTgCalls, filters
        from pytgcalls.types import ChatUpdate, StreamEnded

        app = PyTgCalls(clients.userbot)

        @app.on_update(filters.stream_end())
        async def _ended(_, upd: StreamEnded):
            r = self._results.get(upd.chat_id)
            if r:
                r.events.append("stream_end")
            hook = getattr(self, "live_hook", None)
            if hook and await hook(upd.chat_id):   # jonli suhbat davom etmoqda - yopilmaydi
                return
            await asyncio.sleep(1.5)
            try:
                await app.leave_call(upd.chat_id)   # xabar tugadi - qo'ng'iroqni yakunlash
            except Exception:  # noqa: BLE001
                pass

        @app.on_update(filters.chat_update(ChatUpdate.Status.DISCARDED_CALL | ChatUpdate.Status.BUSY_CALL))
        async def _discarded(_, upd: ChatUpdate):
            end_hook = getattr(self, "live_end_hook", None)
            if end_hook:
                end_hook(upd.chat_id, "qo'ng'iroq yakunlandi")
            r = self._results.get(upd.chat_id)
            if r and r.status in ("calling", "answered"):
                busy = upd.status & ChatUpdate.Status.BUSY_CALL
                r.status = "busy" if busy else ("answered" if r.status == "answered" else "declined")
                r.events.append(str(upd.status))

        await app.start()
        self.app = app
        return app

    async def call(self, user_id: int, audio: Path, ring_timeout: int = 45) -> CallResult:
        """Qo'ng'iroq qiladi va ko'tarilsa audio eshittiradi. Natijani qaytaradi."""
        from pytgcalls.types import CallConfig, MediaStream
        app = await self._ensure()
        r = CallResult(user_id=user_id)
        self._results[user_id] = r
        try:
            # play() qo'ng'iroq qiladi va ko'tarilishini ring_timeout soniyagacha kutadi
            await app.play(user_id, MediaStream(str(audio), video_flags=MediaStream.Flags.IGNORE),
                           CallConfig(timeout=ring_timeout))
            r.status = "answered"
            r.events.append("connected")
        except asyncio.TimeoutError:
            r.status = "missed"
        except Exception as e:  # noqa: BLE001
            name = type(e).__name__
            r.status = "missed" if "Timeout" in name or "timed out" in str(e).lower() else (
                "declined" if "Discard" in name or "declin" in str(e).lower() else "failed")
            r.detail = f"{name}: {e}"
            log.warning("qo'ng'iroq: %s", r.detail)
        return r


voice = VoiceCalls()
