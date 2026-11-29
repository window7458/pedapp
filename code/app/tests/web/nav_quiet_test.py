"""11/29 밤 사용자 실사용 문제 재현 (서버 없이, 길찾기 · GPS · 센서 가짜):
① 집에 서 있는데(GPS만 튐) "오른쪽으로 가야 해요"가 계속 → 걷지 않으면 말하지 않음 (걸으면 말함: 대조)
② 경고 바로 뒤엔 방향 잔소리 안 함
③ "세이 ci 청라자이아파트 가자" → 'ci' 빼고 검색 · 못 찾아도 예전 안내(인하대역)는 멈춤
④ 중지를 누르면 길 안내도 끝 · 늦게 온 길찾기 응답이 안내를 되살리지 않음
실행: python code/app/tests/web/nav_quiet_test.py"""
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
        asked = []; delay = {'s': 0}
        async def nav(r):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(r.request.url).query).get('q', [''])[0]; asked.append(q)
            if delay['s']: await asyncio.sleep(delay['s'])
            if '청라' in q: await r.fulfill(status=404, content_type='application/json', body=json.dumps({'detail': 'x'}))
            else: await r.fulfill(status=200, content_type='application/json', body=json.dumps(PLAN, ensure_ascii=False))
        await pg.route('**/api/nav?*', nav)
        await pg.add_init_script(INIT + "window.__walk=false;")
        await pg.goto(f'http://127.0.0.1:{srv.server_port}/index.html', wait_until='domcontentloaded'); await asyncio.sleep(1.5)
        await pg.evaluate("()=>{ window.SayEyeSensors.walking=()=>window.__walk; }")
        hear = lambda t: pg.evaluate(f"window.__insight.handleSpeech([{json.dumps(t, ensure_ascii=False)}])")
        # 집에서 GPS 가 몇 m씩 튀는 것: 북쪽을 보고 서 있음
        ticks = """async (n)=>{ HEAD.v=0; NAV.startAt=0; NAV.dirSaidAt=0; S.warnAt=S.warnAt||0;
            for(let i=0;i<n;i++){ const j=(i%%2?1:-1)*0.00006; await navTick({latitude:%f+j, longitude:%f-j, accuracy:12, speed:0.3+(i%%3)*0.3, heading:null}); NAV.dirSaidAt=0; } }""" % O
        await hear('인하대역 가자'); await asyncio.sleep(2.5)
        assert await pg.evaluate("NAV.on"), 'nav not started'
        await pg.evaluate("()=>{ window.__played=[]; }"); await pg.evaluate(ticks, 8); await asyncio.sleep(2.5)
        p1 = await pg.evaluate("window.__played"); print('① 서 있음', p1); assert not any('가야 해요' in t for t in p1), p1
        await pg.evaluate("()=>{ window.__walk=true; window.__played=[]; S.warnAt=performance.now(); }"); await pg.evaluate(ticks, 4); await asyncio.sleep(2)
        p2 = await pg.evaluate("window.__played"); print('② 경고 직후', p2); assert not any('가야 해요' in t for t in p2), p2
        await pg.evaluate("()=>{ S.warnAt=0; window.__played=[]; }"); await pg.evaluate(ticks, 4); await asyncio.sleep(2.5)
        p3 = await pg.evaluate("window.__played"); print('대조: 걷는 중', p3); assert any('오른쪽으로 가야 해요' in t for t in p3), p3
        await pg.evaluate("()=>{ window.__walk=false; window.__played=[]; }")
        await pg.evaluate("window.__insight.handleSpeech(['세이 ci 청라자이아파트 가자'])"); await asyncio.sleep(3)
        print('③ 검색어', asked[-1], 'NAV.on', await pg.evaluate("NAV.on"), await pg.evaluate("window.__played"))
        assert asked[-1] == '청라자이아파트', asked; assert not await pg.evaluate("NAV.on")
        await c.set_geolocation({'latitude': O[0] + 1e-6, 'longitude': O[1], 'accuracy': 5})   # 가짜 GPS 다시 (플레이라이트가 두 번째 요청에 시간 초과)
        await hear('인하대역 가자')
        for _ in range(40):
            if await pg.evaluate("NAV.on"): break
            await asyncio.sleep(0.25)
        assert await pg.evaluate("NAV.on"), (asked, await pg.evaluate("window.__played.slice(-4)"))
        await pg.evaluate("stop()"); await asyncio.sleep(0.5); assert not await pg.evaluate("NAV.on || TRIP.on || !!NAV.dest")
        await pg.evaluate("()=>{ window.__played=[]; window.__walk=true; }"); await pg.evaluate(ticks, 4); await asyncio.sleep(1.5)
        p4 = await pg.evaluate("window.__played"); print('④ 중지 뒤', p4); assert p4 == [], p4
        delay['s'] = 2; await c.set_geolocation({'latitude': O[0], 'longitude': O[1], 'accuracy': 5}); await hear('인하대역 가자'); await asyncio.sleep(0.5); await pg.evaluate("stop()"); await asyncio.sleep(3)
        print("late", await pg.evaluate("NAV.on"), len(asked)); assert not await pg.evaluate("NAV.on") and len(asked) == 4, asked   # 늦은 응답이 실제로 왔는데도 안내가 안 살아남
        assert not errs, errs
        print('nav quiet ok')
        await b.close()

asyncio.run(main())
