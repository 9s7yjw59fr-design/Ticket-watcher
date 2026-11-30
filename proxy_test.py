"""Piletimaailm through the IPRoyal proxy: Cloudflare, login, then a Draamateater scouting run (no purchase).

Reports to Telegram and commits a short log (no passwords, no emails) to
calibration/proxy-piletimaailm.txt. Images, video and fonts are blocked to save proxy data.
"""
import base64, os, re, time
import requests
from playwright.sync_api import sync_playwright

STATE = {}
HANDOVER_SECONDS = 120
HOME = "https://www.piletimaailm.com/"
COOKIE_WORDS = ["Nõustun", "Nõustu", "Luba kõik", "Luban kõik küpsised", "Aktsepteeri", "Accept all", "Accept", "Allow all", "OK"]
LOGIN_WORDS = ["Logi sisse", "Sisene", "Sisselogimine", "Minu konto", "Log in", "Login", "Sign in", "My account"]
LOGGED_IN_WORDS = ["Logi välja", "Välju", "Log out", "Logout", "Sign out"]
BLOCK_WORDS = ["Attention Required", "Just a moment", "Sorry, you have been blocked", "Verify you are human"]
EMAIL_SEL = "input[type=email], input[name*=mail i], input[autocomplete=username], input[name*=user i], input[name*=login i]"
PW_SEL = "input[type=password], input[name*=pass i], input[placeholder*=Parool i], input[placeholder*=Password i]"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36")


def tg(text):
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    print("[TG]", text)
    if tok and chat:
        requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                      json={"chat_id": chat, "text": text}, timeout=15)


def commit(path, text):
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not (token and repo):
        return
    url = f"https://api.github.com/repos/{repo}/contents/{path}"
    h = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    old = requests.get(url, headers=h, timeout=20)
    body = {"message": f"proxy test: {path}", "content": base64.b64encode(text.encode()).decode()}
    if old.status_code == 200:
        body["sha"] = old.json()["sha"]
    print("commit", path, requests.put(url, headers=h, json=body, timeout=60).status_code)


def safe(s):
    s = re.sub(r"\S+@\S+", "[email]", s or "")
    return re.sub(r"\s+", " ", s).strip()[:80]


def click_text(scope, words, timeout=2500):
    for w in words:
        try:
            loc = scope.get_by_role("button", name=re.compile(re.escape(w), re.I))
            if loc.count() == 0:
                loc = scope.get_by_role("link", name=re.compile(re.escape(w), re.I))
            if loc.count() == 0:
                loc = scope.get_by_text(re.compile(rf"^\s*{re.escape(w)}\s*$", re.I))
            n = loc.count()
        except Exception:
            continue
        for i in range(min(n, 3)):
            el = loc.nth(i)
            try:
                if el.is_visible():
                    el.click(timeout=timeout)
                    return w
            except Exception:
                pass
    return None


def first_visible(page, sel):
    loc = page.locator(sel)
    for i in range(min(loc.count(), 10)):
        el = loc.nth(i)
        try:
            if el.is_visible() and not el.evaluate(
                    "e => !!e.closest('footer') || /newsletter|performance/i.test(e.name || '')"):
                return el
        except Exception:
            pass
    return None


def snapshot(page, log, label):
    try:
        log.append(f"\n## {label}\nurl: {page.url.split('?')[0]}\ntitle: {safe(page.title())}")
        for el in page.locator("input:visible").all()[:15]:
            log.append(f"input type={el.get_attribute('type')} name={el.get_attribute('name')} "
                       f"placeholder={safe(el.get_attribute('placeholder'))}")
        texts = []
        for el in page.locator("button:visible, a:visible, [role=button]:visible").all()[:80]:
            try:
                t = safe(el.inner_text(timeout=500)) or safe(el.get_attribute("aria-label"))
                if t and t not in texts:
                    texts.append(t)
            except Exception:
                pass
        log.append("clickables: " + " | ".join(texts[:40]))
    except Exception as e:
        log.append(f"snapshot error: {type(e).__name__}")


