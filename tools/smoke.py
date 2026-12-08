# 파갑 자동 고장 검사 — GitHub가 새 버전을 반영하기 전에 실행해요.
# 게임을 실제 크롬으로 켜서 오류가 나는지, 빠진 그림이 없는지 확인합니다.
import os, re, sys, json, threading, functools, http.server, socketserver
from playwright.sync_api import sync_playwright

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else '.')
CHROME = os.environ.get('CHROME', '/usr/bin/google-chrome')
problems = []

# 검사용 사본: 게임 안쪽 변수에 접근할 수 있는 통로(__e)를 하나 붙여요
src = open(os.path.join(ROOT, 'index.html'), encoding='utf-8').read()
blocks = [(m.end(), src.index('</script>', m.end())) for m in re.finditer(r'<script>', src)]
a, i = max(blocks, key=lambda t: t[1] - t[0])  # 가장 큰 스크립트 = 게임 본체
j = src.rfind('}', a, i)
open(os.path.join(ROOT, '_smoke.html'), 'w', encoding='utf-8').write(src[:j] + ';window.__e=c=>eval(c);' + src[j:])

class Q(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
srv = socketserver.TCPServer(('127.0.0.1', 0), functools.partial(Q, directory=ROOT))
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f'http://127.0.0.1:{port}/'

# 서비스워커가 미리 받아 두는 파일 목록이 실제로 있는지
sw = open(os.path.join(ROOT, 'sw.js'), encoding='utf-8').read()
m = re.search(r'FILES\s*=\s*\[(.*?)\]', sw, re.S)
if m:
    for f in re.findall(r"['\"]([^'\"]+)['\"]", m.group(1)):
        p = os.path.join(ROOT, f.lstrip('./')) if f not in ('./', '.') else None
        if p and not os.path.exists(p):
            problems.append(f'sw.js 목록에 있는데 파일이 없음: {f}')

with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path=CHROME, args=['--autoplay-policy=no-user-gesture-required'])
    for label, query in (('개발 모드', ''), ('출시 모드', '?rel=1')):
        pg = b.new_page(viewport={'width': 360, 'height': 740})
        errs = []
        pg.on('pageerror', lambda e: errs.append(f'[{label}] 스크립트 오류: {e}'))
        pg.on('response', lambda r: r.status >= 400 and r.url.startswith(BASE) and errs.append(f'[{label}] 파일 없음({r.status}): {r.url[len(BASE):]}'))
        pg.add_init_script("try{localStorage.setItem('dragon-tower-opt',JSON.stringify({music:false,sfx:false}))}catch(e){}")
        pg.goto(BASE + '_smoke.html' + query)
        pg.wait_for_timeout(2500)
        if len(pg.evaluate('document.body.innerText').strip()) < 5:
            errs.append(f'[{label}] 첫 화면이 비어 있음')

        def E(code, what):
            try:
                pg.evaluate('c=>window.__e(c)', code)
            except Exception as e:
                errs.append(f'[{label}] {what} 실패: {str(e).splitlines()[0]}')

        if label == '개발 모드':
            # 그림 파일이 전부 있는지 (몬스터·카드·영웅 스킨)
            L = []
            mm = re.search(r'const MK=\[(.*?)\]', src, re.S)
            if mm: L += ['img/m/%s.webp' % k for k in re.findall(r'"([^"]+)"', mm.group(1))]
            mc = re.search(r'const CK=new Set\(\[(.*?)\]\)', src, re.S)
            if mc: L += ['img/c/%s.webp' % k for k in re.findall(r'"([^"]+)"', mc.group(1))]
            try: L += pg.evaluate("()=>{const H=window.__e('H'),L=[];for(const k in H)(H[k].skins||[]).forEach(s=>L.push('img/h/'+k+'_'+s[0]+'.webp'));return L}")
            except Exception as e: errs.append(f'[그림] 영웅 목록 읽기 실패: {str(e).splitlines()[0]}')
            if len(L) < 50: errs.append(f'[그림] 그림 목록을 읽지 못함({len(L)}개)')
            missing = [u for u in L if not os.path.exists(os.path.join(ROOT, u))]
            for u in missing:
                errs.append(f'[그림] 파일 없음: {u}')

        # 화면 몇 개 열어 보기
        E("MOD=null;M='heroes';render()", '영웅 화면'); pg.wait_for_timeout(400)
        E("MOD=null;M='col';render()", '도감 화면'); pg.wait_for_timeout(400)
        E("MOD=null;M='title';render()", '타이틀 화면'); pg.wait_for_timeout(300)

        # 영웅마다 전투를 잠깐 해 보기
        try: heroes = pg.evaluate("()=>Object.keys(window.__e('H'))")
        except Exception as e:
            heroes = []; errs.append(f'[{label}] 게임 본체를 읽지 못함: {str(e).splitlines()[0]}')
        for h in heroes:
            E(f"MOD=null;newRun('{h}','tower',0);MOD=null;startBattle('battle')", f'{h} 전투 시작')
            pg.wait_for_timeout(700)
            for _ in range(2):
                for _ in range(3):
                    E("busy=false;MOD=null;if(B&&B.hand){const i=B.hand.findIndex(c=>cost(c)<=B.energy);if(i>=0)A.play(i)}", f'{h} 카드 사용')
                    pg.wait_for_timeout(450)
                E("busy=false;MOD=null;if(B)endTurn()", f'{h} 턴 넘기기')
                pg.wait_for_timeout(1300)
        problems += errs
        pg.close()
    b.close()
srv.shutdown()
os.remove(os.path.join(ROOT, '_smoke.html'))

seen = []
for p in problems:
    if p not in seen: seen.append(p)
out = ('## ✅ 고장 검사 통과' if not seen else '## ❌ 고장 검사 실패 — 새 버전을 반영하지 않았어요\n' + '\n'.join('- ' + p for p in seen[:60]))
print(out)
if os.environ.get('GITHUB_STEP_SUMMARY'):
    open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8').write(out + '\n')
sys.exit(1 if seen else 0)
