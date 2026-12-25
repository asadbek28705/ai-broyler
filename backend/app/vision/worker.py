"""Kamera va tarozi xizmati. Fermadagi kompyuterda (afzal NVIDIA GPU bilan) ishlaydi.

- RTSP kameralarni o'qiydi, YOLO bilan odam/mashinani aniqlaydi, hodisalarni serverga yuboradi;
- jonli ko'rinish: kadrga "ISHLAYAPTI" (yashil) / "XODIM JOYIDA YO'Q · 12 DAQIQA" (qizil) chizib panelga yuboradi;
- tarozi indikatorini (TCP yoki COM-port) o'qiydi, og'irlik barqarorlashganda kameradan rasm oladi,
  rasmga tonnani muhrlaydi va serverga yuboradi.
Video internetga chiqmaydi - faqat hodisalar va kichik kadrlar.

    python -m app.vision.worker
"""
from __future__ import annotations

import json
import logging
import socket
import threading
import time
from datetime import datetime
from pathlib import Path
from queue import Queue
from urllib.parse import parse_qs, urlparse

import httpx

from app.config import load_yaml, policy, settings
from app.vision.geometry import LineCounter, ZoneTimer, in_time_range, point_in_polygon
from app.vision.scale_logic import StableWeight, parse_weight

log = logging.getLogger("vision")

PERSON, CAR, BUS, TRUCK = 0, 2, 5, 7
VEHICLES = {CAR, BUS, TRUCK}
GREEN, RED, ORANGE, YELLOW, WHITE, BLACK = (60, 200, 60), (40, 40, 230), (0, 140, 255), (0, 220, 255), (255,) * 3, (0,) * 3

# kamera_id -> oxirgi xom kadr (tarozi rasmi uchun)
FRAMES: dict[str, object] = {}
# tarozi_id -> joriy og'irlik (jonli ko'rinishga yozish uchun)
SCALE_NOW: dict[str, float] = {}


