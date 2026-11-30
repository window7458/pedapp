# SayEye — 시각장애인 보행 보조 앱 (웹앱 + 서버)

스마트폰 하나로 앞을 보고, 위험이 다가오면 먼저 말로 알려 주는 보행 보조 앱이다. 인하대 인공지능공학과 캡스톤 Team Insight.

- 앱 · 서버 설명, 실행 방법, 기능 목록: [`code/app/README.md`](code/app/README.md)
- 배포(Google Cloud Run GPU): `deploy/` (`deploy_all.ps1`, 키 값은 저장소 밖 설정 파일에서 읽음)
- 화면 시험: `code/app/tests/web/`

팀 모델 학습 · 트리거 원본 · 전체 정리는 팀 저장소의 `final` 브랜치에 있다.

---

## 최종본 (2026-11-30 기준)

| 항목 | 값 |
|---|---|
| 서버(경고 · 앱) | Cloud Run `sayeye-gpu` (asia-southeast1, L4 GPU) — **rev `sayeye-gpu-00048-6ff`**, 2026-11-30 16:25 배포, 트래픽 100% |
| 풍경 서버("주변 설명해줘") | Cloud Run `sayeye-scene` (같은 지역, vLLM) |
| 최종 코드 | 브랜치 `wip/cloudrun-2026-11-10`, 태그 **`final-2026-11-30`** (커밋 `a4ceced`, 바로 앞 `4b5a285` 포함) |

최종 코드 받기:
```powershell
git clone https://github.com/window7458/pedapp.git
cd pedapp
git checkout final-2026-11-30
```

## 명령어 모음

**배포 (경고 서버 + 풍경 서버 한 번에)** — 키 · 프로젝트 값은 `%USERPROFILE%\.sayeye_deploy.txt` 에서 읽는다 (저장소에 올리지 않음).
```powershell
cd C:\Users\windo\pedapp; .\deploy\deploy_all.ps1            # 보통
.\deploy\deploy_all.ps1 -Scene                                # 풍경 서버도 강제로 다시
.\deploy\deploy_all.ps1 -MinInstances 1                       # 발표 · 시연 때 늘 켜 두기 (요금 계속 나감)
```

**배포 확인 · 로그**
```powershell
gcloud run revisions list --service sayeye-gpu --region asia-southeast1 --limit 5
gcloud run services describe sayeye-gpu --region asia-southeast1 --format="value(status.traffic)"
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="sayeye-gpu"' --limit 50 --freshness 1h
```

**이전 버전으로 되돌리기** (예: rev00046)
```powershell
gcloud run services update-traffic sayeye-gpu --region asia-southeast1 --to-revisions sayeye-gpu-00046-crc=100
```

**내 노트북에서 실행** (`code/app`)
```powershell
cd code\app; pip install -r requirements.txt     # weights\final_10class_best.pt 필요
.\run.bat                                        # 맥/리눅스 ./run.sh, GPU ./run_gpu.sh
cloudflared tunnel --url http://localhost:8080   # 폰용 HTTPS 주소
```
보호자 화면 `/guardian`, 개발자 화면 `/dev`.

**시험** (저장소 루트에서)
```powershell
python code/app/tests/light_say_test.py
python code/app/tests/web/field_1130_test.py
python code/app/tests/web/speech_order_test.py
python code/app/tests/web/nav_quiet_test.py
python code/app/tests/web/trip_test.py
python code/app/tests/web/menu_test.py
python code/app/tests/web/nav_indoor_test.py
```

## 배포 기록 (날짜별)

시간은 한국 시간. 한 번 배포하면 서버 번호(rev)가 두 개씩 생기고, 마지막 번호가 실제로 돌던 버전이다.

