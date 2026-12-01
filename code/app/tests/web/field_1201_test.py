"""12/1 팀원 실사용(광주) 문제 재현:
① 신호등이 경고보다 먼저 · 위험 경고가 신호등을 끊으면 경고 뒤 신호등 다시 (화면에 신호등이 있을 때만)
② 같은 경고 6초 안 반복 안 함  ③ 기다리는 사이 화면에서 사라진 물체는 말하지 않음
④ 점자블록: '블럭' · '점' 한 마디, '전자 블록' 처럼 잘못 적혀도
실행: python code/app/tests/web/field_1201_test.py"""
import asyncio, http.server, threading, functools, json, pathlib, urllib.parse
from playwright.async_api import async_playwright

WEB = str(pathlib.Path(__file__).resolve().parents[2] / 'web')
H = functools.partial(http.server.SimpleHTTPRequestHandler, directory=WEB); H.log_message = lambda *a: None
srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
INIT = """
window.__played=[];
class FakeSR { start(){ window.__rec=this; } abort(){} stop(){} }
Object.defineProperty(window,'webkitSpeechRecognition',{configurable:true,value:FakeSR}); Object.defineProperty(window,'SpeechRecognition',{configurable:true,value:FakeSR});
Object.defineProperty(window,'Audio',{configurable:true,value:function(){ const a={_s:'',_t:null,onended:null,onerror:null,volume:1,playbackRate:1,preload:'',muted:false,paused:true,
 set src(v){a._s=v}, get src(){return a._s},
 play(){ if(!String(a._s).startsWith('blob:')) return Promise.resolve(); const me=a._s; return fetch(me).then(r=>r.text()).then(t=>{ if(a._s!==me) return; window.__played.push(t); a.paused=false;
   a._t=setTimeout(()=>{ a._t=null; a.paused=true; a.onended&&a.onended(); }, /횡단보도/.test(t)?1500:80); }); },
 pause(){ if(a._t){ clearTimeout(a._t); a._t=null; window.__played.push('[끊김]'); } a.paused=true; } }; return a; }});
"""
RED = '횡단보도 앞이에요. 빨간불이니 멈추세요.'


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(channel='chrome')
        pg = await (await b.new_context()).new_page(); errs = []; pg.on('pageerror', lambda e: errs.append(str(e)))
        await pg.route('**/api/tts*', lambda r: r.fulfill(status=200, content_type='audio/mpeg', body=urllib.parse.parse_qs(urllib.parse.urlparse(r.request.url).query).get('t', [''])[0].encode()))
        await pg.add_init_script(INIT)
        await pg.goto(f'http://127.0.0.1:{srv.server_port}/index.html', wait_until='domcontentloaded'); await asyncio.sleep(1.5)
        await pg.mouse.click(200, 300); await asyncio.sleep(0.5)
        ev = lambda m: pg.evaluate("(m)=>handle(m)", m)
        dets = lambda d: ev({'type': 'dets', 't': 0, 'W': 1, 'H': 1, 'd': d})
        reset = lambda: pg.evaluate("()=>{ speech.stop(); S.saidWarn={}; S.spokeReady=true; window.__played=[]; }")
        CAR = [7, 'car', .4, .4, .6, .8]; LIGHT = [9, 'traffic_light', .45, .1, .5, .2]
        warn = lambda text, prio, tid=7, cls='car': ev({'type': 'warn', 'text': text, 'prio': prio, 'track_id': tid, 'cls': cls})

        # ① 같이 오면 신호등 먼저
        await reset(); await dets([CAR, LIGHT])
        await warn('1시 방향, 차량에 유의하세요.', 2); await warn(RED, 2, None, 'traffic_light'); await asyncio.sleep(3)
        p1 = await pg.evaluate("window.__played"); print('① 같이', p1)
        assert p1[0] == RED and '1시 차량 조심하세요.' in p1, p1
        # 위험이 신호등을 끊으면 → 경고 뒤 신호등 다시
        await reset(); await dets([CAR, LIGHT])
        await warn(RED, 2, None, 'traffic_light'); await asyncio.sleep(0.9)
        await warn('12시 방향, 차량에 유의하세요.', 3); await asyncio.sleep(4)
        p2 = await pg.evaluate("window.__played"); print('① 끊김', p2)
        assert p2 == [RED, '[끊김]', '위험해요. 12시 차량.', RED], p2
        # 신호등이 화면에서 사라졌으면 다시 말하지 않음
        await reset(); await dets([CAR, LIGHT])
        await warn(RED, 2, None, 'traffic_light'); await asyncio.sleep(0.9)
        await warn('11시 방향, 차량에 유의하세요.', 3); await dets([CAR]); await asyncio.sleep(4)
        p3 = await pg.evaluate("window.__played"); print('① 사라짐', p3)
        assert p3 == [RED, '[끊김]', '위험해요. 11시 차량.'], p3

        # ② 같은 경고 6초 안 반복 안 함 (위험으로 올라가면 말함)
        await reset(); await dets([CAR])
        for _ in range(3):
            await warn('2시 방향, 차량에 유의하세요.', 2); await asyncio.sleep(0.8)
        await warn('2시 방향, 차량에 유의하세요.', 3); await asyncio.sleep(1.5)
        p4 = await pg.evaluate("window.__played"); print('② 반복', p4)
        assert p4 == ['2시 차량 조심하세요.', '위험해요. 2시 차량.'], p4

        # ③ 신호등을 말하는 동안 기다린 차량 경고: 그 사이 차가 지나가면 말하지 않음
        await reset(); await dets([CAR, LIGHT])
        await warn(RED, 2, None, 'traffic_light'); await asyncio.sleep(0.9)
        await warn('3시 방향, 차량에 유의하세요.', 2); await dets([LIGHT]); await asyncio.sleep(2.5)
        p5 = await pg.evaluate("window.__played"); print('③ 지나감', p5)
        assert p5 == [RED], p5
        # 대조: 차가 아직 있으면 말함
        await reset(); await dets([CAR, LIGHT])
        await warn(RED, 2, None, 'traffic_light'); await asyncio.sleep(0.9)
        await warn('4시 방향, 차량에 유의하세요.', 2); await asyncio.sleep(2.5)
        p6 = await pg.evaluate("window.__played"); print('③ 대조', p6)
        assert p6 == [RED, '4시 차량 조심하세요.'], p6

        # ④ 점자블록 말
        for t, want in [('블럭', 'tactile_start'), ('점', 'tactile_start'), ('보도블럭', 'tactile_start'), ('전자블록찾아줘', 'tactile_start'),
                        ('블럭꺼줘', 'tactile_stop'), ('여기 어디야', 'where'), ('지금 어디쯤이야', 'where'), ('내 위치 알려줘', 'where'), ('얼마나 남았어', 'remain'), ('몇 분 더 걸어야 돼', 'remain'), ('언제 도착해', 'remain'), ('엘리베이터 어디야', 'elevator'), ('점자블록 어디야', 'tactile_start'), ('버스 몇 분 남았어', 'bus'), ('주변환경', 'scene'), ('주변 환경 알려줘', 'scene'), ('주위 환경 설명해줘', 'scene'), ('주변', 'scene'), ('주변상황', 'scene'), ('점심먹자', None), ('전자레인지', None), ('버스언제와', 'bus')]:
            got = await pg.evaluate("(t)=>parseCommand(t)", t); print('④', t, got)
            assert got == want, (t, got)
        # ⑤ 얼마나 남았어: 길 안내 중이면 남은 거리 · 분
        await reset()
        await pg.evaluate("()=>{ NAV.on=true; NAV.dest={name:'인하대역'}; NAV.rem=640; NAV.pace=1/67; runCommand('remain'); }"); await asyncio.sleep(1)
        p7 = await pg.evaluate("window.__played"); print('⑤ 남음', p7)
        assert p7 == ['인하대역까지 약 640미터, 걸어서 10분쯤 남았어요.'], p7
        await reset(); await pg.evaluate("()=>{ NAV.on=false; NAV.dest=null; runCommand('remain'); }"); await asyncio.sleep(1)
        p8 = await pg.evaluate("window.__played"); print('⑤ 안내 아님', p8); assert '길 안내 중이 아니에요' in p8[0], p8
        assert not errs, errs
        print('field 12/1 ok')
        await b.close()

asyncio.run(main())