# ======================================================================= serverga yuborish
class Uplink(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.q: Queue = Queue()
        s = settings()
        self.base = s.vision_api_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {s.api_token}"}

    def run(self):
        with httpx.Client(timeout=20) as c:
            while True:
                kind, payload = self.q.get()
                for attempt in range(5):
                    try:
                        if kind == "event":
                            c.post(self.base + "/api/vision/event", json=payload, headers=self.headers).raise_for_status()
                        elif kind == "scale":
                            data, jpeg = payload
                            files = {"photo": ("scale.jpg", jpeg, "image/jpeg")} if jpeg else None
                            c.post(self.base + "/api/scale/reading", data=data, files=files,
                                   headers=self.headers).raise_for_status()
                        break
                    except Exception as e:  # noqa: BLE001
                        log.warning("yuborilmadi (%s): %s", attempt, e)
                        time.sleep(2 ** attempt)

    def emit(self, **ev):
        ev.setdefault("ts", datetime.now().isoformat(timespec="seconds"))
        log.info("EVENT %s", {k: v for k, v in ev.items() if k != "snapshot_path"})
        self.q.put(("event", ev))

    def live(self, client: httpx.Client, cam_id: str, jpeg: bytes, state: dict):
        """Jonli kadr - navbatsiz, yo'qolsa ham mayli."""
        try:
            client.post(f"{self.base}/api/vision/live/{cam_id}", headers=self.headers,
                        files={"frame": ("f.jpg", jpeg, "image/jpeg")}, data={"state": json.dumps(state)})
        except Exception:  # noqa: BLE001
            pass


def _snapshot(frame, cam_id: str, kind: str) -> str:
    import cv2

    d = Path(settings().snapshots_dir)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{cam_id}_{kind}_{datetime.now():%Y%m%d_%H%M%S}.jpg"
    cv2.imwrite(str(p), frame)
    return str(p)


def label(img, text: str, x: int, y: int, bg, fg=WHITE, scale: float = 0.6):
    import cv2

    font = cv2.FONT_HERSHEY_DUPLEX
    (tw, th), base = cv2.getTextSize(text, font, scale, 1)
    y = max(th + 8, y)
    cv2.rectangle(img, (x, y - th - 8), (x + tw + 10, y + base - 2), bg, -1)
    cv2.putText(img, text, (x + 5, y - 4), font, scale, fg, 1, cv2.LINE_AA)


# ======================================================================= kamera
class CameraWorker(threading.Thread):
    def __init__(self, cfg: dict, up: Uplink, model_path: str):
        super().__init__(daemon=True, name=cfg["id"])
        self.cfg = cfg
        self.up = up
        self.model_path = model_path
        self.fps = cfg.get("fps", 5)
        self.counters: dict[str, LineCounter] = {}
        self.desks: dict[str, ZoneTimer] = {}
        self.alert_cooldown: dict[str, float] = {}
        self.loiter_seen: dict[int, float] = {}
        self.visitor_buffer = 0
        self.last_flush = time.time()
        self.last_live = 0.0
        self.live_client = httpx.Client(timeout=5)

    def _scale(self, pts, w, h):
        return [(x * w, y * h) if x <= 1 and y <= 1 else (x, y) for x, y in pts]

    def _cooldown(self, key: str, sec: float = 300) -> bool:
        t = time.time()
        if t - self.alert_cooldown.get(key, 0) < sec:
            return False
        self.alert_cooldown[key] = t
        return True

    def run(self):
        import cv2
        from ultralytics import YOLO

        model = YOLO(self.model_path)
        cam_id = self.cfg["id"]
        while True:
            url = self.cfg["url"]
            src = int(url) if str(url).isdigit() else url  # 0 = kompyuterning o'z kamerasi
            cap = cv2.VideoCapture(src)
            if not cap.isOpened():
                log.error("[%s] kameraga ulanib bo'lmadi, 10s dan keyin qayta", cam_id)
                time.sleep(10)
                continue
            log.info("[%s] ulandi (%s)", cam_id, self.cfg.get("zone_name"))
            interval = 1.0 / self.fps
            last = 0.0
            fails = 0
            while True:
                if not cap.grab():
                    fails += 1
                    if fails > 50:  # qisqa uzilishlarga chidaymiz, uzoq bo'lsa qayta ulanamiz
                        log.warning("[%s] oqim uzildi - qayta ulanish", cam_id)
                        break
                    time.sleep(0.05)
                    continue
                fails = 0
                if time.time() - last < interval:
                    continue
                last = time.time()
                ok, frame = cap.retrieve()
                if not ok:
                    break
                FRAMES[cam_id] = frame
                try:
                    res = model.track(frame, persist=True, verbose=False, classes=[PERSON, CAR, BUS, TRUCK],
                                      conf=self.cfg.get("conf", 0.4), tracker="bytetrack.yaml")[0]
                    self.process(frame, res)
                except Exception:  # noqa: BLE001
                    log.exception("[%s] tahlil xatosi", cam_id)
            cap.release()
            time.sleep(3)

    def process(self, frame, res):
        h, w = frame.shape[:2]
        cfg = self.cfg
        cam_id = cfg["id"]
        now_t = time.time()
        hhmm = datetime.now().strftime("%H:%M")
        dets = []
        if res.boxes is not None and res.boxes.id is not None:
            for box, tid, cls in zip(res.boxes.xyxy.tolist(), res.boxes.id.int().tolist(),
                                     res.boxes.cls.int().tolist(), strict=False):
                x1, y1, x2, y2 = box
                dets.append({"id": tid, "cls": cls, "box": (int(x1), int(y1), int(x2), int(y2)),
                             "foot": ((x1 + x2) / 2, y2), "center": ((x1 + x2) / 2, (y1 + y2) / 2)})
        persons = [d for d in dets if d["cls"] == PERSON]
        vehicles = [d for d in dets if d["cls"] in VEHICLES]
        after_hours = policy().get("vision", {}).get("after_hours", "19:00-07:00")

        # --- 1. Chiziq: do'kon eshigi (odam), darvoza (mashina)
        for ln in cfg.get("lines", []):
            key = ln["name"]
            if key not in self.counters:
                pts = self._scale(ln["points"], w, h)
                self.counters[key] = LineCounter((pts[0], pts[1]), in_sign=ln.get("in_sign", 1))
            counter = self.counters[key]
            for d in (vehicles if ln.get("object") == "vehicle" else persons):
                direction = counter.update(d["id"], d["foot"])
                if not direction:
                    continue
                if ln.get("object") == "vehicle":
                    if direction == "out":
                        self.up.emit(camera_id=cam_id, zone=key, kind="vehicle_out", severity="warn",
                                     snapshot_path=_snapshot(frame, cam_id, "vehicle"), details="Darvozadan mashina chiqdi")
                    else:
                        self.up.emit(camera_id=cam_id, zone=key, kind="vehicle_in")
                elif direction == "in":
                    self.visitor_buffer += 1
                    if ln.get("alert_after_hours") and in_time_range(hhmm, after_hours) and self._cooldown(f"ah_{key}", 120):
                        self.up.emit(camera_id=cam_id, zone=key, kind="after_hours", severity="alert",
                                     snapshot_path=_snapshot(frame, cam_id, "afterhours"),
                                     details="Ish vaqtidan tashqari kirish")
        if self.visitor_buffer and now_t - self.last_flush > 60:
            self.up.emit(camera_id=cam_id, zone=cfg.get("zone_name", cam_id), kind="visitor_in", count=self.visitor_buffer)
            self.visitor_buffer = 0
            self.last_flush = now_t

        # --- 2. Ish stollari
        absent_after = settings().desk_absence_alert_min * 60
        desk_state = []
        for desk in cfg.get("desks", []):
            zone = desk["zone"]
            poly = self._scale(desk["polygon"], w, h)
            timer = self.desks.setdefault(zone, ZoneTimer(desk.get("absent_after_sec", absent_after)))
            inside = [d for d in persons if point_in_polygon(d["center"], poly)]
            change = timer.update(bool(inside), now_t)
            if change == "absent":
                self.up.emit(camera_id=cam_id, zone=zone, kind="desk_absent", severity="warn",
                             duration_sec=int(now_t - (timer.absent_since or now_t)))
            elif change == "present":
                self.up.emit(camera_id=cam_id, zone=zone, kind="desk_present")
            gone_min = int((now_t - timer.last_seen) // 60) if (not inside and timer.last_seen) else 0
            desk_state.append({"zone": zone, "label": desk.get("label"), "occupied": bool(inside),
                               "away_min": gone_min, "poly": poly, "persons": inside})

        # --- 3. Taqiqlangan zonalar
        restricted_state = []
        for rz in cfg.get("restricted", []):
            poly = self._scale(rz["polygon"], w, h)
            allowed = rz.get("allowed_hours")
            active = not (allowed and in_time_range(hhmm, allowed))
            inside = [d for d in persons if point_in_polygon(d["foot"], poly)] if active else []
            restricted_state.append((rz["name"], poly, active, inside))
            if inside and self._cooldown(f"rz_{rz['name']}", rz.get("cooldown_sec", 300)):
                self.up.emit(camera_id=cam_id, zone=rz["name"], kind="restricted_zone", severity="alert",
                             count=len(inside), snapshot_path=_snapshot(frame, cam_id, "restricted"),
                             details=f"{len(inside)} kishi ruxsatsiz vaqtda zonada")

        # --- 4. Uzoq turib qolish
        if cfg.get("detect_loitering"):
            loiter_sec = cfg.get("loitering_sec") or policy().get("vision", {}).get("loitering_sec", 300)
            ids = {d["id"] for d in persons}
            for d in persons:
                self.loiter_seen.setdefault(d["id"], now_t)
                if now_t - self.loiter_seen[d["id"]] > loiter_sec and self._cooldown(f"lo_{d['id']}", 900):
                    self.up.emit(camera_id=cam_id, zone=cfg.get("zone_name"), kind="loitering", severity="alert",
                                 snapshot_path=_snapshot(frame, cam_id, "loiter"),
                                 details=f"{int(loiter_sec // 60)}+ daqiqa bir joyda turibdi")
            for tid in list(self.loiter_seen):
                if tid not in ids:
                    del self.loiter_seen[tid]

        # --- 5. Olomon
        crowd = cfg.get("crowd_threshold")
        if crowd and len(persons) >= crowd and self._cooldown("crowd", 600):
            self.up.emit(camera_id=cam_id, zone=cfg.get("zone_name"), kind="crowd", severity="warn",
                         count=len(persons), snapshot_path=_snapshot(frame, cam_id, "crowd"))

        # --- 6. Jonli ko'rinish
        if now_t - self.last_live >= settings().live_preview_sec:
            self.last_live = now_t
            self.send_live(frame, persons, vehicles, desk_state, restricted_state)

    def send_live(self, frame, persons, vehicles, desk_state, restricted_state):
        import cv2
        import numpy as np

        img = frame.copy()
        cam_id = self.cfg["id"]
        used = set()
        for ds in desk_state:
            pts = np.array(ds["poly"], dtype=np.int32)
            name = f" - {ds['label']}" if ds.get("label") else ""
            if ds["occupied"]:
                for d in ds["persons"]:
                    x1, y1, x2, y2 = d["box"]
                    used.add(d["id"])
                    cv2.rectangle(img, (x1, y1), (x2, y2), GREEN, 2)
                    label(img, "ISHLAYAPTI" + name, x1, y1, GREEN, BLACK)
            else:
                overlay = img.copy()
                cv2.fillPoly(overlay, [pts], RED)
                img = cv2.addWeighted(overlay, 0.35, img, 0.65, 0)
                cv2.polylines(img, [pts], True, RED, 3)
                x, y = int(pts[:, 0].min()), int(pts[:, 1].min())
                txt = f"XODIM JOYIDA YO'Q - {ds['away_min']} DAQIQA" if ds["away_min"] else "XODIM JOYIDA YO'Q"
                label(img, txt + name, x, y, RED)
        for name, poly, active, inside in restricted_state:
            pts = np.array(poly, dtype=np.int32)
            cv2.polylines(img, [pts], True, RED if inside else (ORANGE if active else (120, 120, 120)), 2)
            label(img, ("! " if inside else "") + name.upper(), int(pts[:, 0].min()), int(pts[:, 1].min()),
                  RED if inside else ORANGE)
        for d in persons:
            if d["id"] not in used:
                x1, y1, x2, y2 = d["box"]
                cv2.rectangle(img, (x1, y1), (x2, y2), YELLOW, 1)
        for d in vehicles:
            x1, y1, x2, y2 = d["box"]
            cv2.rectangle(img, (x1, y1), (x2, y2), ORANGE, 2)
            label(img, "MASHINA", x1, y1, ORANGE, BLACK, 0.5)
        for key, c in self.counters.items():
            (ax, ay), (bx, by) = c.line
            cv2.line(img, (int(ax), int(ay)), (int(bx), int(by)), YELLOW, 2)
            label(img, f"{key.upper()}: KIRDI {c.ins} / CHIQDI {c.outs}", int(ax) + 4, int(ay) - 6, YELLOW, BLACK, 0.5)
        for sid in self.cfg.get("show_scales", []):
            if sid in SCALE_NOW:
                label(img, f"TAROZI {SCALE_NOW[sid]:.1f} kg", 12, img.shape[0] - 14, BLACK, YELLOW, 1.1)
        label(img, f"{cam_id.upper()}  {datetime.now():%d.%m.%Y %H:%M:%S}", 8, 26, BLACK, WHITE, 0.6)
        h, w = img.shape[:2]
        if w > 960:
            img = cv2.resize(img, (960, int(h * 960 / w)))
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 70])
        if ok:
            state = {"desks": [{"zone": d["zone"], "occupied": d["occupied"], "away_min": d["away_min"]}
                               for d in desk_state],
                     "persons": len(persons), "vehicles": len(vehicles),
                     "lines": {k: {"in": c.ins, "out": c.outs} for k, c in self.counters.items()}}
            self.up.live(self.live_client, cam_id, buf.tobytes(), state)


