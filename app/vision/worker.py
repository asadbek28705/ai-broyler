"""Kamera tahlil xizmati. Fermadagi kompyuterda (afzal NVIDIA GPU bilan) ishlaydi:
RTSP oqimlarni o'qiydi, YOLO bilan odam/mashinani aniqlaydi va hodisalarni serverga yuboradi.
Video bulutga chiqmaydi - faqat hodisa va kerakli kadr (snapshot) yuboriladi.

Ishga tushirish:  python -m app.vision.worker
Kerakli paketlar: pip install -r requirements-vision.txt
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from queue import Queue

import httpx

from app.config import load_yaml, policy, settings
from app.vision.geometry import LineCounter, ZoneTimer, in_time_range, point_in_polygon

log = logging.getLogger("vision")

PERSON, CAR, BUS, TRUCK = 0, 2, 5, 7
VEHICLES = {CAR, BUS, TRUCK}


class EventSender(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.q: Queue = Queue()
        s = settings()
        self.url = s.vision_api_url.rstrip("/") + "/api/vision/event"
        self.headers = {"Authorization": f"Bearer {s.api_token}"}

    def run(self):
        with httpx.Client(timeout=15) as c:
            while True:
                ev = self.q.get()
                for attempt in range(5):
                    try:
                        c.post(self.url, json=ev, headers=self.headers).raise_for_status()
                        break
                    except Exception as e:  # noqa: BLE001
                        log.warning("hodisa yuborilmadi (%s), qayta urinish: %s", attempt, e)
                        time.sleep(2 ** attempt)

    def emit(self, **ev):
        ev.setdefault("ts", datetime.now().isoformat(timespec="seconds"))
        log.info("EVENT %s", ev)
        self.q.put(ev)


def _snapshot(frame, cam_id: str, kind: str) -> str:
    import cv2

    d = Path(settings().snapshots_dir)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{cam_id}_{kind}_{datetime.now():%Y%m%d_%H%M%S}.jpg"
    cv2.imwrite(str(p), frame)
    return str(p)


class CameraWorker(threading.Thread):
    """Bitta kamera uchun oqim. cfg - cameras.yaml dagi yozuv."""

    def __init__(self, cfg: dict, sender: EventSender, model_path: str):
        super().__init__(daemon=True, name=cfg["id"])
        self.cfg = cfg
        self.sender = sender
        self.model_path = model_path
        self.fps = cfg.get("fps", 5)
        self.counters: dict[str, LineCounter] = {}
        self.desks: dict[str, ZoneTimer] = {}
        self.alert_cooldown: dict[str, float] = {}
        self.loiter_seen: dict[int, float] = {}
        self.visitor_buffer = 0
        self.last_flush = time.time()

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
            cap = cv2.VideoCapture(self.cfg["url"])
            if not cap.isOpened():
                log.error("[%s] kameraga ulanib bo'lmadi, 10s dan keyin qayta", cam_id)
                time.sleep(10)
                continue
            log.info("[%s] ulandi (%s)", cam_id, self.cfg.get("purpose"))
            interval = 1.0 / self.fps
            last = 0.0
            while True:
                ok = cap.grab()
                if not ok:
                    log.warning("[%s] oqim uzildi", cam_id)
                    break
                if time.time() - last < interval:
                    continue
                last = time.time()
                ok, frame = cap.retrieve()
                if not ok:
                    break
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
            for box, tid, cls in zip(res.boxes.xyxy.tolist(), res.boxes.id.int().tolist(), res.boxes.cls.int().tolist()):
                x1, y1, x2, y2 = box
                dets.append({"id": tid, "cls": cls, "foot": ((x1 + x2) / 2, y2), "center": ((x1 + x2) / 2, (y1 + y2) / 2)})
        persons = [d for d in dets if d["cls"] == PERSON]
        vehicles = [d for d in dets if d["cls"] in VEHICLES]

        # --- 1. Chiziqni kesib o'tish: do'kon eshigi (odam), darvoza (mashina)
        for ln in cfg.get("lines", []):
            key = ln["name"]
            if key not in self.counters:
                pts = self._scale(ln["points"], w, h)
                self.counters[key] = LineCounter((pts[0], pts[1]), in_sign=ln.get("in_sign", 1))
            counter = self.counters[key]
            targets = vehicles if ln.get("object") == "vehicle" else persons
            for d in targets:
                direction = counter.update(d["id"], d["foot"])
                if not direction:
                    continue
                if ln.get("object") == "vehicle":
                    if direction == "out":
                        self.sender.emit(camera_id=cam_id, zone=key, kind="vehicle_out", severity="warn",
                                         snapshot_path=_snapshot(frame, cam_id, "vehicle"),
                                         details="Darvozadan mashina chiqdi")
                    else:
                        self.sender.emit(camera_id=cam_id, zone=key, kind="vehicle_in")
                elif direction == "in":
                    self.visitor_buffer += 1
                    if in_time_range(hhmm, policy().get("vision", {}).get("after_hours", "19:00-07:00")) \
                            and ln.get("alert_after_hours"):
                        if self._cooldown(f"ah_{key}", 120):
                            self.sender.emit(camera_id=cam_id, zone=key, kind="after_hours", severity="alert",
                                             snapshot_path=_snapshot(frame, cam_id, "afterhours"),
                                             details="Ish vaqtidan tashqari kirish")

        # mijozlar sonini har daqiqada bir yuboramiz
        if self.visitor_buffer and now_t - self.last_flush > 60:
            self.sender.emit(camera_id=cam_id, zone=cfg.get("zone_name", cam_id), kind="visitor_in",
                             count=self.visitor_buffer)
            self.visitor_buffer = 0
            self.last_flush = now_t

        # --- 2. Ish stollari: xodim joyidami
        absent_after = settings().desk_absence_alert_min * 60
        for desk in cfg.get("desks", []):
            zone = desk["zone"]
            poly = self._scale(desk["polygon"], w, h)
            timer = self.desks.setdefault(zone, ZoneTimer(desk.get("absent_after_sec", absent_after)))
            occupied = any(point_in_polygon(d["center"], poly) for d in persons)
            change = timer.update(occupied, now_t)
            if change == "absent":
                self.sender.emit(camera_id=cam_id, zone=zone, kind="desk_absent", severity="warn",
                                 duration_sec=int(now_t - (timer.absent_since or now_t)))
            elif change == "present":
                self.sender.emit(camera_id=cam_id, zone=zone, kind="desk_present")

        # --- 3. Taqiqlangan zonalar (ombor, sovutgich, kassa orqasi)
        for rz in cfg.get("restricted", []):
            poly = self._scale(rz["polygon"], w, h)
            allowed = rz.get("allowed_hours")  # masalan "07:00-19:00"
            if allowed and in_time_range(hhmm, allowed):
                continue
            inside = [d for d in persons if point_in_polygon(d["foot"], poly)]
            if inside and self._cooldown(f"rz_{rz['name']}", rz.get("cooldown_sec", 300)):
                self.sender.emit(camera_id=cam_id, zone=rz["name"], kind="restricted_zone", severity="alert",
                                 count=len(inside), snapshot_path=_snapshot(frame, cam_id, "restricted"),
                                 details=f"{len(inside)} kishi ruxsatsiz vaqtda zonada")

        # --- 4. Uzoq turib qolish (loitering) - masalan darvoza, ombor eshigi oldida
        loiter_sec = cfg.get("loitering_sec") or policy().get("vision", {}).get("loitering_sec", 300)
        if cfg.get("detect_loitering"):
            ids = {d["id"] for d in persons}
            for d in persons:
                self.loiter_seen.setdefault(d["id"], now_t)
                if now_t - self.loiter_seen[d["id"]] > loiter_sec and self._cooldown(f"lo_{d['id']}", 900):
                    self.sender.emit(camera_id=cam_id, zone=cfg.get("zone_name"), kind="loitering", severity="alert",
                                     snapshot_path=_snapshot(frame, cam_id, "loiter"),
                                     details=f"{int(loiter_sec // 60)}+ daqiqa bir joyda turibdi")
            for tid in list(self.loiter_seen):
                if tid not in ids:
                    del self.loiter_seen[tid]

        # --- 5. Olomon (masalan, ish vaqtida bir joyga ko'p odam yig'ilishi)
        crowd = cfg.get("crowd_threshold")
        if crowd and len(persons) >= crowd and self._cooldown("crowd", 600):
            self.sender.emit(camera_id=cam_id, zone=cfg.get("zone_name"), kind="crowd", severity="warn",
                             count=len(persons), snapshot_path=_snapshot(frame, cam_id, "crowd"))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    s = settings()
    cams = load_yaml(s.cameras_config).get("cameras", [])
    if not cams:
        raise SystemExit(f"Kameralar ro'yxati bo'sh: {s.cameras_config}")
    sender = EventSender()
    sender.start()
    for cfg in cams:
        if cfg.get("enabled", True):
            CameraWorker(cfg, sender, cfg.get("model", s.yolo_model)).start()
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
