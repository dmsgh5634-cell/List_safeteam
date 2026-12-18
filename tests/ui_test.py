"""
List_safeteam 로컬 검증 스크립트
- 저장소의 index.html 을 로컬 HTTP 로 띄우고, Supabase 요청은 모두 가짜 DB(픽스처)로 가로챈다.
  (실제 운영 DB에는 어떤 요청도 나가지 않는다 — 테스트가 스스로 검증한다)
- 모바일(390/1023) 5탭 유지, 데스크탑(1024/1280/1440) 3분할, 구매·설정 드로어, 동기화, 스크롤 보존을 확인한다.
사용: PLAYWRIGHT_BROWSERS_PATH=... LD_LIBRARY_PATH=... python3 tests/ui_test.py
"""
import json, threading, functools, http.server, socketserver, sys, os, re, tempfile

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8770
OUT = os.environ.get('SHOTS_DIR', os.path.join(tempfile.gettempdir(), 'list_safeteam_shots'))
os.makedirs(OUT, exist_ok=True)

ZONES = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'HOSE', 'EQUIP', 'EXT']
ITEMS = []
for i in range(30):
    ITEMS.append({
        'id': str(i + 1),
        'zone_id': ZONES[i % len(ZONES)],
        'name': f'시험 자재 {i + 1}',
        'spec': f'{i + 1}호 규격',
        'quantity': 5 + i,
        'unit': '개',
        'photo_url': '',
        'updated_at': '2026-12-17T09:00:00+09:00',
    })
LOGS = []
for i in range(12):
    LOGS.append({
        'id': str(100 + i),
        'item_id': str((i % 30) + 1),
        'zone_id': ZONES[i % len(ZONES)],
        'item_name': f'시험 자재 {(i % 30) + 1}',
        'delta': -1 if i % 2 else 2,
        'after_qty': 20 - i,
        'created_at': f'2026-12-17T{8 + (i % 10):02d}:15:00+09:00',
    })

state = {'items': ITEMS, 'logs': LOGS, 'zones': [{'id': z, 'name': z, 'sort_order': i} for i, z in enumerate(ZONES)],
         'writes': [], 'hosts': set(), 'nextid': 1000}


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
    state['hosts'].add(host)
    if 'localdb.test' not in url:
        # 운영 Supabase 등 바깥으로는 절대 나가지 않게 막는다
        return route.abort()
    method = req.method
    if method in ('POST', 'PATCH', 'DELETE', 'PUT'):
        state['writes'].append((method, path))
        if path.endswith('/rest/v1/stock_logs') and method == 'POST':
            body = json.loads(req.post_data or '{}')
            state['nextid'] += 1
            row = dict(body)
            row['id'] = str(state['nextid'])
            row['created_at'] = '2026-12-18T08:20:00+09:00'
            state['logs'].insert(0, row)
            return route.fulfill(status=201, content_type='application/json', body=json.dumps([row]))
        if path.endswith('/rest/v1/stock_logs') and method == 'DELETE':
            if 'id=not.is.null' in url:
                state['logs'].clear()
            else:
                lid = re.search(r'id=eq\.([^&]+)', url)
                if lid:
                    state['logs'][:] = [l for l in state['logs'] if l['id'] != lid.group(1)]
            return route.fulfill(status=204, body='')
        if path.endswith('/rest/v1/zones') and method == 'POST':
            # Supabase upsert(on_conflict=id)처럼 동작하도록 예약 행(도면·구매목록)을 저장한다
            body = json.loads(req.post_data or '{}')
            rows = body if isinstance(body, list) else [body]
            for row in rows:
                found = False
                for z in state['zones']:
                    if z['id'] == row.get('id'):
                        z.update(row)
                        found = True
                if not found:
                    state['zones'].append(row)
            return route.fulfill(status=201, content_type='application/json', body=json.dumps(rows))
        if path.endswith('/rest/v1/items') and method == 'POST':
            body = json.loads(req.post_data or '{}')
            state['nextid'] += 1
            row = dict(body)
            row['id'] = str(state['nextid'])
            state['items'].insert(0, row)
            return route.fulfill(status=201, content_type='application/json', body=json.dumps([row]))
        if '/rest/v1/items' in path and method == 'PATCH':
            iid = re.search(r'id=eq\.([^&]+)', url)
            body = json.loads(req.post_data or '{}')
            for it in state['items']:
                if iid and it['id'] == iid.group(1).replace('%22', ''):
                    it.update(body)
            return route.fulfill(status=204, body='')
        if '/rest/v1/items' in path and method == 'DELETE':
            iid = re.search(r'id=eq\.([^&]+)', url)
            if iid:
                state['items'][:] = [it for it in state['items'] if it['id'] != iid.group(1)]
            return route.fulfill(status=204, body='')
        return route.fulfill(status=200, content_type='application/json', body='[]')
    if path.endswith('/rest/v1/items'):
        return route.fulfill(status=200, content_type='application/json', body=json.dumps(state['items']))
    if path.endswith('/rest/v1/stock_logs'):
        return route.fulfill(status=200, content_type='application/json', body=json.dumps(state['logs'][:50]))
    if path.endswith('/rest/v1/zones'):
        return route.fulfill(status=200, content_type='application/json', body=json.dumps(state['zones']))
    return route.fulfill(status=200, content_type='application/json', body='[]')


