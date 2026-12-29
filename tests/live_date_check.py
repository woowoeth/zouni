#!/usr/bin/env python3
"""首页和行程页按访客当天重算季节与默认出发日（静态 HTML 仍是建站当天，给没 JS 的人和搜索引擎）。

用法（项目根目录；先建好站）：
    python3 tests/live_date_check.py build/site
    python3 tests/live_date_check.py build/site --shots /tmp/live_date

把浏览器日期分别固定成 2026-12-29 和 2027-04-15，断言：
  L1  首页刊头是「年 · 月份」，日期条是「今天 M/D 周X 出发」
  L2  「现在去正好」里露出来的卡片，所选日期都落在 data-ws～data-we 里
  L3  过了窗口的秋冬线（如厦门、桂林，窗口到 11/30）不在「现在去正好」
  L4  冬天的哈尔滨 / 雪乡在 12/29 应出现在「现在去正好」，不能还停在「下个月正好」
  L5  封面气温月份跟当天走
  L6  没选过日期时，三亚 4 天线默认出发日不早于当天，且在最好的日子里
  L7  关掉 JS 时首页仍是建站当天的刊头（SEO / 无脚本）
"""
import datetime, os, re, sys
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
A = sys.argv[1:]
SITE = os.path.abspath(A[0]) if A and not A[0].startswith('--') else os.path.join(ROOT, 'build', 'site')
SHOTS = A[A.index('--shots') + 1] if '--shots' in A else None
if SHOTS: os.makedirs(SHOTS, exist_ok=True)

MONTHS = '一二三四五六七八九十'
WD = '日一二三四五六'
oks, fails = [], []


def check(name, cond, detail=''):
    (oks if cond else fails).append(name + (('  → ' + str(detail)[:400]) if (not cond and detail != '') else ''))


def mname(m):
    return (MONTHS[m - 1] if m <= 10 else ('十一' if m == 11 else '十二')) + '月'


def in_win(md, a, b):
    if not a or not b: return False
    return (md >= a or md <= b) if a > b else (a <= md <= b)


def serve():
    import functools, http.server, socketserver, threading
    class Q(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a): pass
    socketserver.TCPServer.allow_reuse_address = True
    srv = socketserver.ThreadingTCPServer(('127.0.0.1', 0), functools.partial(Q, directory=SITE))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, 'http://127.0.0.1:%d' % srv.server_address[1]


def fake_clock(iso):
    return """
      (function(){
        var FIXED = new Date('%sT12:00:00+08:00').getTime();
        var Real = Date;
        function Fake(){
          if (arguments.length === 0) return new Real(FIXED);
          if (arguments.length === 1) return new Real(arguments[0]);
          return new Real(arguments[0], arguments[1], arguments[2]||1, arguments[3]||0, arguments[4]||0, arguments[5]||0, arguments[6]||0);
        }
        Fake.now = function(){ return FIXED; };
        Fake.parse = Real.parse;
        Fake.UTC = Real.UTC;
        Fake.prototype = Real.prototype;
        window.Date = Fake;
      })();
    """ % iso


def home_ready(pg):
    pg.wait_for_function("document.documentElement.getAttribute('data-hb')==='1' || document.documentElement.getAttribute('data-hb')==='err'", timeout=20000)
    pg.wait_for_timeout(200)


srv, B = serve()
built_html = open(os.path.join(SITE, 'index.html'), encoding='utf-8').read()
built_mast = re.search(r'<div class="mast">.*?<small>([^<]+)</small>', built_html, re.S)
built_today = re.search(r'data-built="(\d{4}-\d\d-\d\d)"', built_html)
check('L7 没 JS 时首页 HTML 仍带建站当天的刊头', bool(built_mast and built_today), (built_mast.group(1) if built_mast else None, built_today.group(1) if built_today else None))

CASES = ['2026-12-29', '2027-04-15']

