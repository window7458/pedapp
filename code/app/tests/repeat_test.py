"""12/1: 같은 종류 · 같은 방향(시계 ±1) 경고를 6초 안에 다시 말하지 않음 (추적 번호가 바뀐 같은 차). 실행: python code/app/tests/repeat_test.py"""
import sys, pathlib
APP = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(APP))
import pipeline  # noqa: F401  (sys.path)
from nav_trigger import Repeat

R = Repeat()
e = lambda ck, pr='normal', lab='차량': dict(event='approach', clock=ck, priority=pr, message=f'{ck}시 방향, {lab}에 유의하세요.', class_id=4)
assert len(R.step(0, [e(12)])) == 1
assert R.step(2, [e(1)]) == []                    # 옆 방향 같은 차 → 거름
assert len(R.step(2.5, [e(3)])) == 1              # 다른 방향
assert len(R.step(2.6, [e(12, lab='사람')])) == 1  # 다른 종류
assert len(R.step(3, [e(12, 'urgent')])) == 1     # 주의 → 위험으로 올라감
assert R.step(4, [e(12, 'urgent')]) == []         # 위험 반복 3초 안
assert len(R.step(9.5, [e(12)])) == 1             # 6초 지나 다시
assert len(R.step(9.6, [dict(event='light_state', color='red', message='x')])) == 1   # 신호등은 그대로
print('repeat_test OK')
