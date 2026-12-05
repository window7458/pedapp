"""임태규 v12.1 보행 트리거 (taegyu 브랜치 navigation_trigger) — 웹앱 연결 (`--trigger nav`, 기본값).

규칙 코드는 navigation_trigger/trigger/ 를 그대로 가져왔다 (고치지 않음). 모델은 같은 팀 10클래스 가중치
(weights/final_10class_best.pt — taegyu 의 trigger/models/ 와 해시가 같음).

이 트리거는 자기 Pipeline 안에서 YOLO 추론(전체 + 0.4 s마다 잘라 보기)까지 직접 한다.
그래서 앱의 YoloTracker 를 따로 돌리지 않고, 이 객체가 '인식기'와 '트리거'를 함께 맡는다
(같은 모델을 두 번 돌리면 CPU 에서 실시간이 안 나온다).

  perception(fidx, image) -> [Det]   Pipeline.step 을 돌리고, 추적된 검출을 화면 박스로 돌려준다
  step(fr)                -> [Event] 같은 프레임에서 나온 경고를 앱의 Event 모양으로 바꾼다
"""
from __future__ import annotations

import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
import time
import traceback
from pathlib import Path

import numpy as np

from core import Det, Event

NAV = Path(__file__).resolve().parent / "navigation_trigger"
if str(NAV / "trigger") not in sys.path:
    sys.path.insert(0, str(NAV / "trigger"))

NAME_FIX = {"traffic light": "traffic_light", "e_scooter": "scooter", "kickboard": "scooter"}

# ── 폰 센서(자이로 · 가속도) 넣기 ─────────────────────────────────────────
# 태규 코드는 고치지 않는다. 그 코드의 두 함수(EgoMotion.step, SceneContext.step)가 돌려주는 값 위에
# 센서로 구한 값을 덮어쓰는 포장만 씌운다. 이번 프레임의 센서 추정은 _IMU_NOW 에 둔다(없으면 원래 값 그대로).
#   · 지평선: 중력 기울기로 계산 (원래는 영상 확장 중심 → 화면 20~70% 로 제한) → 거리 · 보행 통로가 정확해진다
#   · 카메라 흔들림: 직전 프레임 뒤 12° 넘게 돌았거나 순간 150°/s 넘으면 흔들림으로 (원래 판정에 더하기만)
#   · 보행 속도 · 멈춤: 걸음 빈도 × 보폭으로 (원래는 바닥 광류, 실패하면 1.2 m/s 가정)
_IMU_NOW: dict | None = None
# 여러 보행자가 서버 하나를 같이 쓸 때: 태규 코드의 모듈 값(ego_motion.CAM_H)과 _IMU_NOW 는 하나뿐이라,
# 한 사람의 프레임을 처리하는 동안은 다른 사람이 끼어들지 못하게 한 번에 한 명씩 돌린다 (GPU 추론도 어차피 하나씩).
_STEP_LOCK = threading.Lock()

# ── 실내 모드 (시연용, 기본 꺼짐) ─────────────────────────────────────────
# 팀 모델은 실외 물체로 배워서 책상 · 의자를 잘 못 잡는다. 실내 모드를 켠 사람만, 공개 COCO 모델(yolo11n)이 찾은
# 가구를 '장애물'(class 7)로 같은 프레임 검출에 더해 태규 트리거에 넣는다. 꺼져 있으면 지금과 완전히 같다.
INDOOR_COCO = {56: "chair", 57: "couch", 59: "bed", 60: "dining table", 13: "bench", 58: "potted plant",
               61: "toilet", 62: "tv", 72: "refrigerator", 28: "suitcase"}
