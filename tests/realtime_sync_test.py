"""
List_safeteam 실시간 자동 동기화 검증 스크립트
- 저장소의 index.html 을 로컬 HTTP 로 띄우고, Supabase 요청은 모두 가짜 DB(localdb.test)로 가로챈다.
  (실제 운영 DB에는 어떤 요청도 나가지 않는다 — hosts 로 검증한다)
- 5초 폴링 / 포커스·탭 복귀 즉시 동기화 / 중복 요청 방지 가드 / 동일 데이터 무렌더 / 변경 반영,
  모달·도면 편집 모드·구매·설정 드로어·input 포커스 중 보류 후 종료 시 반영,
  선택 구역·검색어·탭·스크롤(데스크탑 칼럼별 .col-scroll / 모바일 창) 유지,
  Realtime(WebSocket) 이벤트 반영, WebSocket 실패·Publication 거부 시 5초 폴링 백업을 확인한다.
사용: PLAYWRIGHT_BROWSERS_PATH=... LD_LIBRARY_PATH=... python3 tests/realtime_sync_test.py
"""
import json, threading, functools, http.server, socketserver, sys, os, re, time, tempfile

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.environ.get('SHOTS_DIR', os.path.join(tempfile.gettempdir(), 'list_safeteam_rt_shots'))
os.makedirs(OUT, exist_ok=True)

ZONES = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'HOSE', 'EQUIP', 'EXT']
NEW_ITEM_AT = '2026-12-18T10:00:00+09:00'
WS_RE = re.compile(r'^ws://localdb\.test/.*')

db = {}


def reset_db():
    db.clear()
    db['items'] = []
    for i in range(30):
        db['items'].append({
            'id': str(i + 1),
            'zone_id': ZONES[i % len(ZONES)],
            'name': f'시험 자재 {i + 1}',
            'spec': f'{i + 1}호 규격',
            'quantity': 5 + i,
            'unit': '개',
            'photo_url': '',
            'updated_at': '2026-12-17T09:00:00+09:00',
        })
    db['logs'] = []
    for i in range(12):
        db['logs'].append({
            'id': str(100 + i),
            'item_id': str((i % 30) + 1),
            'zone_id': ZONES[i % len(ZONES)],
            'item_name': f'시험 자재 {(i % 30) + 1}',
            'delta': -1 if i % 2 else 2,
            'after_qty': 20 - i,
            'created_at': f'2026-12-17T{8 + (i % 10):02d}:15:00+09:00',
        })
    db['zones'] = [{'id': z, 'name': z, 'sort_order': i} for i, z in enumerate(ZONES)]
    db['writes'] = []
    db['gets'] = {'items': 0, 'logs': 0, 'zones': 0}
    db['hosts'] = set()
    db['nextid'] = 1000


def item(iid):
    return next(it for it in db['items'] if it['id'] == str(iid))


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