with sync_playwright() as p:
    br = p.chromium.launch()
    for iso in CASES:
        day = datetime.date.fromisoformat(iso)
        md = day.strftime('%m-%d')
        ctx = br.new_context(viewport={'width': 390, 'height': 844}, locale='zh-CN', timezone_id='Asia/Shanghai')
        ctx.add_init_script(fake_clock(iso))
        pg = ctx.new_page()
        pg.goto(B + '/', wait_until='networkidle')
        home_ready(pg)
        mast = pg.inner_text('.mast small').strip()
        bar = pg.inner_text('.hdt b').strip()
        want_mast = '%d · %s' % (day.year, mname(day.month))
        want_bar = '今天 %d/%d 周%s 出发' % (day.month, day.day, WD[(day.weekday() + 1) % 7])
        check('L1 %s 刊头是「%s」' % (iso, want_mast), mast == want_mast, mast)
        check('L1 %s 日期条是「%s」' % (iso, want_bar), bar == want_bar, bar)

        now_cards = pg.evaluate("""() => [...document.querySelectorAll('#now .items li')].map(li => ({
            h: li.getAttribute('data-h') || ((li.querySelector('h3 a')||{}).getAttribute('href')||''),
            t: ((li.querySelector('h3')||{}).innerText||'').trim(),
            ws: li.dataset.ws || '', we: li.dataset.we || '', hidden: li.hidden
        }))""")
        shown = [c for c in now_cards if not c['hidden']]
        bad = [c for c in now_cards if not in_win(md, c['ws'], c['we'])]
        check('L2 %s 「现在去正好」列表里每条都在最好的日子窗口内（含尚未展开的）' % iso, now_cards and not bad, bad[:4])
        check('L2 %s 首屏至少有一张当季卡' % iso, len(shown) >= 1, len(shown))

        names = ' '.join(c['t'] for c in now_cards)
        now_all = names
        if iso == '2026-12-29':
            check('L3 2026-12-29 厦门不在「现在去正好」（窗口 10/1–11/30）', '厦门' not in names, names[:200])
            check('L3 2026-12-29 桂林不在「现在去正好」（窗口到 11/30）', '桂林' not in names, names[:200])
            nxt = pg.inner_text('#nextm') if pg.locator('#nextm').count() else ''
            check('L4 2026-12-29 哈尔滨在「现在去正好」', '哈尔滨' in now_all, now_all[:240])
            check('L4 2026-12-29 雪乡在「现在去正好」', '雪乡' in now_all, now_all[:240])
            check('L4 2026-12-29 哈尔滨 / 雪乡不再停在「下个月正好」', '哈尔滨' not in nxt and '雪乡' not in nxt, nxt[:200])

        chip = pg.inner_text('.cv .chips').strip()
        check('L5 %s 封面气温写当天月份' % iso, ('%d 月' % day.month) in chip, chip)

        ns = pg.inner_text('.now .ns').strip()
        n_txt = int(re.search(r'(\d+)', ns).group(1)) if re.search(r'(\d+)', ns) else -1
        check('L2 %s 「现在去正好」条数和窗口内卡片对得上（含封面，允许差 1）' % iso, abs(n_txt - (len(now_cards) + 1)) <= 1 or abs(n_txt - len(now_cards)) <= 1, (ns, len(now_cards), n_txt))

        chips = pg.evaluate("""() => [...document.querySelectorAll('.dchips button')].map(b => b.textContent.trim())""")
        check('L2 %s 天数 chip 带条数' % iso, all(re.search(r'\d+$', c) for c in chips), chips)

        if SHOTS:
            pg.screenshot(path=os.path.join(SHOTS, 'home_%s.png' % iso), full_page=False)

        pg.goto(B + '/trip/sy4/', wait_until='networkidle')
        pg.wait_for_timeout(300)
        start = pg.evaluate("document.querySelector('.dpk') && document.querySelector('.dpk').value")
        best = pg.evaluate("document.querySelector('.dt') && document.querySelector('.dt').dataset.best")
        check('L6 %s 三亚默认出发日不早于当天' % iso, bool(start) and start >= iso, start)
        if best and ',' in best:
            a, b = best.split(',', 1)
            check('L6 %s 三亚默认出发日落在最好的日子 %s–%s' % (iso, a, b), in_win(start[5:], a, b), start)
        ctx.close()
    br.close()

srv.shutdown()
for x in oks: print('✓', x)
for x in fails: print('✗', x)
print('\n访客日期：%d 过 · %d 红' % (len(oks), len(fails)))
sys.exit(1 if fails else 0)