_COCO = None
# 실내 모드에서 팀 모델 오검출 거르기: 의자에 앉은 사람이 '오토바이'로 잡히는 일이 잦다.
#   · 오토바이 · 자동차 · 버스 · 기타 차량은 실내에 없으므로 실내 모드에서는 버린다.
#   · 자전거 · 킥보드는 실내에도 있을 수 있어, COCO 가 사람 · 의자로 본 상자와 겹칠 때만 버린다.
#   · 버린 상자가 COCO 사람과 겹치고 팀 모델이 그 자리에 사람을 안 냈으면, COCO 사람을 '사람'으로 넣는다.
INDOOR_DROP = {"motorcycle", "car", "bus", "other_vehicle"}
INDOOR_CHECK = {"bicycle", "scooter"}
COCO_PERSON, COCO_CHAIR = 0, 56


def _overlap(a, b) -> float:
    """두 상자의 겹침: IoU 와 '작은 상자가 덮인 비율' 중 큰 값."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    if inter <= 0:
        return 0.0
    sa = (a[2] - a[0]) * (a[3] - a[1])
    sb = (b[2] - b[0]) * (b[3] - b[1])
    return max(inter / (sa + sb - inter), inter / max(1e-6, min(sa, sb)))


def indoor_filter(ds: list[dict], coco: list[list[float]] | None) -> list[dict]:
    """실내 모드: 팀 검출 ds 에서 실내에 없을 탈것을 거르고, 대신 COCO 사람을 넣는다.
    coco 는 [x1, y1, x2, y2, conf, cls] 목록 (잘라 보기 검출처럼 COCO 가 없으면 None → 종류만 거름)."""
    people = [c for c in (coco or []) if int(c[5]) == COCO_PERSON]
    seats = people + [c for c in (coco or []) if int(c[5]) == COCO_CHAIR]
    out, dropped = [], []
    for d in ds:
        cls = d.get("class")
        if cls in INDOOR_DROP or (cls in INDOOR_CHECK and any(_overlap(d["box"], c) >= 0.5 for c in seats)):
            dropped.append(d)
        else:
            out.append(d)
    team_people = [d["box"] for d in out if d.get("class") == "person"]
    for p in people:
        if any(_overlap(d["box"], p) >= 0.5 for d in dropped) and not any(_overlap(t, p) >= 0.5 for t in team_people):
            out.append(dict(box=[p[0], p[1], p[2], p[3]], confidence=float(p[4]), class_id=0,
                            **{"class": "person"}, source="custom"))
            team_people.append(p[:4])
    return out


def _coco():
    global _COCO
    if _COCO is None:
        from ultralytics import YOLO
        _COCO = YOLO(str(Path(__file__).resolve().parent / "weights" / "yolo11n.pt"))
    return _COCO
SHOCK_DEG, SHOCK_DPS = 12.0, 150.0


def _apply_imu(d: dict, w: int, h: int, ctx: bool):
    est = _IMU_NOW
    if not est:
        return d
    from imu_fusion import horizon_from
    hz = horizon_from(est, h, d.get("focal_px") or 26 / 36 * max(w, h))
    if hz is not None:
        d["horizon"] = hz
    if not ctx and (est.get("rot_deg", 0) > SHOCK_DEG or est.get("rate_peak_dps", 0) > SHOCK_DPS):
        d["camera_shock"] = True
    if est.get("walking"):
        d["walk_mps"], d["walk_valid"] = float(est["walk_mps"]), True
        if ctx:
            d["stationary"] = False
    elif est.get("stationary"):
        d["walk_mps"], d["walk_valid"] = 0.0, True
        if ctx:
            d["stationary"] = True
    d["imu"] = True
    return d


def _install_imu_hooks():
    import ego_motion
    import scene_context
    if getattr(ego_motion.EgoMotion, "_imu_hooked", False):
        return
    ego_step, scene_step = ego_motion.EgoMotion.step, scene_context.SceneContext.step

    def ego_with_imu(self, frame, pairs):
        return _apply_imu(ego_step(self, frame, pairs), frame["width"], frame["height"], ctx=False)

    def scene_with_imu(self, f, new=None, backflow=None):
        return _apply_imu(scene_step(self, f, new, backflow), f["width"], f["height"], ctx=True)

    ego_motion.EgoMotion.step = ego_with_imu
    scene_context.SceneContext.step = scene_with_imu
    ego_motion.EgoMotion._imu_hooked = True


def _scenario(e: dict) -> str:
    if e["event"].startswith("light_"):
        return "S3"
    return "S2" if e.get("class_id") in (7, 8) else "S1"


def _prio(e: dict) -> int:
    """폰 화면 단계: 3 빨강(위험) · 2 노랑(주의) · 1 안내만. 트리거의 priority 를 그대로 옮긴다."""
    if e["event"].startswith("light_"):
        return 2 if e.get("color") == "red" else 1     # 빨간불 = 멈추세요 (주의, 화면 노랑 · 진동)
    if e.get("priority") == "urgent":
        return 3
    return 2


class StairsWatch:
    """팀 모델이 잡은 계단(class 8)이 걷는 통로 정면 가까이에 연속으로 보이면 알린다.
    트리거는 계단을 그냥 '장애물'로 말해서, 지팡이로 놓치기 쉬운 '내려가는 계단'을 따로 구분한다.
    폰 센서로 구한 지평선(눈높이 선) 기준: 계단 상자 위쪽까지 지평선 아래 → 내려가는 계단, 지평선 위로 솟음 → 올라가는 계단."""
    NEED, WIN, COOL, GONE = 4, 6, 12.0, 3.0

    def __init__(self):
        from collections import deque
        self.hits = deque(maxlen=self.WIN)
        self.last_say = -1e9
        self.last_seen = -1e9
        self.said_kind = None

    def update(self, t, dets, W, H, horizon):
        best = None
        for d in dets:
            if d.get("veto") or d.get("class") != "stairs" or float(d.get("confidence", 0)) < 0.35:
                continue
            x1, y1, x2, y2 = (float(v) for v in d["box"])
            cx = (x1 + x2) / 2
            if not (0.22 * W <= cx <= 0.78 * W and y2 >= 0.55 * H):      # 걷는 쪽 정면 · 가까이(화면 아래쪽)만
                continue
            if best is None or y2 > best[3]:
                best = (x1, y1, x2, y2)
        self.hits.append(best)
        if best is not None:
            self.last_seen = t
        got = [b for b in self.hits if b is not None]
        if len(got) < self.NEED:
            if t - self.last_seen > self.GONE:
                self.said_kind = None                      # 계단에서 벗어나면 다음 계단은 다시 알림
            return None
        box = got[-1]
        kind = "any"
        if horizon:
            if box[1] > horizon + 0.03 * H:
                kind = "down"
            elif box[1] < horizon - 0.05 * H:
                kind = "up"
        if self.said_kind is not None or t - self.last_say < self.COOL:
            return None
        self.said_kind, self.last_say = kind, t
        msg = {"down": "앞에 내려가는 계단이 있어요. 멈추고 지팡이로 확인하세요.",
               "up": "앞에 올라가는 계단이 있어요.",
               "any": "앞에 계단이 있어요. 지팡이로 확인하세요."}[kind]
        return {"event": f"stairs_{kind}", "class": "stairs", "class_id": 8, "box": list(box), "message": msg,
                "priority": "urgent" if kind == "down" else "normal", "track_id": -1, "rule_group": "stairs"}


def _guard_walking_direction():
    """11/29: 서버(OpenCV 5.1)에서 걷는 방향 계산 cv2.findEssentialMat 이 가끔 solvePoly 오류를 낸다.
    그 오류가 프레임 전체를 실패시켜 그 장의 탐지 · 경고가 통째로 버려졌다 (rev00037 로그: 수십 초씩 연달아 → 경고 16초 늦음).
    원본은 고치지 않고, 이 계산만 실패하면 '방향 모름'(None, 원래 있는 경우)으로 넘긴다."""
    wd = sys.modules.get("walking_direction")
    if wd is None or getattr(wd.recover_direction, "_guarded", False):
        return
    orig = wd.recover_direction

    def recover_direction(p, q, k):
        try:
            return orig(p, q, k)
        except Exception:
            return None
    recover_direction._guarded = True
    wd.recover_direction = recover_direction


class Repeat:
    """12/1 사용자: "말했던 거 계속 반복하고 이미 지나갔는데도". 팀 트리거는 물체(추적 번호)마다 한 번 경고하는데,
    길가에 선 차들은 추적 번호가 자주 바뀌어 같은 차를 계속 새 물체로 경고했다 (광주 1분에 차량 경고 최대 20번).
    같은 종류(사람 · 탈것 · 장애물 …)가 같은 방향(시계 ±1)에서 6초 안에 또 나오면 말하지 않는다.
    위험(urgent)은 앞서 같은 쪽이 주의였을 때(가까워짐)만 통과, 위험 다음 위험은 3초 안에 다시 말하지 않는다."""
    KEEP, KEEP_URGENT = 6.0, 3.0

    def __init__(self):
        self.said = []              # (t, label, clock, urgent)

    def step(self, t, events):
        self.said = [s for s in self.said if t - s[0] <= self.KEEP]
        out = []
        for e in events:
            ev = e.get("event", "")
            if ev.startswith("light_") or e.get("rule_group") == "stairs" or e.get("clock") is None:
                out.append(e)
                continue
            label = _label_of(e.get("message")) or str(e.get("class_id"))
            ck, urgent = int(e["clock"]), e.get("priority") == "urgent"
            near = [s for s in self.said if s[1] == label and min((s[2] - ck) % 12, (ck - s[2]) % 12) <= 1]
            if urgent:
                if any(s[3] and t - s[0] <= self.KEEP_URGENT for s in near):
                    continue
            elif near:
                continue
            self.said.append((t, label, ck, urgent))
            out.append(e)
        return out


class LightSay:
    """11/30 실사용: "신호등이 가깝거나 멀어도 인식 자체가 안 됨". 팀 LightRule 은 색이 '바뀌는 순간'만 알려서,
    이미 빨간불(초록불)인 신호등 앞에 서면 아무 말도 없었다. 같은 신호등 색이 안정적으로 보이면(LightRule 의 initial · unchanged)
    정면 쪽 신호등만 지금 색을 한 번 알린다. 같은 색은 25초, 무엇이든 10초 간격."""
    COLOR_COOL, ANY_COOL, BAND = 25.0, 10.0, (0.2, 0.8)
    # 11/30 사용자: "횡단보도 앞이라는 말을 해줘야 일단 멈춘다" → 정면 보행 신호등 = 횡단보도 앞. 빨간불은 '멈추세요'까지 (주의 단계)
    SAY = {"red": "횡단보도 앞이에요. 빨간불이니 멈추세요.", "green": "횡단보도 앞이에요. 초록불이에요. 주위를 살피고 건너세요."}

    def __init__(self):
        self.said, self.any_t = {}, -1e9

    def step(self, t, events, diags, W):
        if any(str(e.get("event", "")).startswith("light_") for e in events):
            self.any_t = t                               # 바뀐 순간을 이미 말함
            for e in events:
                if str(e.get("event", "")).startswith("light_") and e.get("color"):
                    self.said[e["color"]] = t
            return []
        if t - self.any_t < self.ANY_COOL:
            return []
        best = None
        for d in diags or []:
            c = d.get("color")
            if c not in self.SAY or d.get("reason") not in ("initial_color", "unchanged_color") or not d.get("box"):
                continue
            x1, _, x2, _ = d["box"]
            cx = (x1 + x2) / 2 / max(1.0, W)
            if not (self.BAND[0] <= cx <= self.BAND[1]):
                continue
            if t - self.said.get(c, -1e9) < self.COLOR_COOL:
                continue
            area = (x2 - x1) * (d["box"][3] - d["box"][1])
            if best is None or area > best[0]:
                best = (area, d, c)
        if best is None:
            return []
        _, d, c = best
        self.said[c], self.any_t = t, t
        return [{"event": "light_state", "class": "traffic_light", "class_id": 9, "track_id": d.get("track_id"),
                 "box": list(d["box"]), "color": c, "message": self.SAY[c]}]


class Escalate:
    """11/29 사용자: "한 번 주의 줬는데도 안 피하고 위험할 만큼 가까이 다가가면 알림을 또 띄워야 한다".
    팀 트리거는 한 물체에 한 번만 경고하고, 'urgent'(위험)는 갑자기 끼어듦 한 경우뿐이라 아무리 가까워도 위험이 안 떴다.
    트리거 규칙은 그대로 두고 그 위에 한 단계만 더한다:
    - 위험 거리: 물체 아랫변이 화면 아래 12 % 안(발 앞)까지 오고, 키가 화면 30 % 이상, 걷는 방향 가운데 띠(가로 25~75 %)에 걸침
      (팀 simple_trigger 의 urgent 기준 bottom .9 · height .3 과 같은 크기)
    - 새 경고가 이미 위험 거리면 → 바로 위험(urgent)
    - 주의를 준 물체가 15초 안에 위험 거리로 2장 이어 들어오면 → 위험으로 한 번 더 알림 (같은 물체엔 위험 한 번만)"""
    BOTTOM, HEIGHT, BAND, NEED, KEEP = 0.88, 0.30, (0.25, 0.75), 2, 15.0

    def __init__(self):
        self.warned = {}            # track_id → dict(t, box, cid, msg, urgent, n)

    def near(self, box, W, H):
        x1, y1, x2, y2 = box
        return y2 >= self.BOTTOM * H and (y2 - y1) >= self.HEIGHT * H and             min(x2, self.BAND[1] * W) - max(x1, self.BAND[0] * W) > 0

    def step(self, t, events, dets, W, H, focal):
        from simple_trigger import clock_direction
        for e in events:
            if e.get("event", "").startswith("light_") or e.get("box") is None or e.get("rule_group") == "stairs":
                continue
            if self.near(e["box"], W, H):
                e["priority"] = "urgent"
            self.warned[e.get("track_id")] = dict(t=t, box=list(e["box"]), cid=e.get("class_id"), label=_label_of(e.get("message")),
                                                 urgent=e.get("priority") == "urgent", n=0)
        out = []
        for tid, w in list(self.warned.items()):
            if t - w["t"] > self.KEEP:
                del self.warned[tid]
                continue
            if w["urgent"]:
                continue
            d = next((d for d in dets if d.get("track_id") == tid), None) or                 next((d for d in dets if d.get("class_id") == w["cid"] and _iou(d["box"], w["box"]) > 0.3), None)
            if d is None:
                continue
            w["box"] = list(d["box"])
            w["n"] = w["n"] + 1 if self.near(d["box"], W, H) else 0
            if w["n"] >= self.NEED and w["label"]:
                w["urgent"] = True
                clock = clock_direction(d["box"], W, focal or W)
                out.append({"event": "approach", "rule_group": "escalate_near", "class_id": w["cid"], "class": d.get("class"),
                            "track_id": tid, "box": list(d["box"]), "clock": clock, "priority": "urgent",
                            "message": f"{clock}시 방향, {w['label']}에 유의하세요."})
        return out


def _label_of(msg):
    import re
    m = re.match(r"^\d{1,2}시 방향, (.+?)에 유의하세요", msg or "")
    return m.group(1) if m else None


def _iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0])); iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - ix * iy
    return ix * iy / u if u > 0 else 0.0


class NavTrigger:
    name = "nav_v12.1"
    is_trigger = True           # pipeline: 이 객체가 인식기이자 트리거
    self_deduped = True         # 같은 대상 재경고 · 같은 종류 쿨다운은 HazardPolicy 가 이미 한다
    wants_vlm = False           # 문장이 이미 방향 · 대상 · 움직임을 말한다 (vlm_min_prio 이상만 설명을 붙임)

    def __init__(self, weights, device="cpu", imgsz=None, crop=True, log=print):
        from single_model import Pipeline
        dev = str(device)
        dev = "cpu" if dev == "cpu" else dev.replace("cuda:", "").replace("cuda", "0") or "0"
        if imgsz is None:
            imgsz = 640 if dev == "cpu" else 960            # 원본 기본 960. 노트북 CPU 에서는 640 이어야 실시간에 가깝다
        self.log = log
        self.p = Pipeline(str(weights), device=dev, camera_mode="egocentric", imgsz=imgsz, crop=crop)
        _guard_walking_direction()
        # ── 빠르게 (11/29, 트리거 규칙 코드는 그대로) ──
        # 서버 측정: 한 장 약 137 ms 중 대부분이 CPU 의 움직임 계산(영상 움직임 56 ms + 바닥 흐름 Farneback 44 ms, 이 PC 기준).
        # ① 바닥 흐름은 사진만 있으면 되므로 YOLO · 영상 움직임과 동시에 따로 돌린다 (결과 · 순서는 같음). NAV_PAR_FLOW=0 이면 끔
        # ② 원본이 OpenCV 를 1스레드로 묶어 둔 것을 서버 CPU 에 맞게 늘린다 (영상 움직임 56 → 29 ms). CV_THREADS
        # ③ GPU 에서는 YOLO 를 fp16 으로 (ultralytics half). YOLO_HALF=0 이면 끔
        self._sf_pool = ThreadPoolExecutor(1, thread_name_prefix="surfaceflow") if os.environ.get("NAV_PAR_FLOW", "1") != "0" else None
        try:
            import cv2
            cv2.setNumThreads(int(os.environ.get("CV_THREADS", "3")))
        except Exception:
            pass
        ov = getattr(getattr(self.p, "custom", None), "overrides", None)
        if dev != "cpu" and isinstance(ov, dict) and os.environ.get("YOLO_HALF", "1") != "0":
            ov["half"] = True
        _install_imu_hooks()
        self._cap_ms = None          # 이번 프레임을 폰이 찍은 시각(폰 시계 ms). 없으면 서버 시계
        self._cap0 = None
        self.imu = None              # 이 보행자 폰의 센서 (서버가 사람마다 넣어 줌). 없으면 공용
        self.indoor = False          # 실내 모드: 책상 · 의자 등을 장애물로 더함 (위 설명)
        team_predict = self.p.predict

        def predict(img, size, offset=(0, 0), source="custom"):
            ds = team_predict(img, size, offset, source)
            if not self.indoor:
                return ds
            if not (offset == (0, 0) and source == "custom"):              # 잘라 보기: COCO 없이 종류만 거름
                return indoor_filter(ds, None)
            try:                                                           # 전체 화면 검출: COCO 로 거르고 가구 더함
                r = _coco().predict(img, imgsz=640, conf=0.35, device=self.p.device, verbose=False)[0]
                coco = r.boxes.data.cpu().tolist()
                ds = indoor_filter(ds, coco)
                for b in coco:
                    if int(b[5]) in INDOOR_COCO:
                        ds.append(dict(box=[b[0], b[1], b[2], b[3]], confidence=float(b[4]), class_id=7,
                                       **{"class": "obstacle"}, source="custom"))
            except Exception as e:
                ds = indoor_filter(ds, None)
                if time.time() - self._err_t > 5.0:
                    self._err_t = time.time()
                    self.log(f"[실내 모드] {e!r}")
            return ds
        self.p.predict = predict
        self._cam_h = None           # 이 보행자의 카메라 높이 (처음 설정)
        self.imgsz, self.crop = imgsz, crop
        self.path = Path(weights)
        self._origin = time.perf_counter()
        self._last_t = None
        self._pending: list[dict] = []
        self._err_t = -1e9
        self.stairs = StairsWatch()
        self._stairs_t = -1e9
        self.escalate = Escalate()
        self.lightsay = LightSay()
        self.repeat = Repeat()
        self._lock = threading.Lock()
        self.preview_overlay = None
        self.info = {"imgsz": imgsz, "crop": crop}

    # SAYEYE_LARGE_CAMERA_V1: reuse the live policy geometry for display only.
    def _set_preview_overlay(self, debug, width, height):
        self.preview_overlay = None
        try:
            from dataclasses import replace
            from hazard_policy import corridor_geometry
            ctx = debug.get("context")
            if not ctx or width <= 0 or height <= 0:
                return
            cfg = self.p.core.policy.config
            # The polygon does not depend on the object's box. Request it even
            # when no objects were detected, using the same current context.
            box = (0.0, 0.0, float(width), float(height))
            def points(config):
                geo = corridor_geometry(box, ctx, width, height, config)
                poly = np.asarray(geo["polygon"], dtype=float) / [width, height]
                if poly.shape != (4, 2) or not np.isfinite(poly).all():
                    raise ValueError("Invalid corridor polygon")
                # Do not clamp vertices: canvas clips the projected polygon.
                return np.round(poly, 6).tolist()
            path = {"polygon": points(cfg), "valid": bool(ctx.get("path_valid"))}
            if cfg.feedback2:
                # HazardPolicy uses a narrower corridor for class 7 obstacles.
                path["obstacle_polygon"] = points(replace(cfg, corridor_half_m=.80, path_min_overlap=.35))
            self.preview_overlay = {"path": path}
        except (KeyError, TypeError, ValueError, OverflowError, ZeroDivisionError):
            # Display data must never interrupt detection or warning delivery.
            self.preview_overlay = None

    def set_cam_h(self, h: float):
        """보행자 처음 설정(키 × 카메라 위치)으로 카메라 높이를 바꾼다. 원본 ego_motion 은 고치지 않고 모듈 값만 바꾼다."""
        if not 0.5 <= h <= 2.2:
            return
        self._cam_h = float(h)                                    # ego_motion.CAM_H 는 처리할 때마다 이 사람 값으로 (아래 __call__)
        # 위험 판정의 거리 · 통로 폭은 HazardConfig.camera_height_m 을 따로 쓴다 → 같이 바꾼다 (설정 객체만 교체)
        from dataclasses import replace
        self.p.config = replace(self.p.config, camera_height_m=float(h))
        self.p.core.policy.config = replace(self.p.core.policy.config, camera_height_m=float(h))
        self.info["cam_h"] = round(float(h), 2)

    def set_capture(self, cap_ms):
        """pipeline 이 프레임마다 부른다: 폰이 붙여 보낸 찍은 시각."""
        self._cap_ms = float(cap_ms) if cap_ms is not None else None

    # ── 인식기 쪽 ──
    def warmup(self, image, n=2):
        with _STEP_LOCK:
            for i in range(n):
                self.p.step(np.zeros_like(image), i + 1, i * 0.1)
            self.p.reset()
            self._last_t = None

    def __call__(self, fidx, image):
        with _STEP_LOCK:
            global _IMU_NOW
            from imu_fusion import IMU
            em = sys.modules.get("ego_motion")
            if em is not None:
                em.CAM_H = self._cam_h or 1.70                    # 보행 속도 · 경로 추정: 이 사람의 카메라 높이
            cap = self._cap_ms
            self._cap_ms = None
            if cap is not None:
                # 폰이 찍은 시각으로 시간을 잰다 → 네트워크가 출렁여도 물체 크기 증가율 · 속도가 실제 시간 간격으로 계산된다
                if self._cap0 is None or (self._last_t is not None and cap - self._cap0 < self._last_t * 1000 - 5000):
                    self._cap0 = cap - (self._last_t or 0) * 1000
                t = (cap - self._cap0) / 1000
            else:
                t = time.perf_counter() - self._origin
            _IMU_NOW = (self.imu or IMU).estimate(cap)              # 이 사람 폰의 센서
            if self._last_t is not None and t <= self._last_t:
                t = self._last_t + 1e-3
            self._last_t = t
            self.preview_overlay = None
            sf, fut = self.p.surfaceflow, None
            if self._sf_pool is not None:
                fut = self._sf_pool.submit(type(sf).step, sf, image)   # 바닥 흐름을 미리 따로 시작
                sf.step = lambda _img, _f=fut: _f.result()             # 원본 step 이 부르면 그 결과를 받음
            try:
                events, debug = self.p.step(image, fidx, t)
            except Exception:
                if time.time() - self._err_t > 5.0:
                    self._err_t = time.time()
                    self.log("[nav] 오류\n" + traceback.format_exc())
                self._pending = []
                return []
            finally:
                if fut is not None:
                    try:
                        fut.result()                      # 다음 장 전에 끝나 있어야 순서가 맞다
                    except Exception:
                        pass
                    sf.__dict__.pop("step", None)
            # ③ 계단 알림 없음 (12/5 결정): 계단은 아예 말하지 않는다. 팀 트리거가 계단(class 8)으로 낸 경고도 버린다.
            #    예전 StairsWatch 알림을 되살리려면 STAIRS_ALERT=1
            try:
                if os.environ.get("STAIRS_ALERT", "0") == "1":
                    hz = float(debug.get("context", {}).get("horizon") or 0) or None
                    st = self.stairs.update(t, debug.get("detections", []), image.shape[1], image.shape[0], hz)
                    if st:
                        self._stairs_t = t
                        events = [e for e in events if e.get("class_id") != 8] + [st]
                    elif t - self._stairs_t < 5.0:
                        events = [e for e in events if e.get("class_id") != 8]
                else:
                    events = [e for e in events if e.get("class_id") != 8 and e.get("class") != "stairs"]
            except Exception:
                pass
            try:                                          # ④ 주의 준 물체가 위험 거리까지 오면 위험으로 한 번 더 (11/29)
                ctx = debug.get("context", {}) or {}
                events = events + self.escalate.step(t, events, debug.get("detections", []), image.shape[1], image.shape[0], ctx.get("focal_px"))
            except Exception:
                pass
            try:                                          # ⑤ 신호등 지금 색 (바뀔 때만 말하던 것 보완, 11/30)
                events = events + self.lightsay.step(t, events, debug.get("light_decisions", []), image.shape[1])
            except Exception:
                pass
            try:                                          # ⑥ 같은 종류 · 같은 방향 6초 안 반복 경고 거르기 (12/1)
                events = self.repeat.step(t, events)
            except Exception:
                pass
            self._pending = events
            self._set_preview_overlay(debug, image.shape[1], image.shape[0])
            self.info = {"imgsz": self.imgsz, "crop": self.crop,
                         "ms": round(debug.get("processing_s", 0) * 1000, 1),
                         "stage": {k: round(v, 1) for k, v in (debug.get("stage_ms") or {}).items()},   # 어디서 느린지 (11/29)
                         "walk": round(float(debug.get("ego", {}).get("walk_mps") or 0), 2),
                         "cam_ok": bool(debug.get("camera", {}).get("camera_ok"))}
            if _IMU_NOW:
                self.info.update(imu=True, pitch=round(np.degrees(_IMU_NOW.get("pitch_rad", 0)), 1),
                                 step_hz=_IMU_NOW.get("step_hz"), walking=_IMU_NOW.get("walking"),
                                 horizon=round(float(debug.get("context", {}).get("horizon") or 0), 1))
            out = []
            for d in debug.get("detections", []):
                if d.get("veto"):
                    continue
                cls = NAME_FIX.get(d.get("class"), d.get("class"))
                b = tuple(round(float(v), 1) for v in d["box"])
                out.append(Det(int(d.get("track_id", -1)), cls, round(float(d["confidence"]), 3), b,
                               ((b[0] + b[2]) / 2, b[3]), 0, 0.0))
            return out

    # ── 트리거 쪽 ──
    def step(self, fr):
        events, self._pending = self._pending, []
        out = []
        for e in events:
            box = tuple(float(v) for v in e["box"]) if e.get("box") is not None else None
            cls = NAME_FIX.get(e.get("class"), e.get("class") or "obstacle")
            out.append(Event(fr.t, cls, _scenario(e), e.get("track_id"), box, fr.W, fr.H,
                             extra=dict(text=e["message"], prio=_prio(e),
                                        level="danger" if e.get("priority") == "urgent" else "warn",
                                        motion=e.get("motion_state"), rule=e.get("rule_group") or e["event"],
                                        state=("GO" if e.get("color") == "green" else "STOP") if e.get("color") else None)))
        return out