# ======================================================================= tarozi
class ScaleReader(threading.Thread):
    """Tarozi indikatoridan o'qiydi. source:
        tcp://192.168.1.80:4001             (RS-232 -> Ethernet konvertor yoki indikatorning o'zi)
        serial:///dev/ttyUSB0?baud=9600     (yoki serial://COM3?baud=9600 Windows'da)
    """

    def __init__(self, cfg: dict, up: Uplink):
        super().__init__(daemon=True, name=cfg["id"])
        self.cfg = cfg
        self.up = up
        self.stable = StableWeight(cfg.get("min_kg", 300), cfg.get("stable_sec", 3), cfg.get("tolerance_kg", 20))

    def lines(self):
        u = urlparse(self.cfg["source"])
        if u.scheme == "tcp":
            with socket.create_connection((u.hostname, u.port), timeout=10) as s:
                s.settimeout(30)
                buf = b""
                while True:
                    chunk = s.recv(1024)
                    if not chunk:
                        return
                    buf += chunk
                    *parts, buf = buf.replace(b"\r", b"\n").split(b"\n")
                    for p in parts:
                        if p.strip():
                            yield p.decode(errors="ignore")
        elif u.scheme == "sim":
            # Sinov uchun tarozi taqlidi: bo'sh -> yuk qo'yiladi -> barqaror -> olinadi
            import random
            q = parse_qs(u.query)
            lo, hi = float(q.get("min", ["300"])[0]), float(q.get("max", ["900"])[0])
            period = float(q.get("period", ["40"])[0])
            while True:
                target = round(random.uniform(lo, hi), 1)
                for t in range(int(period * 2)):
                    sec = t / 2
                    if sec < period * 0.35:
                        w = 0.0
                    elif sec < period * 0.42:
                        w = target * (sec - period * 0.35) / (period * 0.07) + random.uniform(-15, 15)
                    elif sec < period * 0.85:
                        w = target + random.uniform(-0.6, 0.6)
                    else:
                        w = 0.0
                    yield f"ST,GS,{max(0, w):08.1f}kg"
                    time.sleep(0.5)
        elif u.scheme == "serial":
            import serial  # pyserial

            port = (u.netloc + u.path) or u.path
            baud = int(parse_qs(u.query).get("baud", ["9600"])[0])
            with serial.Serial(port, baud, timeout=30) as ser:
                while True:
                    line = ser.readline().decode(errors="ignore")
                    if line.strip():
                        yield line
        else:
            raise ValueError(f"Noma'lum tarozi manbasi: {self.cfg['source']}")

    def run(self):
        sid = self.cfg["id"]
        while True:
            try:
                log.info("[%s] tarozi ulanmoqda: %s", sid, self.cfg["source"])
                for line in self.lines():
                    kg = parse_weight(line, self.cfg.get("unit", "kg"))
                    if kg is None:
                        continue
                    SCALE_NOW[sid] = kg
                    stable = self.stable.update(time.time(), kg)
                    if stable is not None:
                        self.on_stable(stable)
            except Exception as e:  # noqa: BLE001
                log.warning("[%s] tarozi xatosi: %s - 5s dan keyin qayta", sid, e)
                time.sleep(5)

    def on_stable(self, kg: float):
        """Barqaror og'irlik: kameradan rasm olib, tonnani muhrlab, serverga yuboramiz."""
        import cv2

        sid = self.cfg["id"]
        time.sleep(self.cfg.get("photo_delay_sec", 0.5))
        jpeg = None
        frame = FRAMES.get(self.cfg.get("camera", ""))
        if frame is not None:
            img = frame.copy()
            h, w = img.shape[:2]
            cv2.rectangle(img, (0, h - 70), (w, h), (0, 0, 0), -1)
            tare = float(self.cfg.get("tare_kg", 0) or 0)
            txt = (f"BRUTTO {kg:.1f} kg   ARAVA {tare:.0f} kg   SOF {kg - tare:.1f} kg" if tare
                   else f"{self.cfg.get('name', sid).upper()}:  {kg:.1f} kg")
            cv2.putText(img, txt, (16, h - 28), cv2.FONT_HERSHEY_DUPLEX, 1.0, YELLOW, 2, cv2.LINE_AA)
            cv2.putText(img, datetime.now().strftime("%d.%m.%Y %H:%M:%S"), (w - 330, h - 28),
                        cv2.FONT_HERSHEY_DUPLEX, 0.8, WHITE, 1, cv2.LINE_AA)
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
            jpeg = buf.tobytes() if ok else None
        log.info("[%s] BARQAROR: %.0f kg", sid, kg)
        self.up.q.put(("scale", ({"scale_id": sid, "weight_kg": str(kg)}, jpeg)))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    s = settings()
    conf = load_yaml(s.cameras_config)
    cams, scales = conf.get("cameras", []), conf.get("scales", [])
    if not cams and not scales:
        raise SystemExit(f"Kameralar/tarozilar ro'yxati bo'sh: {s.cameras_config}")
    up = Uplink()
    up.start()
    for cfg in cams:
        if cfg.get("enabled", True):
            CameraWorker(cfg, up, cfg.get("model", s.yolo_model)).start()
    for cfg in scales:
        if cfg.get("enabled", True):
            ScaleReader(cfg, up).start()
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