def settle(page, secs=3):
    """Let a navigation (cookie form submit, login reload) finish before reading the page."""
    for _ in range(3):
        try:
            page.wait_for_load_state("domcontentloaded", timeout=20000)
            time.sleep(secs)
            page.evaluate("1")
            return
        except Exception:
            time.sleep(2)


def accept_cookies(page, log=None):
    """Piletimaailm's banner is a form with an agree_to_all submit; it reloads the page."""
    hit = None
    try:
        el = page.locator("input[name=agree_to_all], button[name=agree_to_all]")
        if el.count() and el.first.is_visible():
            el.first.click(timeout=5000)
            hit = "agree_to_all"
    except Exception:
        pass
    if not hit:
        hit = click_text(page, COOKIE_WORDS)
    if hit:
        settle(page)
    if log is not None:
        log.append(f"cookie banner: {hit}")
    return hit


def blocked(page):
    try:
        t = page.title()
        body = page.locator("body").inner_text(timeout=3000)[:3000]
    except Exception:
        return True
    return any(w.lower() in (t + " " + body).lower() for w in BLOCK_WORDS)


# ---------- Draamateater -> Piletimaailm scouting (no purchase, nothing added to basket) ----------
SHOW_PAGES = [
    "https://www.draamateater.ee/en/lavastus/ukskord-liibanonis/",
    "https://www.draamateater.ee/en/lavastus/lehman-brothers/",
    "https://www.draamateater.ee/en/lavastus/hamlet/",
    "https://www.draamateater.ee/en/lavastus/prima-facie/",
    "https://www.draamateater.ee/en/lavastus/rahamaa/",
]
BUY_WORDS = ["Osta piletid", "Osta pilet", "Osta", "Vali kohad", "Vali", "Buy tickets", "Buy"]
BASKET_WORDS = ["Lisa ostukorvi", "Ostukorvi", "Lisa korvi", "Edasi", "Jätka", "Add to cart", "Continue"]


def seat_facts(pg, log, label):
    try:
        info = pg.evaluate("""() => {
            const q = s => document.querySelectorAll(s).length;
            const cls = {};
            document.querySelectorAll('svg *, [class*=seat i], [data-seat], [data-seat-id], [data-id]').forEach(e => {
                const c = (e.getAttribute('class') || '').split(' ')[0];
                if (c) cls[c] = (cls[c] || 0) + 1;
            });
            const top = Object.entries(cls).sort((a, b) => b[1] - a[1]).slice(0, 8);
            return {svg: q('svg'), circle: q('svg circle'), rect: q('svg rect'), canvas: q('canvas'),
                    seatClass: q('[class*=seat i]'), dataSeat: q('[data-seat],[data-seat-id]'), classes: top};
        }""")
        log.append(f"\n## {label}\nurl: {pg.url.split('?')[0]}\nshapes: {info}")
        samples = pg.evaluate("""() => Array.from(document.querySelectorAll('[class*=seat i], [data-seat], [data-seat-id], svg circle'))
            .slice(0, 6).map(e => Array.from(e.attributes).filter(a => a.name !== 'd' && a.name !== 'points')
            .map(a => a.name + '=' + a.value.slice(0, 40)).join(' '))""")
        log.append("seat samples: " + " || ".join(samples))
    except Exception as e:
        log.append(f"seat facts error: {type(e).__name__}")