realtime_ws = []


def ws_handler(ws):
    """가짜 Supabase Realtime WebSocket: phx_join 에 ok 응답을 돌려 연결 성공 상태로 둔다."""
    realtime_ws.append(ws)

    def on_message(msg):
        try:
            data = json.loads(msg)
        except Exception:
            return
        if data.get('event') == 'phx_join':
            topic = data.get('topic', '')
            table = str(topic).split(':')[-1]
            reply = {'ref': data.get('ref'), 'event': 'phx_reply', 'topic': topic,
                     'payload': {'status': 'ok', 'response': {'postgres_changes': [
                         {'id': 1, 'event': '*', 'schema': 'public', 'table': table}]}}}
            try:
                ws.send(json.dumps(reply))
            except Exception:
                pass

    ws.on_message(on_message)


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


def dup_ids(page):
    return page.evaluate("""() => {
      const seen = {}, dup = [];
      document.querySelectorAll('[id]').forEach(el => {
        if (seen[el.id]) dup.push(el.id); else seen[el.id] = 1;
      });
      return dup;
    }""")


def qr_status(page, root):
    """설정 화면 하나의 공용 QR 상태를 읽는다 — 캔버스 개수·픽셀·QR 모듈 일치·주소·복사 버튼."""
    return page.evaluate("""(root) => {
      const el = document.querySelector(root);
      if (!el) return null;
      const canvases = el.querySelectorAll('canvas.qr-canvas');
      const res = {
        canvases: canvases.length,
        copyBtn: !!el.querySelector('.qr-copy-btn'),
        hasZoneList: el.innerText.includes('구역별'),
        hasZoneParam: el.innerText.includes('?zone='),
        innerText: el.innerText,
        urlEl: (el.querySelector('#publicQrUrl') || {}).textContent || ''
      };
      const cv = canvases[0];
      if (!cv) return res;
      const ctx = cv.getContext('2d');
      const img = ctx.getImageData(0, 0, cv.width, cv.height).data;
      let dark = 0;
      for (let i = 0; i < img.length; i += 4) if (img[i] < 128) dark++;
      const text = cv.getAttribute('data-qr') || '';
      let mismatches = -1, modules = 0;
      try {
        const m = QR.build(text);
        const quiet = 4;
        const scale = cv.width / (m.size + quiet * 2);
        mismatches = 0; modules = m.size;
        for (let r = 0; r < m.size; r++) for (let c = 0; c < m.size; c++) {
          const x = Math.floor((c + quiet + 0.5) * scale);
          const y = Math.floor((r + quiet + 0.5) * scale);
          const isDark = img[(y * cv.width + x) * 4] < 128;
          if (isDark !== !!m.modules[r][c]) mismatches++;
        }
      } catch (e) { mismatches = -2; }
      Object.assign(res, {
        width: cv.width, height: cv.height, dark, total: cv.width * cv.height,
        dataQr: text, modules, mismatches
      });
      return res;
    }""", root)


def col_x(page, name):
    return page.eval_on_selector(f'[data-col="{name}"]', 'el => el.getBoundingClientRect().x')