class Server(socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def serve():
    httpd = Server(('127.0.0.1', 0), functools.partial(Handler, directory=ROOT))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd.server_address[1]


def route_handler(route):
    req = route.request
    url = req.url
    path = url.split('?')[0]
    if '127.0.0.1' in url or 'localhost' in url:
        return route.continue_()
    host = url.split('/')[2] if '://' in url else url
    db['hosts'].add(host)
    if 'localdb.test' not in url:
        # 운영 Supabase 등 바깥으로는 절대 나가지 않게 막는다
        return route.abort()
    method = req.method
    if method in ('POST', 'PATCH', 'DELETE', 'PUT'):
        db['writes'].append((method, path))
        if path.endswith('/rest/v1/stock_logs') and method == 'POST':
            body = json.loads(req.post_data or '{}')
            db['nextid'] += 1
            row = dict(body)
            row['id'] = str(db['nextid'])
            row['created_at'] = '2026-12-18T08:20:00+09:00'
            db['logs'].insert(0, row)
            return route.fulfill(status=201, content_type='application/json', body=json.dumps([row]))
        if path.endswith('/rest/v1/stock_logs') and method == 'DELETE':
            if 'id=not.is.null' in url:
                db['logs'].clear()
            else:
                lid = re.search(r'id=eq\.([^&]+)', url)
                if lid:
                    db['logs'][:] = [l for l in db['logs'] if l['id'] != lid.group(1)]
            return route.fulfill(status=204, body='')
        if path.endswith('/rest/v1/zones') and method == 'POST':
            body = json.loads(req.post_data or '{}')
            rows = body if isinstance(body, list) else [body]
            for row in rows:
                found = False
                for z in db['zones']:
                    if z['id'] == row.get('id'):
                        z.update(row)
                        found = True
                if not found:
                    db['zones'].append(row)
            return route.fulfill(status=201, content_type='application/json', body=json.dumps(rows))
        if path.endswith('/rest/v1/items') and method == 'POST':
            body = json.loads(req.post_data or '{}')
            db['nextid'] += 1
            row = dict(body)
            row['id'] = str(db['nextid'])
            db['items'].insert(0, row)
            return route.fulfill(status=201, content_type='application/json', body=json.dumps([row]))
        if '/rest/v1/items' in path and method == 'PATCH':
            iid = re.search(r'id=eq\.([^&]+)', url)
            body = json.loads(req.post_data or '{}')
            for it in db['items']:
                if iid and it['id'] == iid.group(1).replace('%22', ''):
                    it.update(body)
            return route.fulfill(status=204, body='')
        if '/rest/v1/items' in path and method == 'DELETE':
            iid = re.search(r'id=eq\.([^&]+)', url)
            if iid:
                db['items'][:] = [it for it in db['items'] if it['id'] != iid.group(1)]
            return route.fulfill(status=204, body='')
        return route.fulfill(status=200, content_type='application/json', body='[]')
    if path.endswith('/rest/v1/items'):
        db['gets']['items'] += 1
        return route.fulfill(status=200, content_type='application/json', body=json.dumps(db['items']))
    if path.endswith('/rest/v1/stock_logs'):
        db['gets']['logs'] += 1
        return route.fulfill(status=200, content_type='application/json', body=json.dumps(db['logs'][:50]))
    if path.endswith('/rest/v1/zones'):
        db['gets']['zones'] += 1
        return route.fulfill(status=200, content_type='application/json', body=json.dumps(db['zones']))
    return route.fulfill(status=200, content_type='application/json', body='[]')


def make_ws_handler(mode, store):
    """가짜 Supabase Realtime WebSocket.
       mode='ok': phx_join → ok 응답 (연결 유지, 테스트에서 postgres_changes 를 밀어 넣을 수 있다)
       mode='fail': 페이지 소켓을 바로 닫아 연결 실패를 흉내 낸다
       mode='publication_error': ok 응답 뒤 운영 DB처럼 'Publication 미설정' system error 를 보낸다
    """
    def handler(ws):
        store.append(ws)
        if mode == 'fail':
            try:
                ws.close()
            except Exception:
                pass
            return

        def on_message(msg):
            try:
                data = json.loads(msg)
            except Exception:
                return
            if data.get('event') != 'phx_join':
                return  # heartbeat 등은 무시
            topic = data.get('topic', '')
            table = str(topic).split(':')[-1]
            reply = {'ref': data.get('ref'), 'event': 'phx_reply', 'topic': topic,
                     'payload': {'status': 'ok', 'response': {'postgres_changes': [
                         {'id': 1, 'event': '*', 'schema': 'public', 'table': table}]}}}
            try:
                ws.send(json.dumps(reply))
                if mode == 'publication_error':
                    ws.send(json.dumps({
                        'ref': None, 'event': 'system', 'topic': topic,
                        'payload': {
                            'message': 'Unable to subscribe to changes with given parameters. '
                                       'Please check Realtime is enabled for the given connect parameters',
                            'status': 'error', 'extension': 'postgres_changes', 'channel': 'public:' + table}}))
            except Exception:
                pass

        try:
            ws.on_message(on_message)
        except Exception:
            pass

    return handler


class Check:
    def __init__(self):
        self.fails = []
        self.passes = 0

    def ok(self, cond, label, extra=''):
        if cond:
            self.passes += 1
            print(f'  PASS  {label}')
        else:
            self.fails.append(label)
            print(f'  FAIL  {label} {extra}')

    def eq(self, got, want, label):
        self.ok(got == want, label, f'(got={got!r} want={want!r})')


c = Check()


def wait_until(page, fn, timeout_ms=8000, step=80):
    t0 = time.time()
    while (time.time() - t0) * 1000 < timeout_ms:
        if fn():
            return True
        page.wait_for_timeout(step)
    return bool(fn())


def open_page(browser, port, width=1440, height=900, ws_mode='ok'):
    reset_db()
    ctx = browser.new_context(viewport={'width': width, 'height': height})
    ctx.grant_permissions(['clipboard-read', 'clipboard-write'])
    ctx.add_init_script("localStorage.setItem('wh_sb_url','http://localdb.test');"
                        "localStorage.setItem('wh_sb_key','test-key');")
    page = ctx.new_page()
    errs = []
    page.on('pageerror', lambda e: errs.append('pageerror:' + str(e)))
    page.on('console', lambda m: errs.append('console:' + m.text) if m.type == 'error' else None)
    ws_conns = []
    page.route('**/*', route_handler)
    page.route_web_socket(WS_RE, make_ws_handler(ws_mode, ws_conns))
    page.goto(f'http://127.0.0.1:{port}/index.html', wait_until='load')
    page.wait_for_function('dataReady === true')
    if width >= 1024:
        page.wait_for_function("document.querySelectorAll('#colAllBody .item-card').length === 30")
    else:
        page.wait_for_function("document.querySelectorAll('#appMain .floor-grid .blk').length >= 15")
    return ctx, page, errs, ws_conns


def instrument(page):
    page.evaluate("""() => {
      window.__renders = 0;
      window.__domMuts = 0;
      window.__origRender = window.render;
      window.render = function() { window.__renders++; return window.__origRender.apply(this, arguments); };
      ['colMapBody', 'colAllBody', 'colLogsBody'].forEach(id => {
        const el = document.getElementById(id);
        if (el) new MutationObserver(ms => { window.__domMuts += ms.length; }).observe(el, { childList: true, subtree: true });
      });
      const app = document.getElementById('appMain');
      new MutationObserver(ms => { window.__domMuts += ms.length; }).observe(app, { childList: true, subtree: true });
    }""")


def qty_of(page, iid):
    return page.evaluate(f"() => {{ const it = state.items.find(i => i.id === '{iid}'); return it ? it.quantity : null; }}")


def card_qty(page, name, root='#colAllBody'):
    return page.evaluate("""([root, name]) => {
      const card = [...document.querySelectorAll(root + ' .item-card')]
        .find(c => c.querySelector('.item-name') && c.querySelector('.item-name').textContent.trim() === name);
      return card ? card.querySelector('.qty-val').textContent.trim() : null;
    }""", [root, name])


def qr_status(page, root):
    """설정 화면의 공용 QR 상태 — 캔버스 개수·실제 픽셀·QR 모듈 일치·공용 주소·복사 버튼·구역별 목록 제거."""
    return page.evaluate("""(root) => {
      const el = document.querySelector(root);
      if (!el) return null;
      const canvases = el.querySelectorAll('canvas.qr-canvas');
      const res = {
        canvases: canvases.length,
        copyBtn: !!el.querySelector('.qr-copy-btn'),
        hasZoneList: el.innerText.includes('구역별'),
        hasZoneParam: el.innerText.includes('?zone='),
        urlEl: (el.querySelector('#publicQrUrl') || {}).textContent || ''
      };
      const cv = canvases[0];
      if (!cv) return res;
      const ctx = cv.getContext('2d');
      const img = ctx.getImageData(0, 0, cv.width, cv.height).data;
      let dark = 0;
      for (let i = 0; i < img.length; i += 4) if (img[i] < 128) dark++;
      const text = cv.getAttribute('data-qr') || '';
      let mismatches = -1;
      try {
        const m = QR.build(text);
        const quiet = 4;
        const scale = cv.width / (m.size + quiet * 2);
        mismatches = 0;
        for (let r = 0; r < m.size; r++) for (let c = 0; c < m.size; c++) {
          const x = Math.floor((c + quiet + 0.5) * scale);
          const y = Math.floor((r + quiet + 0.5) * scale);
          const isDark = img[(y * cv.width + x) * 4] < 128;
          if (isDark !== !!m.modules[r][c]) mismatches++;
        }
      } catch (e) { mismatches = -2; }
      Object.assign(res, { width: cv.width, height: cv.height, dark, total: cv.width * cv.height,
                           dataQr: text, mismatches });
      return res;
    }""", root)


def sync_now(page, reason='test'):
    return page.evaluate("(r) => backgroundSync(r)", reason)


def main():
    port = serve()
    with sync_playwright() as p:
        browser = p.chromium.launch(args=['--no-sandbox'])

        # =====================================================================
        # 1부: 데스크탑 1440px — 5초 폴링 · 포커스 트리거 · 보류/반영 · 상태 유지 · Realtime
        # =====================================================================
        ctx, page, errs, ws_conns = open_page(browser, port, 1440, 900, 'ok')
        instrument(page)
        page.wait_for_timeout(300)

        print('\n[R1] 5초 간격 백그라운드 자동 동기화 — 같은 데이터면 렌더하지 않는다')
        c.ok(page.evaluate('() => autoSyncTimer !== null && autoSyncTimer !== undefined'), 'setInterval 자동 동기화 타이머 등록됨')
        before = dict(db['gets'])
        reached = wait_until(page, lambda: db['gets']['items'] >= before['items'] + 1, 7500)
        page.wait_for_timeout(150)
        c.ok(reached, '약 5초 뒤 백그라운드 폴링이 자동으로 실행됨', f"(gets={db['gets']})")
        c.eq(db['gets']['items'] - before['items'], 1, '한 주기에 items 조회 1번 (logs·zones 도 함께 1번)')
        c.eq(db['gets']['logs'] - before['logs'], 1, '같은 주기에 stock_logs 조회 1번')
        c.eq(db['gets']['zones'] - before['zones'], 1, '같은 주기에 zones 조회 1번')
        c.eq(page.evaluate('() => window.__renders'), 0, '데이터가 그대로면 render 호출 0회 (무렌더)')
        c.eq(page.evaluate('() => window.__domMuts'), 0, '데이터가 그대로면 DOM 변경 0회 (깜빡임 없음)')
        c.eq(await_text(page, '#modeBadge'), '실시간 DB 연결됨', '자동 동기화 중에도 연결 배지 그대로')
        c.ok(page.evaluate("() => !document.body.innerText.includes('불러오는 중')"), '자동 동기화 중 로딩 안내(스피너) 없음')
        c.eq(page.evaluate("() => document.getElementById('toast') ? document.getElementById('toast').classList.contains('show') : false"),
             False, '자동 동기화는 토스트도 띄우지 않음')

        print('\n[R2] 서버 데이터가 바뀌면 다음 5초 폴링에서 조용히 반영')
        r0 = page.evaluate('() => window.__renders')
        item(1)['quantity'] = 12
        item(1)['updated_at'] = NEW_ITEM_AT
        db['logs'].insert(0, {'id': '9001', 'item_id': '1', 'zone_id': 'A', 'item_name': '시험 자재 1',
                              'delta': 7, 'after_qty': 12, 'created_at': NEW_ITEM_AT})
        reached = wait_until(page, lambda: card_qty(page, '시험 자재 1') == '12', 7500)
        page.wait_for_timeout(150)
        c.ok(reached, '5초 폴링으로 바뀐 수량(12)이 화면에 반영됨')
        c.eq(page.evaluate('() => window.__renders') - r0, 1, '바뀐 데이터 1번만 다시 그림 (렌더 1회)')
        c.eq(page.evaluate("() => document.querySelectorAll('#colLogsBody .log-row').length"), 13, '새 입출고 기록이 3칼럼에 추가됨')
        c.ok(page.evaluate("() => document.querySelector('#colLogsBody .log-row').innerText.includes('시험 자재 1')"), '3칼럼 맨 위에 새 기록 표시')
        c.eq(await_text(page, '#modeBadge'), '실시간 DB 연결됨', '반영 중 연결 배지 유지')
        c.ok(page.evaluate("() => !document.body.innerText.includes('불러오는 중')"), '반영 중 로딩 안내 없음')
        page.screenshot(path=f'{OUT}/01-desktop-after-poll-update.png')

        print('\n[R3] 창 포커스 / 탭 복귀(visibilitychange) 시 즉시 동기화')
        item(2)['quantity'] = 77
        t0 = time.time()
        page.evaluate("() => window.dispatchEvent(new Event('focus'))")
        okf = wait_until(page, lambda: qty_of(page, '2') == 77 and card_qty(page, '시험 자재 2') == '77', 2000)
        el = (time.time() - t0) * 1000
        c.ok(okf and el < 2500, f'window focus 이벤트로 5초를 기다리지 않고 즉시 반영 ({el:.0f}ms)', f'(el={el:.0f})')
        c.eq(page.evaluate('() => lastSyncReason'), 'focus', '동기화 사유가 focus 로 기록')
        item(3)['quantity'] = 88
        t0 = time.time()
        page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
        okv = wait_until(page, lambda: qty_of(page, '3') == 88 and card_qty(page, '시험 자재 3') == '88', 2000)
        el = (time.time() - t0) * 1000
        c.ok(okv and el < 2500, f'visibilitychange(탭 복귀)로 즉시 반영 ({el:.0f}ms)', f'(el={el:.0f})')
        c.eq(page.evaluate('() => lastSyncReason'), 'visibility', '동기화 사유가 visibility 로 기록')

        print('\n[R4] 중복 동시 요청 방지 가드')
        before = dict(db['gets'])
        res = page.evaluate("() => Promise.all([backgroundSync('dup1'), backgroundSync('dup2'), backgroundSync('focus'), backgroundSync('visibility')])")
        page.wait_for_timeout(150)
        c.ok(sum(1 for x in res if x) <= 1, '겹쳐 호출한 동기화 중 실제로 처리된 것은 최대 1개', str(res))
        c.eq(db['gets']['items'] - before['items'], 1, '겹쳐 호출해도 네트워크 조회는 한 번만 나감 (중복 요청 차단)')
        c.eq(db['gets']['zones'] - before['zones'], 1, 'zones 조회도 한 번만')
        c.eq(page.evaluate('() => autoSyncInFlight'), False, '요청이 끝나면 진행중 플래그가 해제됨')

        print('\n[R5] 품목 등록 모달이 열려 있으면 보류 → 닫으면 즉시 반영 (실제 5초 타이머로 확인)')
        page.click('#colAllBody .add-btn')
        page.wait_for_timeout(200)
        page.fill('#editName', '작성 중인 품명')
        page.fill('#editSpec', '입력 중인 규격')
        c.eq(page.evaluate("() => document.getElementById('itemModal').classList.contains('open')"), True, '품목 모달 열림')
        old4 = item(4)['quantity']
        item(4)['quantity'] = 33
        before = db['gets']['items']
        reached = wait_until(page, lambda: db['gets']['items'] >= before + 1, 7500)
        page.wait_for_timeout(200)
        c.ok(reached, '모달이 열린 동안에도 5초 백그라운드 조회는 계속 됨')
        c.eq(qty_of(page, '4'), old4, '모달이 열려 있는 동안에는 화면(state)을 덮어쓰지 않음')
        c.ok(page.evaluate("() => pendingSyncSnapshot !== null"), '최신 데이터를 보류(pendingSyncSnapshot)해 둠')
        c.eq(page.input_value('#editName'), '작성 중인 품명', '입력 중인 품명이 날아가지 않음')
        c.eq(page.input_value('#editSpec'), '입력 중인 규격', '입력 중인 규격이 날아가지 않음')
        r0 = page.evaluate('() => window.__renders')
        page.click('#itemModal .modal-title .search-clear')  # 닫기(closeModal)
        page.wait_for_timeout(250)
        c.eq(page.evaluate("() => document.getElementById('itemModal').classList.contains('open')"), False, '모달 닫힘')
        c.eq(qty_of(page, '4'), 33, '모달을 닫자마자 보류해 둔 최신 수량(33)이 반영됨')
        c.eq(card_qty(page, '시험 자재 4'), '33', '2칼럼 카드에도 33 표시')
        c.ok(page.evaluate('() => window.__renders') > r0, '닫은 직후 화면 갱신됨')
        c.eq(page.evaluate("() => pendingSyncSnapshot === null"), True, '보류 데이터가 비워짐')

        print('\n[R6] 수량 입출고 모달이 열려 있으면 보류 → 닫으면 반영')
        page.evaluate("""() => {
          const card = [...document.querySelectorAll('#colAllBody .item-card')]
            .find(c => c.querySelector('.item-name').textContent.trim() === '시험 자재 5');
          card.querySelector('.qty-btn').click();
        }""")
        page.wait_for_timeout(250)
        c.eq(page.evaluate("() => document.getElementById('qtyModal').classList.contains('open')"), True, '수량 모달 열림')
        old5 = item(5)['quantity']
        c.eq(old5, qty_of(page, '5'), '모달 연 직후 수량 일치')
        item(5)['quantity'] = 44
        sync_now(page)
        page.wait_for_timeout(250)
        c.eq(qty_of(page, '5'), old5, '수량 모달이 열려 있는 동안에는 보류')
        c.ok(page.evaluate("() => pendingSyncSnapshot !== null"), '보류 데이터 유지')
        page.click('#qtyCancel')
        page.wait_for_timeout(250)
        c.eq(qty_of(page, '5'), 44, '수량 모달을 닫자마자 보류 데이터 반영')
        c.eq(card_qty(page, '시험 자재 5'), '44', '카드에도 44 표시')

        print('\n[R7] 도면 편집 모드(state.editMode) 중에는 보류 → 편집 종료 직후 반영')
        page.click('#colMapBody .edit-btn')
        page.wait_for_timeout(250)
        c.eq(page.evaluate('() => state.editMode'), True, '도면 편집 모드 진입')
        db['items'].insert(0, {'id': '5001', 'zone_id': 'A', 'name': '편집중 추가된 자재', 'spec': '',
                               'quantity': 3, 'unit': '개', 'photo_url': '', 'updated_at': NEW_ITEM_AT})
        sync_now(page)
        page.wait_for_timeout(250)
        c.eq(page.evaluate('() => state.items.length'), 30, '편집 중에는 새 품목 데이터를 화면에 덮어쓰지 않음')
        c.eq(page.evaluate("() => document.querySelectorAll('#colMapBody .edit-dock').length"), 1, '편집 도크 그대로 유지')
        c.eq(page.evaluate("() => !!document.querySelector('#colMapBody .blk.sel, #colMapBody .edit-dock')"), True, '편집 화면 유지')
        c.ok(page.evaluate("() => pendingSyncSnapshot !== null"), '편집 중 최신 데이터 보류')
        page.click('#colMapBody .dock-actions .dk:nth-child(2)')  # 취소 → exitEdit
        page.wait_for_timeout(300)
        c.eq(page.evaluate('() => state.editMode'), False, '편집 종료')
        c.eq(page.evaluate("() => document.querySelectorAll('#colMapBody .edit-dock').length"), 0, '편집 도크 사라짐')
        c.eq(page.evaluate('() => state.items.length'), 31, '편집을 끝내자마자 보류 데이터(새 품목) 반영')
        c.ok(page.evaluate("() => document.getElementById('colAllBody').innerText.includes('편집중 추가된 자재')"), '2칼럼에 새 품목 표시')

        print('\n[R8] 🛒 구매 드로어가 열려 있으면 보류 → 닫으면 반영')
        page.click('.col-all .desk-btn')
        page.wait_for_timeout(350)
        c.eq(page.evaluate("() => getComputedStyle(document.getElementById('purchaseDrawer')).display"), 'flex', '구매 드로어 열림')
        old6 = item(6)['quantity']
        item(6)['quantity'] = 55
        sync_now(page)
        page.wait_for_timeout(250)
        c.eq(qty_of(page, '6'), old6, '구매 드로어가 열려 있는 동안에는 보류')
        c.ok(page.evaluate("() => pendingSyncSnapshot !== null"), '보류 데이터 유지')
        page.click('#purchaseDrawer .drawer-close')
        page.wait_for_timeout(300)
        c.eq(qty_of(page, '6'), 55, '구매 드로어를 닫자마자 반영')
        c.eq(card_qty(page, '시험 자재 6'), '55', '카드에도 55 표시')

        print('\n[R9] ⚙️ 설정 드로어가 열려 있으면 보류 → ESC로 닫으면 반영 (새 공용 QR 1개 화면 확인)')
        page.click('.col-map .desk-btn')
        page.wait_for_timeout(300)
        c.eq(page.evaluate("() => document.getElementById('settingsDrawer').classList.contains('open')"), True, '설정 드로어 열림')
        base_url = f'http://127.0.0.1:{port}/index.html'
        qd = qr_status(page, '#settingsDrawerBody')
        c.eq(qd['canvases'], 1, '설정 드로어: 공용 QR 캔버스 1개만 표시')
        c.ok(not qd['hasZoneList'] and not qd['hasZoneParam'], '설정 드로어: 구역별 QR(?zone=) 목록 제거됨')
        c.eq(qd['dataQr'], base_url, '설정 드로어: QR 주소는 자재창고 메인 페이지 공용 주소')
        c.eq(qd['urlEl'], base_url, '설정 드로어: 표시된 공용 주소')
        c.ok(qd['width'] >= 200 and qd['dark'] > qd['total'] * 0.1, '설정 드로어: QR 이미지 픽셀 실제 렌더', f"(w={qd['width']}, dark={qd['dark']}/{qd['total']})")
        c.eq(qd['mismatches'], 0, '설정 드로어: 캔버스 픽셀이 공용 주소 QR 모듈과 일치')
        c.ok(qd['copyBtn'], '설정 드로어: 공용 주소 복사 버튼 표시')
        page.click('#settingsDrawerBody .qr-copy-btn')
        page.wait_for_timeout(200)
        tn = page.evaluate("() => { const t = document.getElementById('toast'); return t ? [t.textContent, t.classList.contains('show')] : null; }")
        c.ok(tn and tn[1] and '복사' in tn[0], '설정 드로어: 복사 시 토스트 피드백', str(tn))
        clip = page.evaluate("async () => { try { return await navigator.clipboard.readText(); } catch (e) { return 'ERR:' + e.message; } }")
        c.eq(clip, base_url, '설정 드로어: 클립보드에 공용 주소 복사됨')
        old7 = item(7)['quantity']
        item(7)['quantity'] = 66
        sync_now(page)
        page.wait_for_timeout(250)
        c.eq(qty_of(page, '7'), old7, '설정 드로어가 열려 있는 동안에는 보류')
        c.eq(qr_status(page, '#settingsDrawerBody')['mismatches'], 0, '보류 중에도 설정 드로어의 공용 QR 그대로 유지')
        page.keyboard.press('Escape')
        page.wait_for_timeout(300)
        c.eq(page.evaluate("() => document.getElementById('settingsDrawer').classList.contains('open')"), False, 'ESC로 설정 드로어 닫힘')
        c.eq(qty_of(page, '7'), 66, '설정 드로어를 닫자마자 반영')
        c.eq(card_qty(page, '시험 자재 7'), '66', '카드에도 66 표시')

        print('\n[R10] input 포커스 중 보류 → 포커스 해제(blur) 후 반영 + 검색어 유지')
        page.focus('#searchInput')
        page.type('#searchInput', '시험')
        page.wait_for_timeout(200)
        c.eq(page.evaluate('() => state.search'), '시험', '검색어 입력됨(검색 결과 표시)')
        c.ok(page.evaluate("() => document.activeElement && document.activeElement.id === 'searchInput'"), '검색창에 포커스')
        old8 = item(8)['quantity']
        item(8)['quantity'] = 77
        sync_now(page)
        page.wait_for_timeout(250)
        c.eq(qty_of(page, '8'), old8, 'input 포커스 중에는 보류')
        c.eq(page.input_value('#searchInput'), '시험', '입력 중인 검색어 유지')
        c.ok(page.evaluate("() => pendingSyncSnapshot !== null"), '보류 데이터 유지')
        page.evaluate("() => document.activeElement.blur()")
        page.wait_for_timeout(450)
        c.eq(qty_of(page, '8'), 77, '포커스가 풀리자 보류 데이터 반영')
        c.eq(page.input_value('#searchInput'), '시험', '반영 후에도 검색어 그대로')
        c.eq(card_qty(page, '시험 자재 8'), '77', '검색 결과 카드에도 77 표시')
        c.eq(page.evaluate("() => getComputedStyle(document.getElementById('searchClear')).display"), 'block', '검색 지우기 버튼 표시 유지')
        page.click('#searchClear')
        page.wait_for_timeout(250)
        c.eq(page.evaluate('() => state.search'), '', '검색어 지움')

        print('\n[R11] 선택 구역 필터 · 검색어 · 탭 · 스크롤 유지')
        page.click('#colMapBody .blk[data-id="zone_A"]')
        page.wait_for_timeout(250)
        c.eq(page.evaluate('() => state.selectedZone'), 'A', '도면에서 A구역 선택')
        cnt_before = page.evaluate("() => state.items.filter(i => i.zone_id === 'A').length")
        c.ok(f'A구역 ({cnt_before})' in page.eval_on_selector('#colAllBody .section-head', 'el => el.innerText'), '2칼럼이 A구역 필터 표시')
        db['items'].insert(0, {'id': '5002', 'zone_id': 'A', 'name': 'A구역 신규 자재', 'spec': '',
                               'quantity': 1, 'unit': '개', 'photo_url': '', 'updated_at': NEW_ITEM_AT})
        sync_now(page)
        page.wait_for_timeout(250)
        c.eq(page.evaluate('() => state.selectedZone'), 'A', '자동 반영 후에도 선택 구역(A) 유지')
        c.eq(page.evaluate("() => [...document.querySelectorAll('#colMapBody .blk.picked')].map(e => e.dataset.id)"), ['zone_A'], '도면 선택 하이라이트 유지')
        cnt_after = page.evaluate("() => state.items.filter(i => i.zone_id === 'A').length")
        c.eq(cnt_after, cnt_before + 1, 'A구역 품목 수 +1 반영')
        c.ok(f'A구역 ({cnt_after})' in page.eval_on_selector('#colAllBody .section-head', 'el => el.innerText'), '2칼럼 헤더 건수 갱신')
        c.ok(page.eval_on_selector('#colAllBody', 'el => el.innerText.includes("A구역 신규 자재")'), 'A구역 필터 목록에 신규 품목 표시')
        c.eq(page.evaluate('() => state.tab'), 'map', '현재 탭 상태 유지(map)')

        page.click('#colMapBody .blk[data-id="zone_A"]')  # 재클릭 → 전체 재고
        page.wait_for_timeout(250)
        c.eq(page.evaluate('() => state.selectedZone'), None, '구역 선택 해제')

        page.fill('#searchInput', '시험')
        page.evaluate("() => document.getElementById('searchInput').blur()")
        page.wait_for_timeout(400)
        page.eval_on_selector('#colAllBody', 'el => el.scrollTop = 260')
        page.eval_on_selector('#colLogsBody', 'el => el.scrollTop = 60')
        page.wait_for_timeout(80)
        s0 = page.evaluate("""() => ({ all: document.getElementById('colAllBody').scrollTop,
                                       logs: document.getElementById('colLogsBody').scrollTop,
                                       map: document.getElementById('colMapBody').scrollTop })""")
        c.eq(s0['all'], 260, '2칼럼 스크롤 260 위치')
        c.eq(s0['logs'], 60, '3칼럼 스크롤 60 위치')
        item(1)['quantity'] = 99
        db['logs'].insert(0, {'id': '9002', 'item_id': '1', 'zone_id': 'A', 'item_name': '시험 자재 1',
                              'delta': 87, 'after_qty': 99, 'created_at': NEW_ITEM_AT})
        r0 = page.evaluate('() => window.__renders')
        sync_now(page)
        page.wait_for_timeout(300)
        s1 = page.evaluate("""() => ({ all: document.getElementById('colAllBody').scrollTop,
                                       logs: document.getElementById('colLogsBody').scrollTop,
                                       map: document.getElementById('colMapBody').scrollTop })""")
        c.eq(page.evaluate('() => state.search'), '시험', '자동 반영 후에도 검색어 유지')
        c.eq(page.input_value('#searchInput'), '시험', '검색창 입력값 유지')
        c.eq(page.evaluate('() => state.tab'), 'map', '탭 유지')
        c.eq(page.evaluate('() => window.__renders') - r0, 1, '바뀐 데이터를 반영하며 1회 갱신')
        c.eq(s1['all'], 260, '자동 갱신 후 2칼럼 스크롤 위치 그대로(260)')
        c.eq(s1['logs'], 60, '자동 갱신 후 3칼럼 스크롤 위치 그대로(60)')
        c.eq(s1['map'], 0, '1칼럼 스크롤 위치 그대로(0)')
        c.eq(card_qty(page, '시험 자재 1'), '99', '검색 결과에 바뀐 수량(99) 반영')
        c.eq(page.evaluate("() => document.querySelectorAll('#colLogsBody .log-row').length"), 14, '3칼럼 기록 14건으로 갱신')
        page.click('#searchClear')
        page.wait_for_timeout(250)

        print('\n[R12] Realtime(WebSocket) 변경 이벤트 → 즉시 동기화 (폴링과 별개로 바로 반영)')
        c.eq(page.evaluate('() => rtStatus'), 'joined', '가짜 Realtime WebSocket 구독 연결됨')
        c.ok(page.evaluate('() => REALTIME_TABLES.every(t => !rtDisabledTables[t])'), 'items·zones·stock_logs 세 테이블 구독 시도')
        c.ok(len(ws_conns) >= 1, 'Realtime WebSocket 연결이 만들어짐')
        item(9)['quantity'] = 123
        before = db['gets']['items']
        t0 = time.time()
        ws_conns[-1].send(json.dumps({
            'topic': 'realtime:public:items', 'event': 'postgres_changes', 'ref': None,
            'payload': {'ids': [1], 'data': {'schema': 'public', 'table': 'items', 'type': 'UPDATE',
                                             'commit_timestamp': NEW_ITEM_AT, 'errors': None,
                                             'record': item(9), 'old_record': {}}}}))
        okr = wait_until(page, lambda: qty_of(page, '9') == 123 and card_qty(page, '시험 자재 9') == '123', 2000)
        el = (time.time() - t0) * 1000
        c.ok(okr and el < 2500, f'Realtime 이벤트를 받으면 5초를 기다리지 않고 반영 ({el:.0f}ms)', f'(el={el:.0f})')
        c.eq(page.evaluate('() => lastSyncReason'), 'realtime', '동기화 사유가 realtime 으로 기록')
        c.eq(db['gets']['items'] - before, 1, 'Realtime 이벤트 1건에 조회 1회만 수행')
        page.screenshot(path=f'{OUT}/02-desktop-realtime-applied.png')

        print('\n[R13] 1부 오류 점검')
        c.eq(errs, [], 'JS/콘솔 오류 없음 (데스크탑)')
        c.ok(all('localdb.test' == h for h in db['hosts']), '바깥 요청은 모두 차단(가짜 DB만 사용)', str(db['hosts']))
        ctx.close()

        # =====================================================================
        # 2부: 모바일 390px — 탭·스크롤 유지, 설정 탭/구매 입력 보류
        # =====================================================================
        ctx, page, errs, ws_conns = open_page(browser, port, 390, 844, 'ok')
        instrument(page)
        print('\n[R14] 모바일 390px — 전체 탭 스크롤 위치 유지 + 자동 반영')
        page.click('nav.bottom-nav .nav-btn[data-tab="all"]')
        page.wait_for_timeout(250)
        c.eq(page.evaluate('() => state.tab'), 'all', '모바일: 전체 재고 탭')
        page.evaluate('() => window.scrollTo(0, 400)')
        page.wait_for_timeout(120)
        y0 = page.evaluate('() => window.scrollY')
        c.ok(y0 > 200, f'모바일 창 스크롤 위치 확보 (scrollY={y0})', f'(y0={y0})')
        item(1)['quantity'] = 222
        db['logs'].insert(0, {'id': '9101', 'item_id': '1', 'zone_id': 'A', 'item_name': '시험 자재 1',
                              'delta': 1, 'after_qty': 222, 'created_at': NEW_ITEM_AT})
        r0 = page.evaluate('() => window.__renders')
        sync_now(page)
        page.wait_for_timeout(300)
        c.eq(page.evaluate('() => window.__renders') - r0, 1, '모바일: 자동 반영 1회')
        c.eq(page.evaluate('() => state.tab'), 'all', '모바일: 현재 탭(all) 유지')
        y1 = page.evaluate('() => window.scrollY')
        c.ok(abs(y1 - y0) <= 1, f'모바일: 자동 갱신 후 스크롤 위치 그대로 ({y0}→{y1})', f'({y0}→{y1})')
        c.eq(card_qty(page, '시험 자재 1', '#appMain'), '222', '모바일: 바뀐 수량 반영')

        print('\n[R15] 모바일 ⚙️ 설정 탭은 입력 보호를 위해 보류 → 탭 이동 시 반영 (새 공용 QR 1개 화면 확인)')
        page.click('nav.bottom-nav .nav-btn[data-tab="settings"]')
        page.wait_for_timeout(250)
        c.eq(page.evaluate('() => state.tab'), 'settings', '모바일: 설정 탭')
        base_url = f'http://127.0.0.1:{port}/index.html'
        qm = qr_status(page, '#appMain')
        c.eq(qm['canvases'], 1, '모바일 설정 탭: 공용 QR 캔버스 1개만 표시')
        c.ok(not qm['hasZoneList'] and not qm['hasZoneParam'], '모바일 설정 탭: 구역별 QR(?zone=) 목록 제거됨')
        c.eq(qm['dataQr'], base_url, '모바일 설정 탭: QR 주소는 자재창고 메인 페이지 공용 주소')
        c.eq(qm['urlEl'], base_url, '모바일 설정 탭: 표시된 공용 주소')
        c.ok(qm['width'] >= 200 and qm['dark'] > qm['total'] * 0.1, '모바일 설정 탭: QR 이미지 픽셀 실제 렌더', f"(w={qm['width']}, dark={qm['dark']}/{qm['total']})")
        c.eq(qm['mismatches'], 0, '모바일 설정 탭: 캔버스 픽셀이 공용 주소 QR 모듈과 일치')
        c.ok(qm['copyBtn'], '모바일 설정 탭: 공용 주소 복사 버튼 표시')
        page.click('#appMain .qr-copy-btn')
        page.wait_for_timeout(200)
        tm = page.evaluate("() => { const t = document.getElementById('toast'); return t ? [t.textContent, t.classList.contains('show')] : null; }")
        c.ok(tm and tm[1] and '복사' in tm[0], '모바일 설정 탭: 복사 시 토스트 피드백', str(tm))
        clip = page.evaluate("async () => { try { return await navigator.clipboard.readText(); } catch (e) { return 'ERR:' + e.message; } }")
        c.eq(clip, base_url, '모바일 설정 탭: 클립보드에 공용 주소 복사됨')
        old2 = item(2)['quantity']
        item(2)['quantity'] = 333
        sync_now(page)
        page.wait_for_timeout(250)
        c.eq(qty_of(page, '2'), old2, '설정 탭이 열려 있는 동안에는 보류')
        c.ok(page.evaluate("() => pendingSyncSnapshot !== null"), '보류 데이터 유지')
        c.eq(qr_status(page, '#appMain')['mismatches'], 0, '보류 중에도 모바일 설정 탭의 공용 QR 그대로 유지')
        page.click('nav.bottom-nav .nav-btn[data-tab="all"]')
        page.wait_for_timeout(300)
        c.eq(page.evaluate('() => state.tab'), 'all', '전체 탭으로 이동')
        c.eq(qty_of(page, '2'), 333, '설정 탭을 벗어나자 보류 데이터 반영(333)')
        c.eq(card_qty(page, '시험 자재 2', '#appMain'), '333', '모바일 카드에도 333 표시')

        print('\n[R16] 모바일 🛒 구매 탭 입력 중 보류 → 입력칸 blur 후 반영(입력값 유지)')
        page.click('nav.bottom-nav .nav-btn[data-tab="purchase"]')
        page.wait_for_timeout(300)
        page.fill('#appMain .bi-name', '모바일 입력')
        page.wait_for_timeout(150)
        c.ok(page.evaluate("() => document.activeElement && document.activeElement.classList.contains('bi-name')"), '구매 품명 입력칸에 포커스')
        old3 = item(3)['quantity']
        item(3)['quantity'] = 444
        sync_now(page)
        page.wait_for_timeout(250)
        c.eq(qty_of(page, '3'), old3, '입력칸 포커스 중에는 보류')
        c.eq(page.input_value('#appMain .bi-name'), '모바일 입력', '입력 중인 품명 유지')
        page.evaluate("() => document.activeElement.blur()")
        page.wait_for_timeout(450)
        c.eq(qty_of(page, '3'), 444, '포커스가 풀리자 보류 데이터 반영(444)')
        c.eq(page.input_value('#appMain .bi-name'), '모바일 입력', '반영 후에도 입력해 둔 품명 유지')
        c.eq(page.evaluate('() => state.buyDraft.name'), '모바일 입력', '구매 입력 초안 유지')

        print('\n[R17] 모바일 오류 점검')
        c.eq(errs, [], 'JS/콘솔 오류 없음 (모바일)')
        c.ok(all('localdb.test' == h for h in db['hosts']), '바깥 요청은 모두 차단(모바일)')
        ctx.close()

        # =====================================================================
        # 3부: WebSocket 연결 실패 시에도 5초 폴링이 항상 백업
        # =====================================================================
        ctx, page, errs, ws_conns = open_page(browser, port, 1280, 820, 'fail')
        instrument(page)
        print('\n[R18] WebSocket 연결 실패 → 폴링·포커스 동기화는 계속 동작')
        page.wait_for_timeout(400)
        c.ok(page.evaluate("() => rtStatus !== 'joined'"), f"WebSocket 연결 실패는 상태로만 남음(rtStatus={page.evaluate('() => rtStatus')})")
        c.ok(page.evaluate('() => autoSyncTimer !== null && autoSyncTimer !== undefined'), 'WebSocket 실패와 무관하게 5초 폴링 타이머 유지')
        item(1)['quantity'] = 321
        t0 = time.time()
        reached = wait_until(page, lambda: qty_of(page, '1') == 321 and card_qty(page, '시험 자재 1') == '321', 7500)
        el = (time.time() - t0) * 1000
        c.ok(reached, f'WebSocket 실패 중에도 5초 폴링으로 변경 반영 ({el:.0f}ms)', f'(el={el:.0f})')
        item(2)['quantity'] = 432
        page.evaluate("() => window.dispatchEvent(new Event('focus'))")
        okf = wait_until(page, lambda: qty_of(page, '2') == 432, 2000)
        c.ok(okf, 'WebSocket 실패 중에도 focus 즉시 동기화 동작')
        c.ok(page.evaluate('() => lastSyncError === ""'), '성공한 폴링은 오류 상태를 남기지 않음')
        page.screenshot(path=f'{OUT}/03-desktop-ws-failed-poll-backup.png')
        ws_only = [e for e in errs if 'WebSocket' in e]
        other = [e for e in errs if 'WebSocket' not in e]
        c.ok(all(e.startswith('console:') for e in ws_only), 'JS 예외(pageerror) 없음 — 브라우저의 WebSocket 연결 실패 네트워크 로그만 있음', str(errs[:3]))
        c.eq(other, [], 'WebSocket 연결 실패 외 다른 콘솔 오류 없음')
        ctx.close()

        # =====================================================================
        # 4부: Publication 미설정(운영 DB와 동일) → Realtime 구독 조용히 포기 + 폴링 계속
        # =====================================================================
        ctx, page, errs, ws_conns = open_page(browser, port, 1280, 820, 'publication_error')
        instrument(page)
        print('\n[R19] Publication 미설정(운영 DB 상태) — 구독 거부되면 조용히 닫고 5초 폴링만 계속')
        wait_until(page, lambda: page.evaluate('() => rtStatus') == 'unavailable', 3000)
        page.wait_for_timeout(300)
        c.eq(page.evaluate('() => rtStatus'), 'unavailable', '세 테이블 구독이 모두 거부되면 rtStatus=unavailable 로 정리')
        c.eq(page.evaluate('() => REALTIME_TABLES.every(t => rtDisabledTables[t])'), True, '거부된 테이블(items·zones·stock_logs) 기록')
        c.eq(page.evaluate('() => rtSocket === null'), True, '쓸모없는 WebSocket 연결은 닫음')
        c.eq(errs, [], '구독 거부 system 메시지는 조용히 처리 (콘솔 오류 없음)')
        item(1)['quantity'] = 199
        page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
        okv = wait_until(page, lambda: qty_of(page, '1') == 199 and card_qty(page, '시험 자재 1') == '199', 2000)
        c.ok(okv, 'Publication 미설정이어도 탭 복귀 즉시 동기화 동작')
        item(2)['quantity'] = 298
        before = db['gets']['items']
        reached = wait_until(page, lambda: db['gets']['items'] >= before + 1, 7000)
        page.wait_for_timeout(250)
        c.ok(reached, 'Publication 미설정이어도 5초 폴링이 계속 실행됨')
        c.eq(qty_of(page, '2'), 298, '5초 폴링으로 변경 반영')
        c.eq(errs, [], '4부 동안 콘솔/JS 오류 0건')
        ctx.close()

        browser.close()

    print(f'\n결과: 통과 {c.passes} / 실패 {len(c.fails)}')
    if c.fails:
        print('실패 항목:')
        for f in c.fails:
            print(' -', f)
        sys.exit(1)


def await_text(page, sel):
    return page.eval_on_selector(sel, 'el => el.textContent.trim()')


if __name__ == '__main__':
    main()