def scout(ctx, page, log):
    # Confirm the login stuck
    try:
        page.goto("https://www.piletimaailm.com/", wait_until="domcontentloaded", timeout=45000)
        time.sleep(2)
        logged = any(page.get_by_text(re.compile(re.escape(w), re.I)).count() for w in LOGGED_IN_WORDS + ["Minu konto", "Minu piletid", "Profiil"])
        still_login = page.get_by_text(re.compile(r"^\s*Logi sisse\s*$", re.I)).count() > 0
        log.append(f"\n## login check after reload\naccount/logout text: {logged}\n'Logi sisse' still shown: {still_login}")
    except Exception as e:
        log.append(f"login check error: {type(e).__name__}")
    # Find Piletimaailm performance links from the Draamateater show pages
    links = []
    for url in SHOW_PAGES:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            time.sleep(2)
            for a in page.locator("a[href*='piletimaailm.com']").all()[:20]:
                h = a.get_attribute("href") or ""
                if h and h not in [l for _, l in links]:
                    links.append((url.rstrip('/').split('/')[-1], h))
        except Exception as e:
            log.append(f"show page {url.split('/')[-2]}: {type(e).__name__}")
    log.append(f"\npiletimaailm links found: {len(links)}")
    for name, h in links[:10]:
        log.append(f"  {name}: {h.split('?')[0]}")
    if not links:
        return "no Piletimaailm links found on Draamateater pages"
    buy = None
    for name, h in links:
        page.goto(h, wait_until="domcontentloaded", timeout=45000)
        settle(page)
        accept_cookies(page)
        snapshot(page, log, f"performance page ({name})")
        dates = []
        if "/buy" in h:
            dates = [h]
        else:
            for a in page.locator("a[href*='/buy']").all()[:30]:
                href = a.get_attribute("href") or ""
                if href and href not in dates:
                    dates.append(href)
        log.append(f"date buy links: {len(dates)} " + " | ".join(d.split('?')[0] for d in dates[:6]))
        if dates:
            url = dates[0] if dates[0].startswith("http") else "https://www.piletimaailm.com" + dates[0]
            # The seat plan needs its images to draw, so allow them from here on (fonts and video stay blocked).
            try:
                ctx.unroute_all(behavior="ignoreErrors")
            except TypeError:
                ctx.unroute_all()
            ctx.route(re.compile(r".*\.(mp4|webm)(\?.*)?$", re.I), lambda r: r.abort())
            net, cons = [], []
            page.on("console", lambda m: cons.append(f"{m.type}: {m.text[:150]}") if m.type in ("error", "warning") else None)
            page.on("requestfailed", lambda r: net.append(f"FAILED {r.resource_type} {r.url.split('?')[0][:120]} ({r.failure})"))
            page.on("response", lambda r: net.append(f"{r.status} {r.request.resource_type} {r.url.split('?')[0][:120]}")
                    if r.request.resource_type in ("xhr", "fetch", "script", "websocket") or r.status >= 400 else None)
            page.on("websocket", lambda w: net.append(f"WS {w.url.split('?')[0][:120]}"))
            page.on("request", lambda r: net.append(f"REQ {r.resource_type} {r.url.split('?')[0][:120]}")
                    if "queue.piletimaailm" in r.url or r.resource_type == "eventsource" else None)
            page.on("response", lambda r: net.append(f"RESP {r.status} {r.request.resource_type} {r.url.split('?')[0][:120]}")
                    if "queue.piletimaailm" in r.url else None)
            page.goto(url, wait_until="load", timeout=60000)
            settle(page, 8)
            try:
                page.wait_for_function(
                    "() => { const h = document.querySelector('#seat_selector_holder'); return h && h.children.length > 0 }",
                    timeout=3000)
                log.append("seat plan filled in")
            except Exception:
                log.append("seat plan still empty after 20 s")
            try:
                html = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[email]", page.content())
                commit("calibration/piletimaailm-buy.html", html)
                scripts = page.evaluate("""() => Array.from(document.querySelectorAll('script:not([src])'))
                    .map(s => s.textContent).filter(t => /seat|koht|plan|holder/i.test(t))
                    .map(t => t.replace(/\\s+/g, ' ').slice(0, 1500))""")
                log.append("inline seat scripts:\n  " + "\n  ".join(re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[email]", x) for x in scripts[:5]))
                log.append("webdriver flag seen by page: " + str(page.evaluate("() => navigator.webdriver")))
            except Exception as e:
                log.append(f"html dump error: {type(e).__name__}")
            try:
                src = page.evaluate("() => (typeof connectSeatpush === 'function') ? connectSeatpush.toString().slice(0, 2500) : 'not defined'")
                log.append("connectSeatpush source:\n  " + src.replace("\n", " "))
            except Exception as e:
                log.append(f"seatpush source error: {type(e).__name__}")
            try:
                p2 = ctx.new_page()
                p2.goto("https://ipinfo.io/json", timeout=30000)
                ip2 = re.search(r'"ip":\s*"([\d.]+)"', p2.content())
                p2.close()
                same = bool(ip2) and ip2.group(1) == STATE.get("ip", "")
                log.append(f"same exit IP as at start: {same}")
            except Exception as e:
                log.append(f"ip recheck error: {type(e).__name__}")
            log.append("network on seat page:\n  " + "\n  ".join(net[:80]))
            log.append("console errors:\n  " + "\n  ".join(cons[:20]))
            accept_cookies(page)
            buy = (name, page)
            break
    if not buy:
        return "logged in, but no buy button found on the Piletimaailm show pages"
    name, pg = buy
    pg.on("dialog", lambda d: d.accept())
    # 1. Section list ("Vabu kohti" per section) - this is what opens the seat plan
    sections = pg.evaluate("""() => Array.from(document.querySelectorAll('#screens_list li[data-screen]')).map(li => ({
        id: li.getAttribute('data-screen'),
        name: (li.querySelector('h2') || {}).innerText || '',
        free: parseInt(((li.innerText.match(/Vabu kohti:\\s*(\\d+)/) || [])[1]) || '0', 10)}))""")
    log.append(f"\n## sections\n{sections}")
    best = sorted([x for x in sections if x["free"] >= 2], key=lambda x: -x["free"])
    if not best:
        return f"logged in and on the '{name}' seat page, but no section has 2 free seats ({sections})"
    sec = best[0]
    pg.locator(f"#screens_list li[data-screen='{sec['id']}']").click(timeout=10000)
    try:
        pg.wait_for_function("() => { const h = document.querySelector('#seat_selector_holder'); return h && h.querySelectorAll('*').length > 5 }",
                             timeout=20000)
        log.append(f"seat plan opened for section {sec['name']}")
    except Exception:
        log.append("seat plan did not fill after clicking the section")
        return f"opened '{name}', clicked section {sec['name']}, but the seat plan did not appear"
    time.sleep(2)
    # 2. What the seats look like
    facts = pg.evaluate("""() => {
        const h = document.querySelector('#seat_selector_holder');
        const cls = {};
        h.querySelectorAll('*').forEach(e => { const c = e.getAttribute('class') || ''; if (c) cls[c] = (cls[c] || 0) + 1; });
        const samples = Array.from(h.querySelectorAll('*')).filter(e => (e.getAttribute('class') || '').match(/seat|koht|hall-element|place/i))
            .slice(0, 8).map(e => e.tagName.toLowerCase() + ' ' + Array.from(e.attributes).map(a => a.name + '=' + a.value.slice(0, 40)).join(' '));
        return {classes: Object.entries(cls).sort((a, b) => b[1] - a[1]).slice(0, 12), samples};
    }""")
    log.append(f"seat classes: {facts['classes']}")
    log.append("seat samples:\n  " + "\n  ".join(facts["samples"]))
    # 3. Pick 2 free seats next to each other: coloured price seats, not grey (taken)
    picked = pg.evaluate("""() => {
        const h = document.querySelector('#seat_selector_holder');
        const all = Array.from(h.querySelectorAll('.hall-element.seat.available'));
        const pos = e => ({x: parseFloat(e.style.left) || 0, y: parseFloat(e.style.top) || 0, w: e.offsetWidth || 25});
        all.sort((a, b) => pos(a).y - pos(b).y || pos(a).x - pos(b).x);
        let pair = null, how = '';
        for (let i = 0; i + 1 < all.length && !pair; i++) {
            const p1 = pos(all[i]), p2 = pos(all[i + 1]);
            if (Math.abs(p1.y - p2.y) < 3 && Math.abs(p2.x - p1.x) <= p1.w * 1.6 + 6) { pair = [all[i], all[i + 1]]; how = 'side by side'; }
        }
        for (let i = 0; i + 1 < all.length && !pair; i++) {
            if (Math.abs(pos(all[i]).y - pos(all[i + 1]).y) < 3) { pair = [all[i], all[i + 1]]; how = 'same row'; }
        }
        if (!pair && all.length >= 2) { pair = [all[0], all[1]]; how = 'any two'; }
        if (!pair) return {free: all.length, cls: null};
        pair[0].setAttribute('data-bot-pick', '1'); pair[1].setAttribute('data-bot-pick', '2');
        return {free: all.length, cls: pair[0].getAttribute('class'), how,
                at: pair.map(e => e.style.left + '/' + e.style.top)};
    }""")
    log.append(f"free seat candidates: {picked}")
    if not picked.get("cls"):
        return f"seat plan opened for '{name}' ({sec['name']}), but fewer than 2 free seats found"
    for n in ("1", "2"):
        try:
            pg.locator(f"[data-bot-pick='{n}']").click(timeout=5000)
            time.sleep(1)
        except Exception as e:
            log.append(f"seat {n} click error: {type(e).__name__}")
    try:
        lab = pg.evaluate("""() => {
            const seats = Array.from(document.querySelectorAll('[data-bot-pick]'));
            const markers = Array.from(document.querySelectorAll('#seat_selector_holder .row-marker'));
            const y = e => parseFloat(e.style.top) || 0;
            const row = s => { let best = null, d = 1e9; markers.forEach(m => { const dd = Math.abs(y(m) - y(s)); if (dd < d) { d = dd; best = m; } }); return best ? best.innerText.trim() : '?'; };
            const color = (seats[0].getAttribute('class') || '').split(' ').find(c => !['hall-element','seat','available','active','taken'].includes(c));
            let area = '';
            document.querySelectorAll('.price-classes').forEach(pc => { if (!area && pc.querySelector('span.' + color)) area = pc.querySelector('strong span').innerText.trim(); });
            const nums = seats.map(s => s.innerText.trim()).sort((a, b) => a - b);
            const dt = document.querySelector('#checkout-event .datetime');
            return {label: (area ? area + ', ' : '') + 'rida ' + row(seats[0]) + ', kohad ' + nums.join(' ja '), when: dt ? dt.innerText.trim() : ''};
        }""")
        STATE["labels"], STATE["when"] = lab["label"], lab["when"]
        STATE["seat_ids"] = pg.evaluate("() => Array.from(document.querySelectorAll('[data-bot-pick]')).map(e => e.id)")
        log.append(f"seat labels: {lab}")
    except Exception as e:
        log.append(f"seat label error: {type(e).__name__}")
    after = pg.evaluate("""() => Array.from(document.querySelectorAll('[data-bot-pick]')).map(e => e.getAttribute('class'))""")
    log.append(f"picked seat classes after click: {after}")
    # 4. Confirm selection -> this holds the seats on the account (10 min timer)
    try:
        pg.locator("#osta-pilet-kinnita-valik").click(timeout=8000)
        settle(pg, 5)
    except Exception as e:
        log.append(f"Kinnita valik error: {type(e).__name__}")
    snapshot(pg, log, "after Kinnita valik")
    try:
        crumbs = pg.locator("#progress-bar .current").first.inner_text(timeout=3000)
    except Exception:
        crumbs = "?"
    held = "soodustus" in crumbs.lower() or "ostja" in crumbs.lower() or "/seat_marked" in pg.url or "discount" in pg.url
    log.append(f"checkout step now: {crumbs} | held: {held}")
    # 5. Handover test: hold, tell Dajana exactly what to tap, release on a fixed countdown
    if not held:
        return f"'{name}': seats picked but the hold did not go through (step '{crumbs}')"
    labels = STATE.get("labels", "2 seats")
    when = STATE.get("when", "")
    buy_url = pg.url.split("/discount")[0].split("/seat_marked")[0]
    if not buy_url.endswith("/buy"):
        buy_url = buy_url.rstrip("/") + "/buy"
    from datetime import datetime, timedelta, timezone
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Europe/Tallinn")
    except Exception:
        tz = timezone(timedelta(hours=2))
    release_at = datetime.now(tz) + timedelta(seconds=HANDOVER_SECONDS)
    tg(f"TEST - seats held for you\n{name.title()} {when}\n{sec['name']}: {labels}\n\n"
       f"1. Tap the link (Safari, logged in)\n2. Tap {sec['name']}\n"
       f"3. At {release_at:%H:%M:%S} the seats turn blue (if not, reload and tap {sec['name']} again) - tap them, then Kinnita valik\n\n{buy_url}\n\n(Test: no need to pay.)")
    time.sleep(HANDOVER_SECONDS)
    try:
        pg.locator("#cancel_button, input[value='Loobu ostust']").first.click(timeout=8000)
        settle(pg, 2)
        log.append("released on countdown")
        tg(f"Released now: {labels}. Tap them. If they are not blue, reload the page and tap {sec['name']} again.")
        try:
            # Check from a fresh look whether the two seats really became free
            ids = STATE.get("seat_ids", [])
            time.sleep(3)
            pg.goto(buy_url, wait_until="load", timeout=60000)
            settle(pg, 4)
            pg.locator(f"#screens_list li[data-screen='{sec['id']}']").click(timeout=10000)
            pg.wait_for_function("() => document.querySelectorAll('#seat_selector_holder .seat').length > 5", timeout=20000)
            st = pg.evaluate("ids => ids.map(i => { const e = document.getElementById(i); return e ? e.getAttribute('class') : 'missing' })", ids)
            log.append(f"after release, held seats look like: {st}")
            free_now = all("available" in (c or "") for c in st) if st else False
            tg(f"Check: after release the 2 seats show as {'FREE' if free_now else 'NOT free'} ({', '.join(c.split()[-1] for c in st)})")
        except Exception as e2:
            log.append(f"release check error: {type(e2).__name__}")
    except Exception as e:
        log.append(f"release error: {type(e).__name__}")
        tg("Could not release the seats; they free up by themselves within 10 minutes.")
    return f"handover test for '{name}' {sec['name']} {labels}: held, released at {release_at:%H:%M:%S}"


def run(p, log):
    server, puser, ppass = (os.environ.get(k) for k in ("PROXY_SERVER", "PROXY_USER", "PROXY_PASS"))
    if not (server and puser and ppass):
        return "proxy secrets missing (PROXY_SERVER, PROXY_USER, PROXY_PASS)"
    proxy = {"server": server, "username": puser, "password": ppass}
    stealth_args = ["--disable-blink-features=AutomationControlled"]
    try:
        # Chrome's "new" headless mode behaves like a normal desktop browser.
        b = p.chromium.launch(headless=False, args=["--headless=new"] + stealth_args, proxy=proxy)
        log.append("browser: new headless")
    except Exception as e:
        b = p.chromium.launch(args=stealth_args, proxy=proxy)
        log.append(f"browser: classic headless ({type(e).__name__})")
    try:
        ctx = b.new_context(user_agent=UA, locale="et-EE", timezone_id="Europe/Tallinn",
                            viewport={"width": 1280, "height": 900})
        ctx.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
            Object.defineProperty(navigator, 'languages', {get: () => ['et-EE', 'et', 'en']});
            window.chrome = window.chrome || {runtime: {}};
        """)
        ctx.route(re.compile(r".*\.(png|jpe?g|gif|webp|avif|ico|mp4|webm|woff2?|ttf)(\?.*)?$", re.I),
                  lambda r: r.abort())
        page = ctx.new_page()
        try:
            page.goto("https://ipinfo.io/json", timeout=30000)
            body = page.content()
            country = re.search(r'"country":\s*"(\w+)"', body)
            ip = re.search(r'"ip":\s*"([\d.]+)"', body)
            STATE["ip"] = ip.group(1) if ip else ""
            log.append(f"proxy exit country: {country.group(1) if country else 'unknown'}")
            log.append(f"proxy password has sticky session: {'session' in (ppass or '').lower()}")
        except Exception as e:
            log.append(f"ip check failed: {type(e).__name__}")
        page.goto(HOME, wait_until="domcontentloaded", timeout=60000)
        for _ in range(6):
            if not blocked(page):
                break
            time.sleep(5)
        snapshot(page, log, "home")
        if blocked(page):
            return "still blocked by Cloudflare through the proxy"
        log.append("cloudflare: passed")
        accept_cookies(page, log)
        user, pw = os.environ.get("PILETIMAAILM_USER"), os.environ.get("PILETIMAAILM_PASS")
        if not (user and pw):
            return "Cloudflare passed, but PILETIMAAILM_USER / PILETIMAAILM_PASS secrets are missing"
        if not first_visible(page, PW_SEL):
            hit = None
            for attempt in range(3):
                try:
                    page.evaluate("window.scrollTo(0, 0)")
                except Exception:
                    pass
                hit = click_text(page, LOGIN_WORDS)
                if not hit:
                    for sel in ("a[href*='login' i]", "a[href*='sign_in' i]", "a[href*='session' i]",
                                "[data-target*='login' i]", "[class*=login i] a", "a:has-text('Logi')"):
                        el = first_visible(page, sel)
                        if el:
                            try:
                                el.click(timeout=3000)
                                hit = sel
                                break
                            except Exception:
                                pass
                log.append(f"login opener try {attempt + 1}: {hit}")
                if hit:
                    settle(page)
                    if first_visible(page, PW_SEL):
                        break
                else:
                    settle(page, 3)
            if not first_visible(page, PW_SEL):
                # The login form is always in the page, just hidden: fill and send it directly.
                try:
                    page.evaluate("""() => { const b = document.querySelector('input[name=agree_to_all]'); if (b) b.click(); }""")
                    settle(page, 3)
                except Exception:
                    pass
                ok = page.evaluate("""([u, p]) => {
                    const e = document.querySelector('#minu_piletimaailm_login #email, form[action*="badgers"] [name=email]');
                    const pw = document.querySelector('#minu_piletimaailm_login #password, form[action*="badgers"] [name=password]');
                    if (!e || !pw) return false;
                    e.value = u; pw.value = p; e.form.submit(); return true; }""", [user, pw])
                log.append(f"direct login form submit: {ok}")
                if not ok:
                    snapshot(page, log, "no login form")
                    return "Cloudflare passed, but the login form did not open this time"
                settle(page, 4)
                menu = page.evaluate("""() => { const m = document.querySelector('.minu_piletimaailm_items');
                    return m ? m.innerText.replace(/\\s+/g, ' ').trim().slice(0, 200) : '' }""")
                log.append("account menu: " + re.sub(r"\S+@\S+", "[email]", menu))
                if not re.search(r"logi välja", menu, re.I):
                    return "Cloudflare passed, direct login sent but not confirmed"
                try:
                    return "Cloudflare passed and login OK (direct). " + scout(ctx, page, log)
                except Exception as e:
                    return f"Cloudflare passed and login OK, scouting failed: {type(e).__name__}: {str(e)[:100]}"
        snapshot(page, log, "login form")
        pwb = first_visible(page, PW_SEL)
        email = None
        if pwb:
            for anc in ("xpath=ancestor::form[1]", "xpath=ancestor::div[.//input[@type='email' or contains(@name,'mail')]][1]"):
                try:
                    cand = pwb.locator(anc).locator(EMAIL_SEL).locator("visible=true")
                    if cand.count():
                        email = cand.first
                        break
                except Exception:
                    pass
        email = email or first_visible(page, EMAIL_SEL)
        if not email:
            return "Cloudflare passed, but no login email field found"
        email.fill(user, timeout=10000)
        if not pwb:
            email.press("Enter", timeout=5000)
            time.sleep(3)
            pwb = first_visible(page, PW_SEL)
        if not pwb:
            return "Cloudflare passed, but no password field found"
        pwb.fill(pw)
        try:
            html = pwb.evaluate("""e => {
                let c = e; for (let i = 0; i < 4 && c.parentElement; i++) c = c.parentElement;
                return c.outerHTML.replace(/value="[^"]*"/g, 'value=""').replace(/\\s+/g, ' ').slice(0, 1500);
            }""")
            log.append("login form html: " + re.sub(r"\S+@\S+", "[email]", html))
        except Exception:
            pass
        accept_cookies(page, log)
        if not first_visible(page, PW_SEL):
            # the cookie form reloaded the page; reopen login and refill
            click_text(page, LOGIN_WORDS)
            settle(page)
            e2, p2 = first_visible(page, EMAIL_SEL), first_visible(page, PW_SEL)
            if e2 and p2:
                e2.fill(user, timeout=10000)
                p2.fill(pw, timeout=10000)
                pwb = p2
        submitted = None
        for how, sel in (("form button", "xpath=ancestor::form[1]//*[self::input[@type='submit'] or self::button]"),
                         ("next submit", "xpath=following::input[@type='submit'][1]"),
                         ("next button", "xpath=following::button[1]")):
            try:
                btn = pwb.locator(sel)
                if btn.count() and btn.first.is_visible():
                    btn.first.click(timeout=5000)
                    submitted = how
                    break
            except Exception:
                pass
        if not submitted:
            try:
                ok = pwb.evaluate("e => { const f = e.closest('form'); if (f) { f.requestSubmit(); return true } return false }")
                submitted = "requestSubmit" if ok else None
            except Exception:
                pass
        if not submitted:
            try:
                pwb.press("Enter", timeout=5000)
                submitted = "enter"
            except Exception:
                pass
        log.append(f"login submitted via: {submitted}")
        time.sleep(3)
        settle(page, 4)
        for attempt in range(3):
            try:
                out = any(page.get_by_text(re.compile(re.escape(w), re.I)).count() for w in LOGGED_IN_WORDS)
                still_pw = first_visible(page, PW_SEL) is not None
                err = page.get_by_text(re.compile(r"vale parool|vale e-post|incorrect|invalid|ebaõnnestus|wrong", re.I)).count() > 0
                break
            except Exception:
                settle(page, 3)
        else:
            return "login submitted, but the page kept reloading"
        log.append(f"\n## after submit\nlogout text found: {out}\npassword field still visible: {still_pw}\nerror text found: {err}")
        try:
            log.append(f"url after submit: {page.url.split('?')[0]}")
            msgs = page.evaluate("""() => Array.from(document.querySelectorAll(
                '.alert, .flash, .notice, .error, .errors, [class*=flash], [class*=alert], [class*=notice], [class*=error]'))
                .map(e => e.innerText.trim()).filter(t => t && t.length < 200).slice(0, 6)""")
            log.append("messages on page: " + " | ".join(re.sub(r"\S+@\S+", "[email]", m) for m in msgs))
            menu = page.evaluate("""() => { const m = document.querySelector('.minu_piletimaailm_items');
                return m ? m.innerText.replace(/\\s+/g, ' ').trim().slice(0, 300) : 'no menu' }""")
            log.append("account menu text: " + re.sub(r"\S+@\S+", "[email]", menu))
            page.goto("https://www.piletimaailm.com/", wait_until="domcontentloaded", timeout=45000)
            settle(page)
            menu2 = page.evaluate("""() => { const m = document.querySelector('.minu_piletimaailm_items');
                return m ? m.innerText.replace(/\\s+/g, ' ').trim().slice(0, 300) : 'no menu' }""")
            log.append("account menu after reload: " + re.sub(r"\S+@\S+", "[email]", menu2))
            if re.search(r"logi välja|välju|minu piletid|minu andmed", menu2, re.I):
                out = True
        except Exception as e:
            log.append(f"after-submit details error: {type(e).__name__}")
        if err:
            return "Cloudflare passed, login error (check PILETIMAAILM_USER / PILETIMAAILM_PASS)"
        if out or not still_pw:
            try:
                return "Cloudflare passed and login OK. " + scout(ctx, page, log)
            except Exception as e:
                return f"Cloudflare passed and login OK, scouting failed: {type(e).__name__}: {str(e)[:100]}"
        return "Cloudflare passed, login result unclear"
    finally:
        b.close()


def main():
    log = ["# piletimaailm proxy test"]
    with sync_playwright() as p:
        try:
            res = run(p, log)
        except Exception as e:
            res = f"crash: {type(e).__name__}: {str(e)[:120]}"
    log.append(f"\nRESULT: {res}")
    commit("calibration/proxy-piletimaailm.txt", "\n".join(log))
    tg(f"Piletimaailm proxy test\n{res}")


if __name__ == "__main__":
    main()