| 날짜 · 시간 | rev | 바뀐 것 |
|---|---|---|
| 11/10 13:54~16:11 | 00001~06 | 첫 Cloud Run 배포 · 싱가포르 GPU · 보호자 QR 연결 · 처음 설정 · 넘어짐 감지 · 절전 · 앱 음성 Zephyr 하나로 · 여러 사용자 따로 · "주변 설명해줘" |
| 11/11 15:24 | 00007~08 | 버스 도착(서울 · 인천) · 실내 모드 · TMAP 도보 길 안내(갈림길 · 횡단보도 음성, 벗어나면 다시 찾기, 도착하면 보호자 알림) · `deploy_all.ps1` |
| 11/12 13:37 | 00009~11 | 지하철 다음 열차 · 출입구→승강장 길 · 역 엘리베이터 (KRIC) |
| 11/14 23:32~11/15 00:51 | 00012~17 | 로딩 화면 색 · 처음 설정을 음성으로 · 계단 알림 · "이 버스 몇 번이야?" · 횡단보도 방향 지키기 · 버스 기다리기 |
| 11/24 10:48 | 00018~20 | 실내 탈것 오검출 거르기 · 두 번 눌러 시작 · 집 주소 · 미리보기 크게 |
| 11/24 12:31 | 00021~23 | 카톡 안 브라우저 → 크롬 · 말 겹침 정리 · 점자블록 V6(태규) · 버스 번호 한자어 읽기 · 서버 음성 인식 |
| 11/24 13:59~14:35 | 00024~26 | 끊김 · 느림 고침 · 크롬/사파리 음성 인식 기본 · 경고 짧게 · 말하면 안내 멈춤 · 배포 빠르게 |
| 11/24 22:42 | 00027~29 | 20분 넘으면 버스 · 지하철 길 안내 · 건물 안이면 "먼저 밖으로" · 서버 재시작 반복 고침 · 기능 메뉴 · 점자블록 메뉴 |
| 11/29 13:01 | 00030~31 | 보행자 · 보호자 화면 인식 박스 숨김 |
| 11/29 13:56 | 00032~33 | 경고 빠르게(경고 음성 폰에 미리 받기 · YOLO fp16) · "세이아이" 부르기 |
| 11/29 14:19~14:38 | 00034~37 | "세이아이" 비슷한 말도 인식 · 부르면 "네." 대답 |
| 11/29 18:30 | 00038~39 | 경고 늦음 고침 · 점자블록은 요청할 때만 · 미리보기 크게 |
| 11/29 22:41~22:50 | 00040~42 | 풍경 서버 '준비 중' 반복 고침(GPU 메모리) · 부르는 말 넓힘(에이아이 · AI …) |
| 11/29 23:17 | 00043~44 | "세이아이" 하면 설명 바로 멈춤 · 서 있을 땐 방향 잔소리 안 함 · 주변 설명 두 문장 |
| 11/29 23:55 | 00045~46 | 길 안내 잔소리 · 중지 · 새 목적지 고침 (11/29 밤 실사용) |
| **11/30 16:24** | **00047~48** | **최종.** 아래 참고 |

### 11/30 최종 배포에 들어간 것

광주 팀원 실사용(`4b5a285`)
- 신호등: 색이 바뀔 때만이 아니라 **지금 색**을 말함
- 길 안내 중에도 경고가 끊고 들어옴 (안내는 경고 뒤 다시)
- "길 안내 그만" → 버스 기다리기 · 횡단보도 안내까지 같이 끝 ("길찾기 그만", "목적지 취소"도)
- 주변 설명이 혼자 반복되던 것 고침 (후속 질문도 "세이아이" 불렀을 때만)
- 점자블록은 말로만 켜짐: "세이아이, 점자블록 찾아줘" (점자블럭 · 보도블럭 · 노란블록도 인식)
- 설정 "알림 켜고 끄기": 주의 · 신호등 · 길안내 방향 (위험은 늘 켜짐)

오후 고침(`a4ceced`)
- 신호등 말: "횡단보도 앞이에요. 빨간불이니 멈추세요." (빨간불은 주의 단계 · 진동)
- 사람 방향: 얼굴이 보이면 "다가오는 사람", 뒷모습은 아주 가까울 때만 "앞에 가는 사람"
- 못 알아들은 말은 비슷한 명령으로 되묻기 ("점자블록을 찾을까요?" → 네 / 아니요)
- 횡단보도 길 안내: "곧 횡단보도 앞이에요. 멈추고 신호를 확인하세요."
- 서버 로그에 1분 요약 (탐지를 못 한 건지, 말을 안 한 건지 구분용)

### 남은 것
- 천천히 걸어야 인식 · 음성이 잘 되는 문제: 원인 측정 전 (1분 요약 로그와 `/dev` 처리 시간으로 확인 예정)
- 신호등 · 점자블록: 실제 길에서 다시 확인 필요
