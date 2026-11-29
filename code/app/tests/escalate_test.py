"""11/29: 주의 준 물체가 위험 거리까지 다가오면 위험(urgent)으로 한 번 더 알림 · 처음부터 가까우면 바로 위험."""
import sys, pathlib
APP = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(APP))
import pipeline  # noqa: F401  (sys.path)
from nav_trigger import Escalate

W, H = 480, 640
far = [200, 300, 260, 420]          # 멀리 (아랫변 66 %)
close = [150, 300, 330, 630]        # 발 앞 (아랫변 98 %, 키 52 %)
side = [0, 300, 100, 630]           # 가깝지만 옆 (가운데 띠 밖)

e = Escalate()
ev = [dict(event="approach", class_id=2, track_id=7, box=far, priority="normal", message="12시 방향, 킥보드에 유의하세요.")]
assert e.step(0.0, ev, [], W, H, 400) == [] and ev[0]["priority"] == "normal"
out = []
for i in range(1, 6):
    out += e.step(i * 0.2, [], [dict(track_id=7, class_id=2, box=close)], W, H, 400)
assert len(out) == 1 and out[0]["priority"] == "urgent", out              # 한 번만
assert out[0]["message"] == "12시 방향, 킥보드에 유의하세요.", out[0]["message"]
print("escalate ok:", out[0]["message"])

e = Escalate()
ev = [dict(event="approach", class_id=7, track_id=1, box=close, priority="normal", message="12시 방향, 장애물에 유의하세요.")]
e.step(0.0, ev, [], W, H, 400); assert ev[0]["priority"] == "urgent"
print("near at first warn → urgent ok")

e = Escalate()
ev = [dict(event="approach", class_id=7, track_id=2, box=far, priority="normal", message="10시 방향, 장애물에 유의하세요.")]
e.step(0.0, ev, [], W, H, 400)
assert sum(len(e.step(i * .2, [], [dict(track_id=2, class_id=7, box=side)], W, H, 400)) for i in range(1, 6)) == 0
print("side (off path) stays caution ok")

e = Escalate()
ev = [dict(event="approach", class_id=2, track_id=3, box=far, priority="normal", message="1시 방향, 세워진 킥보드에 유의하세요.")]
e.step(0.0, ev, [], W, H, 400)
o = sum((e.step(i * .2, [], [dict(track_id=99, class_id=2, box=[195, 300, 270, 430])], W, H, 400) for i in range(1, 3)), [])
o = sum((e.step(1 + i * .2, [], [dict(track_id=99, class_id=2, box=close)], W, H, 400) for i in range(1, 4)), [])
print("track id changed:", [x["message"] for x in o])
assert e.step(20, [], [dict(track_id=3, class_id=2, box=close)], W, H, 400) == []   # 15초 지나면 잊음
print("ALL OK")
