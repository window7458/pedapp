"""11/30 팀원 실사용(광주) 문제 재현:
③ 길 안내 중 경고가 안 나옴 · 길 안내가 안 꺼짐  ④ 주변 설명을 한 번 했는데 여러 번 (로그: 90초에 /api/scene 11번)
⑤ 점자블록은 "점자블록 찾아줘"라고 말해야 (크롬이 '점자블럭' · '보도블럭'으로 적어도)  · 설정의 알림 켜고 끄기
실행: python code/app/tests/web/field_1130_test.py"""
import asyncio, http.server, threading, functools, json, pathlib, urllib.parse
from playwright.async_api import async_playwright

WEB = str(pathlib.Path(__file__).resolve().parents[2] / 'web')
H = functools.partial(http.server.SimpleHTTPRequestHandler, directory=WEB); H.log_message = lambda *a: None
srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
O = (37.4500, 126.6560)
def pt(dn, de): return (O[0] + dn / 111320, O[1] + de / (111320 * 0.7934))
E = pt(0, 300)                                              # 목적지: 동쪽 300 m (북쪽을 보고 서 있으면 '오른쪽')
PLAN = dict(dest=dict(name='인하대역', lat=E[0], lon=E[1]), intro='인하대역까지 걸어서 4분이에요.', mode='walk',
            steps=[dict(lat=E[0], lon=E[1], kind='arrive', text='도착했어요.')], line=[[O[0], O[1]], [E[0], E[1]]], distance=300, minutes=4, first='동쪽으로 가세요.')
