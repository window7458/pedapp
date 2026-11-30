"""신호등 지금 색 알림 (11/30): 이미 빨간불인 신호등 앞에 서면 한 번 말하고, 같은 색은 25초 안에 다시 말하지 않는다."""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import importlib.util
src = pathlib.Path(__file__).resolve().parents[1] / "nav_trigger.py"
code = src.read_text(encoding="utf-8")
start = code.index("class LightSay:"); end = code.index("class Escalate:")
ns = {}; exec(code[start:end], ns); LightSay = ns["LightSay"]

W = 960
front = [100*0+430, 100, 470, 200]
side = [20, 100, 60, 200]
def diag(c, reason, box=front, tid=1): return dict(track_id=tid, color=c, reason=reason, box=box)

L = LightSay()
assert L.step(0.0, [], [diag("red", "awaiting_stable_color")], W) == []           # 아직 안정 안 됨
out = L.step(0.3, [], [diag("red", "initial_color")], W)
assert len(out) == 1 and out[0]["message"].startswith("횡단보도 앞이에요. 빨간불"), out
assert L.step(5.0, [], [diag("red", "unchanged_color")], W) == []                  # 10초 안
assert L.step(20.0, [], [diag("red", "unchanged_color")], W) == []                 # 같은 색 25초 안
assert len(L.step(26.0, [], [diag("red", "unchanged_color")], W)) == 1            # 25초 지나 다시
assert L.step(40.0, [], [diag("green", "initial_color", box=side)], W) == []       # 옆 신호등은 말 안 함
# 바뀐 순간은 팀 규칙이 말함 → 같은 프레임 · 10초 안에는 따로 말하지 않음
assert L.step(50.0, [{"event": "light_red_to_green", "color": "green"}], [diag("green", "warned")], W) == []
assert L.step(55.0, [], [diag("green", "unchanged_color")], W) == []
print("light_say_test OK")