def main():
    port = serve()
    with sync_playwright() as p:
        browser = p.chromium.launch(args=['--no-sandbox'])
        ctx = browser.new_context(viewport={'width': 1440, 'height': 900})
        ctx.grant_permissions(['clipboard-read', 'clipboard-write'])
        ctx.add_init_script("localStorage.setItem('wh_sb_url','http://localdb.test');"
                            "localStorage.setItem('wh_sb_key','test-key');")
        page = ctx.new_page()
        page_errors = []
        page.on('pageerror', lambda e: page_errors.append(str(e)))
        page.on('console', lambda m: page_errors.append('console:' + m.text) if m.type == 'error' else None)
        page.route('**/*', route_handler)
        page.route_web_socket(re.compile(r'^ws://localdb\.test/.*'), ws_handler)
        page.goto(f'http://127.0.0.1:{port}/index.html', wait_until='load')
        page.wait_for_timeout(700)

        print('\n[1] 데스크탑 1440px — 3분할 기본 구성')
        c.eq(page.eval_on_selector('#deskDash', 'el => getComputedStyle(el).display'), 'grid', '데스크탑: 3분할 그리드 보임')
        c.eq(page.eval_on_selector('nav.bottom-nav', 'el => getComputedStyle(el).display'), 'none', '데스크탑: 하단 탭바 숨김')
        c.eq(page.eval_on_selector('#appMain', 'el => getComputedStyle(el).display'), 'none', '데스크탑: 모바일 본문 숨김')
        order = page.evaluate("""() => {
          const cols = [...document.querySelectorAll('.dash .col')];
          return cols.sort((a, b) => a.getBoundingClientRect().x - b.getBoundingClientRect().x)
                     .map(el => el.dataset.col);
        }""")
        c.eq(order, ['map', 'all', 'logs'], '칼럼 좌→우 순서: 도면 · 전체 재고 · 입출고 기록')
        c.ok(page.eval_on_selector('#colMapBody .floor-grid', 'el => el.querySelectorAll(".blk").length') >= 15, '1칼럼: 도면 블록 렌더')
        c.eq(page.eval_on_selector_all('#colAllBody .item-card', 'els => els.length'), 30, '2칼럼: 전체 재고 30건 렌더')
        c.eq(page.eval_on_selector_all('#colLogsBody .log-row', 'els => els.length'), 12, '3칼럼: 입출고 기록 12건 렌더')
        dash_w = page.eval_on_selector('#deskDash', 'el => el.getBoundingClientRect().width')
        c.ok(dash_w >= 1400, '본문 폭이 1440px 근처로 넓어짐', f'(width={dash_w})')
        c.eq(dup_ids(page), [], 'DOM ID 중복 없음 (데스크탑)')
        page.screenshot(path=f'{OUT}/01-desktop-1440.png')

        print('\n[1-2] 첫 데이터를 읽기 전에는 칼럼에 불러오는 중 안내')
        loading = page.evaluate("""() => {
          dataReady = false; render();
          const txt = ['colMapBody','colAllBody','colLogsBody'].map(id => document.getElementById(id).innerText.trim());
          dataReady = true; render();
          return txt;
        }""")
        c.eq(loading, ['불러오는 중…'] * 3, '데이터 로드 전 세 칼럼에 불러오는 중 안내')
        c.eq(page.eval_on_selector_all('#colAllBody .item-card', 'els => els.length'), 30, '데이터 로드 후 다시 정상 렌더')

        print('\n[2] 칼럼 독립 스크롤 + 재렌더 시 스크롤 위치 보존')
        page.eval_on_selector('#colAllBody', 'el => el.scrollTop = 260')
        page.eval_on_selector('#colLogsBody', 'el => el.scrollTop = 60')
        page.wait_for_timeout(80)
        tops = page.evaluate("""() => ({
            map: document.getElementById('colMapBody').scrollTop,
            all: document.getElementById('colAllBody').scrollTop,
            logs: document.getElementById('colLogsBody').scrollTop })""")
        c.eq(tops['all'], 260, '2칼럼 스크롤이 따로 움직임')
        c.eq(tops['logs'], 60, '3칼럼 스크롤도 따로 움직임')
        c.eq(tops['map'], 0, '1칼럼은 스크롤 영향 없음')
        page.evaluate('render()')
        page.wait_for_timeout(80)
        tops2 = page.evaluate("""() => ({
            all: document.getElementById('colAllBody').scrollTop,
            logs: document.getElementById('colLogsBody').scrollTop })""")
        c.eq(tops2['all'], 260, '재렌더 후 2칼럼 스크롤 위치 보존')
        c.eq(tops2['logs'], 60, '재렌더 후 3칼럼 스크롤 위치 보존')

        print('\n[3] 🛒 구매 드로어 (2칼럼 상단 버튼)')
        page.click('.col-all .desk-btn')
        page.wait_for_timeout(400)
        c.eq(page.eval_on_selector('#purchaseDrawer', 'el => getComputedStyle(el).display'), 'flex', '구매 드로어 열림')
        c.ok(page.eval_on_selector('#purchaseDrawerBody', 'el => el.querySelectorAll(".buy-add").length') == 1, '구매 드로어에 구매 입력 폼')
        page.fill('#purchaseDrawerBody .bi-name', '테스트 구매품')
        page.fill('#purchaseDrawerBody .bi-qty', '3')
        page.click('#purchaseDrawerBody .buy-add-btn')
        page.wait_for_timeout(500)
        c.ok(page.eval_on_selector('#purchaseDrawerBody', 'el => el.innerText.includes("테스트 구매품")'), '구매 항목 추가가 드로어에 바로 반영')
        page.screenshot(path=f'{OUT}/02-desktop-purchase-drawer.png')
        page.click('#purchaseDrawer .drawer-close')
        page.wait_for_timeout(250)
        c.eq(page.eval_on_selector('#purchaseDrawer', 'el => getComputedStyle(el).display'), 'none', '구매 드로어 닫힘')

        print('\n[4] ⚙️ 설정 드로어 (1칼럼 우측 상단 버튼)')
        page.click('.col-map .desk-btn')
        page.wait_for_timeout(300)
        c.eq(page.eval_on_selector('#settingsDrawer', 'el => getComputedStyle(el).display'), 'flex', '설정 드로어 열림')
        c.ok(page.eval_on_selector('#settingsDrawerBody', 'el => !!el.querySelector("#cfgUrl")'), '설정 드로어에 Supabase 연결 내용')
        base_url = f'http://127.0.0.1:{port}/index.html'
        qs = qr_status(page, '#settingsDrawerBody')
        c.eq(qs['canvases'], 1, '설정 드로어: 공용 QR 캔버스 1개만 표시')
        c.ok('공용 QR 코드' in qs['innerText'], '설정 드로어: 공용 QR 코드 제목 표시')
        c.ok(not qs['hasZoneList'] and not qs['hasZoneParam'], '설정 드로어: 구역별 QR(?zone=) 목록 제거됨')
        c.eq(qs['dataQr'], base_url, '설정 드로어: QR 주소는 자재창고 메인 페이지 공용 주소')
        c.eq(qs['urlEl'], base_url, '설정 드로어: 표시된 공용 주소도 메인 페이지 주소')
        c.ok(qs['width'] >= 200 and qs['height'] >= 200 and qs['dark'] > qs['total'] * 0.1 and qs['dark'] < qs['total'] * 0.6,
             '설정 드로어: QR 캔버스에 실제 QR 이미지 픽셀 렌더', f"(w={qs['width']}, dark={qs['dark']}/{qs['total']})")
        c.eq(qs['mismatches'], 0, '설정 드로어: 캔버스 픽셀이 공용 주소 QR 모듈과 정확히 일치')
        c.ok(qs['copyBtn'], '설정 드로어: 공용 주소 복사 버튼 표시')
        page.click('#settingsDrawerBody .qr-copy-btn')
        page.wait_for_timeout(250)
        toast_txt = page.evaluate("() => { const t = document.getElementById('toast'); return t ? [t.textContent, t.classList.contains('show')] : null; }")
        c.ok(toast_txt and toast_txt[1] and '복사' in toast_txt[0], '설정 드로어: 복사 누르면 토스트 피드백 표시', str(toast_txt))
        c.ok('복사됨' in page.eval_on_selector('#settingsDrawerBody .qr-copy-btn', 'el => el.textContent'), '설정 드로어: 복사 버튼도 복사됨 상태로 피드백')
        clip = page.evaluate("async () => { try { return await navigator.clipboard.readText(); } catch (e) { return 'ERR:' + e.message; } }")
        c.eq(clip, base_url, '설정 드로어: 클립보드에 공용 주소가 복사됨')
        c.eq(dup_ids(page), [], 'DOM ID 중복 없음 (드로어 열림)')
        page.screenshot(path=f'{OUT}/03-desktop-settings-drawer.png')
        page.keyboard.press('Escape')
        page.wait_for_timeout(250)
        c.eq(page.eval_on_selector('#settingsDrawer', 'el => getComputedStyle(el).display'), 'none', 'ESC로 설정 드로어 닫힘')

        print('\n[5] 수량 변경 즉시 동기화 (전체 재고 ↔ 입출고 기록)')
        first_qty_before = page.eval_on_selector('#colAllBody .item-card .qty-val', 'el => el.textContent')
        logs_before = page.eval_on_selector_all('#colLogsBody .log-row', 'els => els.length')
        page.click('#colAllBody .item-card .qty-btn')  # 첫 카드의 - (차감)
        page.wait_for_timeout(300)
        c.eq(page.eval_on_selector('#qtyModal', 'el => el.classList.contains("open")'), True, '수량 모달 열림')
        page.click('#qtyModal .qty-step button:first-child')  # - 1
        page.wait_for_timeout(120)
        page.click('#qtySave')
        page.wait_for_timeout(700)
        first_qty_after = page.eval_on_selector('#colAllBody .item-card .qty-val', 'el => el.textContent')
        c.eq(int(first_qty_after), int(first_qty_before) - 1, '2칼럼 재고 수량이 1 줄어듦')
        c.eq(page.eval_on_selector_all('#colLogsBody .log-row', 'els => els.length'), logs_before + 1, '3칼럼에 입출고 기록이 바로 추가됨')
        c.ok('-1' in page.eval_on_selector('#colLogsBody .log-row', 'el => el.innerText'), '새 기록이 차감(-) 건')

        print('\n[6] 품목 추가/삭제가 칼럼·기록에 동기화')
        page.click('#colAllBody .add-btn')
        page.wait_for_timeout(250)
        page.fill('#editName', '새 시험 자재')
        page.fill('#editQty', '7')
        page.click('#itemModal .btn-full')
        page.wait_for_timeout(700)
        c.ok(page.eval_on_selector('#colAllBody', 'el => el.innerText.includes("새 시험 자재")'), '추가한 품목이 2칼럼에 바로 보임')
        c.ok(page.eval_on_selector('#colLogsBody .log-row', 'el => el.innerText.includes("새 시험 자재")'), '추가한 품목이 3칼럼 기록에도 보임')
        page.click('#colAllBody .item-card .item-del')
        page.wait_for_timeout(250)
        page.click('#confirmOk')
        page.wait_for_timeout(700)
        c.ok(not page.eval_on_selector('#colAllBody', 'el => el.innerText.includes("새 시험 자재")'), '삭제한 품목이 2칼럼에서 사라짐')

        print('\n[7] 도면 구역 선택 → 2칼럼 필터 동기화')
        page.click('#colMapBody .blk.kind-zone')
        page.wait_for_timeout(300)
        zone_txt = page.eval_on_selector('#colAllBody .section-head strong', 'el => el.textContent')
        c.ok('구역' in zone_txt and '(' in zone_txt, '2칼럼이 고른 구역 목록으로 바뀜', f'({zone_txt})')
        c.ok(page.eval_on_selector_all('#colMapBody .blk.picked', 'els => els.length') == 1, '1칼럼에서 고른 구역이 표시됨')
        c.ok(page.eval_on_selector('#colAllBody', 'el => !!el.querySelector(".back-btn")'), '2칼럼에 ← 전체 버튼')
        page.click('#colAllBody .back-btn')
        page.wait_for_timeout(250)
        c.ok('전체' in page.eval_on_selector('#colAllBody .section-head', 'el => el.innerText'), '← 전체로 전체 재고 복귀')

        print('\n[7-2] 도면 구역 재클릭 토글 — 선택 해제 → 전체 재고 복귀')
        page.click('#colMapBody .blk[data-id="zone_A"]')
        page.wait_for_timeout(250)
        c.ok('A구역' in page.eval_on_selector('#colAllBody .section-head', 'el => el.innerText'), 'A구역 클릭: 2칼럼이 A구역 필터')
        c.eq(page.eval_on_selector('#colMapBody .blk[data-id="zone_A"]', 'el => el.classList.contains("picked")'), True, 'A구역 선택 하이라이트 표시')
        c.ok('다시 누르면' in page.eval_on_selector('#colMapBody .map-hint', 'el => el.innerText'), '선택 중 안내: 같은 구역을 다시 누르면 해제')
        page.click('#colMapBody .blk[data-id="zone_A"]')
        page.wait_for_timeout(250)
        all_txt = page.eval_on_selector('#colAllBody', 'el => el.innerText')
        c.ok('전체 30종' in all_txt and 'A구역 (' not in all_txt, '같은 구역 재클릭: 2칼럼이 전체 재고로 복귀')
        c.eq(page.eval_on_selector_all('#colMapBody .blk.picked', 'els => els.length'), 0, '재클릭: 도면 선택 하이라이트 해제')
        c.eq(page.eval_on_selector('#colAllBody', 'el => !!el.querySelector(".back-btn")'), False, '재클릭: ← 전체 버튼 사라짐')
        c.eq(page.eval_on_selector_all('#colAllBody .item-card', 'els => els.length'), 30, '재클릭: 전체 재고 30건 다시 표시')
        c.ok('구역을 누르면' in page.eval_on_selector('#colMapBody .map-hint', 'el => el.innerText'), '해제 후 안내가 기본 문구로 복귀')
        page.screenshot(path=f'{OUT}/03b-desktop-zone-toggled-off.png')
        # 다른 구역 선택 중에는 그 구역으로 바로 바뀌고, 같은 구역을 다시 누르면 해제
        page.click('#colMapBody .blk[data-id="zone_B"]')
        page.wait_for_timeout(200)
        c.ok('B구역' in page.eval_on_selector('#colAllBody .section-head', 'el => el.innerText'), 'B구역 선택: 2칼럼이 B구역 필터')
        page.click('#colMapBody .blk[data-id="zone_A"]')
        page.wait_for_timeout(200)
        picked_ids = page.eval_on_selector_all('#colMapBody .blk.picked', 'els => els.map(e => e.dataset.id)')
        c.eq(picked_ids, ['zone_A'], '다른 구역 클릭: 선택이 A구역 하나로 교체')
        c.ok('A구역' in page.eval_on_selector('#colAllBody .section-head', 'el => el.innerText'), '다른 구역 클릭: 2칼럼도 A구역으로 교체')
        page.click('#colMapBody .blk[data-id="zone_A"]')
        page.wait_for_timeout(200)
        c.eq(page.eval_on_selector_all('#colMapBody .blk.picked', 'els => els.length'), 0, 'A구역 재클릭: 선택 해제')
        c.ok('전체 30종' in page.eval_on_selector('#colAllBody', 'el => el.innerText'), 'A구역 재클릭: 전체 재고 복귀')
        # 검색 중에도 선택된 구역을 다시 누르면 검색까지 지우고 전체 재고로 복귀
        page.click('#colMapBody .blk[data-id="zone_A"]')
        page.wait_for_timeout(200)
        page.fill('#searchInput', '시험')
        page.wait_for_timeout(250)
        c.ok('검색 결과' in page.eval_on_selector('#colAllBody', 'el => el.innerText'), '구역 선택 중 검색: 2칼럼에 검색 결과')
        page.click('#colMapBody .blk[data-id="zone_A"]')
        page.wait_for_timeout(250)
        c.ok('전체 30종' in page.eval_on_selector('#colAllBody', 'el => el.innerText'), '검색 중 재클릭: 검색·필터 해제 후 전체 재고')
        c.eq(page.eval_on_selector('#searchInput', 'el => el.value'), '', '검색 중 재클릭: 검색어 입력칸도 비워짐')
        c.eq(page.eval_on_selector_all('#colMapBody .blk.picked', 'els => els.length'), 0, '검색 중 재클릭: 선택 하이라이트 해제')

        print('\n[8] 도면 편집 도크가 1칼럼 안에서 동작')
        page.click('#colMapBody .edit-btn')
        page.wait_for_timeout(300)
        c.eq(page.eval_on_selector('#colMapBody .edit-dock', 'el => getComputedStyle(el).position'), 'static', '도크가 칼럼 안에 놓임(고정 아님)')
        page.click('#colMapBody .blk[data-kind="door"]')
        page.wait_for_timeout(200)
        c.ok(page.eval_on_selector('#colMapBody .edit-dock', 'el => el.innerText.includes("칸")'), '블록 선택 시 이동·크기 도구 표시')
        # 편집 중에는 구역 블록을 눌러도 필터 토글이 아니라 블록 선택으로 동작한다
        page.click('#colMapBody .blk[data-id="zone_A"]')
        page.wait_for_timeout(200)
        c.ok(page.eval_on_selector('#colMapBody .blk.sel', 'el => el.dataset.id') == 'zone_A', '편집 중 구역 클릭: 블록이 선택됨(필터 아님)')
        c.ok(page.eval_on_selector('#colMapBody .edit-dock', 'el => el.innerText.includes("자재 구역")'), '편집 중 구역 선택: 편집 도크에 자재 구역 안내')
        c.ok('전체 30종' in page.eval_on_selector('#colAllBody', 'el => el.innerText'), '편집 중 구역 클릭: 2칼럼 전체 재고 유지')
        c.eq(page.eval_on_selector_all('#colMapBody .blk.picked', 'els => els.length'), 0, '편집 중에는 선택 하이라이트(picked) 없음')
        page.screenshot(path=f'{OUT}/04-desktop-edit-mode.png')
        page.click('#colMapBody .dock-actions .dk:nth-child(2)')  # 취소
        page.wait_for_timeout(300)
        c.eq(page.eval_on_selector_all('#colMapBody .edit-dock', 'els => els.length'), 0, '편집 취소 후 도크 사라짐')

        print('\n[8-2] 데스크탑 검색은 2칼럼(전체 재고)에 결과를 보여 준다')
        page.fill('#searchInput', '시험 자재 3')
        page.wait_for_timeout(300)
        c.ok(page.eval_on_selector('#colAllBody', 'el => el.innerText.includes("검색 결과")'), '2칼럼에 검색 결과 표시')
        c.ok(page.eval_on_selector('#colAllBody', 'el => !el.innerText.includes("시험 자재 4 ")'), '검색어와 무관한 품목은 숨김')
        c.ok(page.eval_on_selector('#colLogsBody', 'el => el.querySelectorAll(".log-row").length') > 0, '검색 중에도 3칼럼 기록 유지')
        page.click('#searchClear')
        page.wait_for_timeout(300)
        c.ok(page.eval_on_selector('#colAllBody', 'el => el.innerText.includes("전체 30종")'), '검색 지우면 전체 재고로 복귀')

        print('\n[9] 폭 줄이기: 1024px → 3분할 유지, 1023px → 모바일 5탭 + 드로어 자동 닫힘')
        page.set_viewport_size({'width': 1024, 'height': 860})
        page.wait_for_timeout(400)
        c.eq(page.eval_on_selector('#deskDash', 'el => getComputedStyle(el).display'), 'grid', '1024px: 3분할 유지')
        page.click('#colMapBody .blk[data-id="zone_C"]')
        page.wait_for_timeout(200)
        c.ok('C구역' in page.eval_on_selector('#colAllBody .section-head', 'el => el.innerText'), '1024px: 구역 클릭 → 2칼럼 필터')
        page.click('#colMapBody .blk[data-id="zone_C"]')
        page.wait_for_timeout(200)
        c.ok('전체 30종' in page.eval_on_selector('#colAllBody', 'el => el.innerText'), '1024px: 같은 구역 재클릭 → 전체 재고 복귀')
        c.eq(page.eval_on_selector_all('#colMapBody .blk.picked', 'els => els.length'), 0, '1024px: 재클릭 후 선택 하이라이트 해제')
        page.screenshot(path=f'{OUT}/05-desktop-1024.png')
        page.click('.col-all .desk-btn')
        page.wait_for_timeout(300)
        c.eq(page.eval_on_selector('#purchaseDrawer', 'el => getComputedStyle(el).display'), 'flex', '1024px: 드로어 열림')
        page.set_viewport_size({'width': 1023, 'height': 860})
        page.wait_for_timeout(500)
        c.eq(page.eval_on_selector('#deskDash', 'el => getComputedStyle(el).display'), 'none', '1023px: 3분할 숨김')
        c.eq(page.eval_on_selector('#appMain', 'el => getComputedStyle(el).display'), 'block', '1023px: 모바일 본문 표시')
        c.eq(page.eval_on_selector('nav.bottom-nav', 'el => getComputedStyle(el).display'), 'flex', '1023px: 하단 5탭 표시')
        c.eq(page.eval_on_selector_all('nav.bottom-nav .nav-btn', 'els => els.length'), 5, '하단 탭 5개 유지')
        c.eq(page.eval_on_selector('#purchaseDrawer', 'el => getComputedStyle(el).display'), 'none', '좁히면 데스크탑 드로어가 닫힘')
        c.eq(dup_ids(page), [], 'DOM ID 중복 없음 (1023px)')
        c.ok(page.eval_on_selector('#appMain .floor-grid', 'el => el.querySelectorAll(".blk").length') >= 15, '모바일: 도면 탭 내용 렌더')
        page.screenshot(path=f'{OUT}/06-mobile-1023.png')

        print('\n[10] 모바일 390px — 5탭 그대로 동작')
        page.set_viewport_size({'width': 390, 'height': 844})
        page.wait_for_timeout(400)
        page.screenshot(path=f'{OUT}/07-mobile-390-map.png')
        for tab, marker in [('all', '.item-card'), ('logs', '.log-row'), ('purchase', '.buy-add')]:
            page.click(f'nav.bottom-nav .nav-btn[data-tab="{tab}"]')
            page.wait_for_timeout(250)
            c.ok(page.eval_on_selector_all(f'#appMain {marker}', 'els => els.length') >= 1, f'모바일 {tab} 탭 내용 표시')
            page.screenshot(path=f'{OUT}/08-mobile-390-{tab}.png')
        page.click('nav.bottom-nav .nav-btn[data-tab="settings"]')
        page.wait_for_timeout(250)
        c.ok(page.eval_on_selector('#appMain', 'el => !!el.querySelector("#cfgUrl")'), '모바일 QR·연결 탭 표시')
        base_url = f'http://127.0.0.1:{port}/index.html'
        qm = qr_status(page, '#appMain')
        c.eq(qm['canvases'], 1, '모바일 설정 탭: 공용 QR 캔버스 1개만 표시')
        c.ok(not qm['hasZoneList'] and not qm['hasZoneParam'], '모바일 설정 탭: 구역별 QR(?zone=) 목록 제거됨')
        c.eq(qm['dataQr'], base_url, '모바일 설정 탭: QR 주소는 자재창고 메인 페이지 공용 주소')
        c.eq(qm['urlEl'], base_url, '모바일 설정 탭: 표시된 공용 주소')
        c.ok(qm['width'] >= 200 and qm['dark'] > qm['total'] * 0.1 and qm['dark'] < qm['total'] * 0.6,
             '모바일 설정 탭: QR 캔버스에 실제 QR 이미지 픽셀 렌더', f"(w={qm['width']}, dark={qm['dark']}/{qm['total']})")
        c.eq(qm['mismatches'], 0, '모바일 설정 탭: 캔버스 픽셀이 공용 주소 QR 모듈과 정확히 일치')
        c.ok(qm['copyBtn'], '모바일 설정 탭: 공용 주소 복사 버튼 표시')
        page.click('#appMain .qr-copy-btn')
        page.wait_for_timeout(250)
        tm = page.evaluate("() => { const t = document.getElementById('toast'); return t ? [t.textContent, t.classList.contains('show')] : null; }")
        c.ok(tm and tm[1] and '복사' in tm[0], '모바일 설정 탭: 복사 시 토스트 피드백 표시', str(tm))
        c.ok('복사됨' in page.eval_on_selector('#appMain .qr-copy-btn', 'el => el.textContent'), '모바일 설정 탭: 복사 버튼 피드백')
        page.screenshot(path=f'{OUT}/08-mobile-390-settings.png')
        c.eq(dup_ids(page), [], 'DOM ID 중복 없음 (390px)')
        page.click('nav.bottom-nav .nav-btn[data-tab="map"]')
        page.wait_for_timeout(200)

        print('\n[10-2] 모바일 390px — 도면 구역 선택·복귀·재선택 (토글해도 막히지 않음)')
        page.click('#appMain .blk[data-id="zone_A"]')
        page.wait_for_timeout(250)
        c.ok('A구역' in page.eval_on_selector('#appMain .section-head', 'el => el.innerText'), '모바일: 구역 누르면 A구역 목록(zone 탭)')
        c.ok(page.eval_on_selector('#appMain', 'el => !!el.querySelector(".back-btn")'), '모바일: ← 도면 버튼 표시')
        page.click('#appMain .back-btn')
        page.wait_for_timeout(250)
        c.ok(page.eval_on_selector('#appMain', 'el => !!el.querySelector(".floor-grid")'), '모바일: ← 도면 → 도면으로 복귀')
        c.eq(page.eval_on_selector_all('#appMain .blk.picked', 'els => els.length'), 0, '모바일: 도면 복귀 시 선택 표시 없음')
        page.click('#appMain .blk[data-id="zone_A"]')
        page.wait_for_timeout(250)
        c.ok('A구역' in page.eval_on_selector('#appMain .section-head', 'el => el.innerText'), '모바일: 같은 구역을 다시 눌러도 A구역 목록이 정상 열림')
        page.click('#appMain .back-btn')
        page.wait_for_timeout(200)
        page.click('nav.bottom-nav .nav-btn[data-tab="all"]')
        page.wait_for_timeout(200)
        c.ok('전체 재고' in page.eval_on_selector('#appMain .section-head', 'el => el.innerText'), '모바일: 전체 탭에서 전체 재고 표시')
        page.click('nav.bottom-nav .nav-btn[data-tab="map"]')
        page.wait_for_timeout(200)

        print('\n[11] 다시 넓히기 → 3분할 복귀')
        page.set_viewport_size({'width': 1440, 'height': 900})
        page.wait_for_timeout(500)
        c.eq(page.eval_on_selector('#deskDash', 'el => getComputedStyle(el).display'), 'grid', '1440px: 3분할 복귀')
        c.eq(page.eval_on_selector('#appMain', 'el => el.innerHTML.trim()'), '', '모바일 본문 내용 정리됨')
        c.eq(page.eval_on_selector_all('.dash .col', 'els => els.length'), 3, '칼럼 3개 유지')
        c.eq(dup_ids(page), [], 'DOM ID 중복 없음 (복귀 후)')

        print('\n[12] 데스크탑 1280px 스크린샷')
        page.set_viewport_size({'width': 1280, 'height': 820})
        page.wait_for_timeout(400)
        page.screenshot(path=f'{OUT}/09-desktop-1280.png')
        c.eq(page.eval_on_selector_all('.dash .col', 'els => els.length'), 3, '1280px: 3칼럼')

        print('\n[12-1] 데스크탑에서 구역 선택 후 폭을 줄이면 모바일 도면에 선택 표시가 남지 않는다')
        page.click('#colMapBody .blk[data-id="zone_A"]')
        page.wait_for_timeout(200)
        c.eq(page.eval_on_selector_all('#colMapBody .blk.picked', 'els => els.length'), 1, '1280px: A구역 선택 표시')
        page.set_viewport_size({'width': 1023, 'height': 820})
        page.wait_for_timeout(400)
        c.eq(page.eval_on_selector('#deskDash', 'el => getComputedStyle(el).display'), 'none', '1023px: 3분할 숨김(리사이즈)')
        c.ok(page.eval_on_selector('#appMain', 'el => !!el.querySelector(".floor-grid")'), '1023px: 모바일 도면 표시')
        c.eq(page.eval_on_selector_all('#appMain .blk.picked', 'els => els.length'), 0, '1023px: 데스크탑 구역 선택 표시가 남지 않음')
        page.click('#appMain .blk[data-id="zone_A"]')
        page.wait_for_timeout(250)
        c.ok('A구역' in page.eval_on_selector('#appMain .section-head', 'el => el.innerText'), '1023px: A구역 목록으로 정상 진입')
        page.click('#appMain .back-btn')
        page.wait_for_timeout(200)
        page.set_viewport_size({'width': 1280, 'height': 820})
        page.wait_for_timeout(400)
        c.eq(page.eval_on_selector('#deskDash', 'el => getComputedStyle(el).display'), 'grid', '1280px: 3분할 복귀(리사이즈 후)')
        c.ok('전체 30종' in page.eval_on_selector('#colAllBody', 'el => el.innerText'), '1280px: 복귀 후 2칼럼 전체 재고')

        print('\n[12-2] QR 딥링크(?zone=) · 저장된 탭 해시(#tab=)로 새로 열어도 3분할 유지')
        page.goto(f'http://127.0.0.1:{port}/index.html?zone=C', wait_until='load')
        page.wait_for_timeout(700)
        c.eq(page.eval_on_selector('#deskDash', 'el => getComputedStyle(el).display'), 'grid', '?zone=C 로 열어도 3분할')
        c.ok('C구역' in page.eval_on_selector('#colAllBody .section-head', 'el => el.innerText'), '?zone=C: 2칼럼이 C구역 목록')
        c.ok(page.eval_on_selector_all('#colMapBody .blk.picked', 'els => els.length') == 1, '?zone=C: 도면에 C구역 표시')
        page.click('.col-map .desk-btn')
        page.wait_for_timeout(250)
        zq = qr_status(page, '#settingsDrawerBody')
        c.eq(zq['dataQr'], base_url, '?zone=C 로 들어와도 공용 QR 주소에는 구역 파라미터·해시가 섞이지 않음')
        c.ok(zq['mismatches'] == 0, '?zone=C 상태의 설정 드로어에서도 공용 QR 렌더')
        page.keyboard.press('Escape')
        page.wait_for_timeout(200)
        page.goto(f'http://127.0.0.1:{port}/index.html#tab=purchase', wait_until='load')
        page.wait_for_timeout(700)
        c.eq(page.eval_on_selector('#deskDash', 'el => getComputedStyle(el).display'), 'grid', '#tab=purchase 해시로 열어도 3분할')
        c.eq(page.eval_on_selector_all('.dash .col', 'els => els.length'), 3, '해시 진입: 칼럼 3개')
        c.eq(dup_ids(page), [], 'DOM ID 중복 없음 (해시 진입)')

        print('\n[13] 스크립트 오류 · 실제 DB 접근 여부')
        c.eq(page_errors, [], 'JS 오류 없음')
        c.ok(all('localdb.test' == h for h in state['hosts']), '바깥 요청은 모두 차단(가짜 DB만 사용)', str(state['hosts']))
        print(f'  (가로챈 쓰기 요청 {len(state["writes"])}건: {state["writes"][:8]} ...)')

        browser.close()

    print(f'\n결과: 통과 {c.passes} / 실패 {len(c.fails)}')
    if c.fails:
        print('실패 항목:')
        for f in c.fails:
            print(' -', f)
        sys.exit(1)


if __name__ == '__main__':
    main()