INIT = """
window.__played=[];
class FakeSR { start(){ window.__rec=this; } abort(){} stop(){} }
Object.defineProperty(window,'webkitSpeechRecognition',{configurable:true,value:FakeSR}); Object.defineProperty(window,'SpeechRecognition',{configurable:true,value:FakeSR});
Object.defineProperty(window,'Audio',{configurable:true,value:function(){ const a={_s:'',_t:null,_txt:null,onended:null,onerror:null,volume:1,playbackRate:1,preload:'',muted:false,
 set src(v){a._s=v}, get src(){return a._s},
 play(){ if(!String(a._s).startsWith('blob:')) return Promise.resolve(); const me=a._s; return fetch(me).then(r=>r.text()).then(t=>{ if(a._s!==me) return; a._txt=t; window.__played.push(t); a._t=setTimeout(()=>{ a._t=null;  a._txt=null; a.onended&&a.onended(); }, 60); }); },
 pause(){ if(a._t){ clearTimeout(a._t); a._t=null;  } a._txt=null; } }; return a; }});
"""


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(channel='chrome', args=['--use-fake-ui-for-media-stream','--use-fake-device-for-media-stream'])
        c = await b.new_context(permissions=['geolocation'], geolocation={'latitude': O[0], 'longitude': O[1], 'accuracy': 5})
        pg = await c.new_page(); errs = []; pg.on('pageerror', lambda e: errs.append(str(e)))
        await pg.route('**/api/tts*', lambda r: r.fulfill(status=200, content_type='audio/mpeg', body=urllib.parse.parse_qs(urllib.parse.urlparse(r.request.url).query).get('t',[''])[0].encode()))
        scene_n = []
        async def scene(r):
            scene_n.append(1); await asyncio.sleep(0.3)
            await r.fulfill(status=200, content_type='application/json', body=json.dumps({'answer': '앞에 횡단보도가 있고 오른쪽에 편의점이 있어요.'}, ensure_ascii=False))
        await pg.route('**/api/scene', scene)
        await pg.route('**/api/nav?*', lambda r: r.fulfill(status=200, content_type='application/json', body=json.dumps(PLAN, ensure_ascii=False)))
        await pg.add_init_script(INIT.replace("a._t=setTimeout(()=>{ a._t=null;  a._txt=null; a.onended&&a.onended(); }, 60)", "a._t=setTimeout(()=>{ a._t=null;  a._txt=null; a.onended&&a.onended(); }, /^(앞으로|50미터|지금|인하대역)/.test(t)?1500:60)"))
        await pg.goto(f'http://127.0.0.1:{srv.server_port}/index.html', wait_until='domcontentloaded'); await asyncio.sleep(1.5)
        await pg.mouse.click(200, 300); await asyncio.sleep(0.5)
        fin = "(t)=>{ const R=window.__rec; const a=[{transcript:t}]; a.isFinal=true; R.onresult({resultIndex:0, results:[a]}); }"
        I = "window.__insight"
        # ⑤ 점자블록: 크롬이 다르게 적어도
        for t in ['점자블록찾아줘', '점자블럭찾아줘', '보도블럭찾아줘', '점자블록어디있어']:
            assert await pg.evaluate(f"{I}.parseCommand({json.dumps(t, ensure_ascii=False)})") == 'tactile_start', t
        assert await pg.evaluate(f"{I}.parseCommand('점자블럭그만')") == 'tactile_stop'
        for t in ['길안내그만', '길안내꺼줘', '길찾기그만해', '안내종료해줘', '목적지취소']:
            assert await pg.evaluate(f"{I}.parseCommand({json.dumps(t, ensure_ascii=False)})") == 'nav_stop', t
        print('⑤ 명령 ok')
        # ④ 주변 설명: 한 번 부르면 한 번만 (부르지 않은 말 · 자기 목소리로 또 묻지 않음)
        await pg.evaluate(fin, '세이아이 주변 설명해줘'); await asyncio.sleep(2)
        for t in ['앞에 횡단보도가 있고', '오른쪽에 편의점', '네 그렇구나', '저기 뭐야']:
            await pg.evaluate(fin, t); await asyncio.sleep(0.8)
        print('④ 주변 설명 호출', len(scene_n), await pg.evaluate('window.__played'), await pg.evaluate("document.querySelector('#earText').textContent")); assert len(scene_n) == 1, scene_n
        await pg.evaluate(fin, '세이아이 간판에 뭐라고 써 있어'); await asyncio.sleep(1.5)
        assert len(scene_n) == 2, ('부르고 이어 묻기는 돼야 함', scene_n)
        # 설명 기다리는 중 '그만' → 늦게 온 설명은 말하지 않음
        await pg.evaluate("()=>{ window.__played=[]; }")
        await pg.evaluate(fin, '세이아이 주변 설명해줘'); await asyncio.sleep(0.1); await pg.evaluate(f"{I}.handleSpeech(['그만'])"); await asyncio.sleep(1.5)
        pl = await pg.evaluate("window.__played"); print('④ 그만 뒤', pl); assert not any('편의점' in x for x in pl), pl
        # ③ 길 안내 말 중에도 경고는 바로 (예전: 줄에서 2.5초 기다리다 버려짐)
        await c.set_geolocation({'latitude': O[0] + 1e-6, 'longitude': O[1], 'accuracy': 5})
        await pg.evaluate(f"{I}.handleSpeech(['인하대역 가자'])")
        for _ in range(40):
            if await pg.evaluate("NAV.on"): break
            await asyncio.sleep(0.25)
        assert await pg.evaluate("NAV.on"), 'nav not started'
        await pg.evaluate("()=>{ window.__played=[]; speech.push('nav','앞으로 120미터 쭉 가세요.'); }"); await asyncio.sleep(0.3)
        await pg.evaluate(f"()=>{I}.handle({{type:'warn', text:'1시 방향, 자전거에 유의하세요.', prio:2}})"); await asyncio.sleep(3.5)
        pl = await pg.evaluate("window.__played"); print('③ 길 안내 중 경고', pl)
        assert '1시 자전거 조심하세요.' in pl, pl
        assert '앞으로 120미터 쭉 가세요.' in pl[pl.index('1시 자전거 조심하세요.'):], ('끊긴 길 안내는 경고 뒤에 다시', pl)
        # ③ 길 안내 그만: 버스 기다리기 · 횡단보도까지 끝
        await pg.evaluate("()=>{ BUSW.on=true; BUSW.iv=setInterval(()=>{},99999); CROSS.on=true; TRIP.on=true; }")
        await pg.evaluate(f"{I}.handleSpeech(['길안내 그만'])"); await asyncio.sleep(0.5)
        st = await pg.evaluate("[NAV.on, TRIP.on, BUSW.on, CROSS.on]"); print('③ 길 안내 그만', st); assert st == [False]*4, st
        # 중지 버튼도 같음
        await pg.evaluate("()=>{ BUSW.on=true; CROSS.on=true; S.running=true; }"); await pg.evaluate("stop()")
        assert await pg.evaluate("[BUSW.on, CROSS.on]") == [False, False]
        # 설정: 주의 알림 끔 · 신호등 알림 끔
        await asyncio.sleep(1.5); await pg.evaluate("()=>{ window.__played=[]; S.caution=false; S.lights=false; }")
        await pg.evaluate(f"()=>{I}.handle({{type:'warn', text:'2시 방향, 사람에 유의하세요.', prio:2}})")
        await pg.evaluate(f"()=>{I}.handle({{type:'warn', text:'앞 신호등 빨간불이에요.', prio:1}})")
        await pg.evaluate(f"()=>{I}.handle({{type:'warn', text:'12시 방향, 차량에 유의하세요.', prio:3}})"); await asyncio.sleep(1.5)
        pl = await pg.evaluate("window.__played"); print('설정 끔', pl); assert pl == ['위험해요. 12시 차량.'], pl
        await pg.evaluate("()=>{ window.__played=[]; S.caution=true; S.lights=true; }")
        await pg.evaluate(f"()=>{I}.handle({{type:'warn', text:'앞 신호등 빨간불이에요.', prio:1}})"); await asyncio.sleep(1)
        assert await pg.evaluate("window.__played") == ['앞 신호등 빨간불이에요.']
        assert await pg.evaluate("document.querySelectorAll('#oCaution,#oLights,#oNavDir').length") == 3
        assert not errs, errs
        print('field 11/30 ok')
        await b.close()

asyncio.run(main())
