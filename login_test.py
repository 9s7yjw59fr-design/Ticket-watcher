"""Login test for Piletilevi and Piletimaailm.

Logs in with the PILETILEVI_* and PILETIMAAILM_* secrets, reports the result
to Telegram and commits a short text log (no passwords, no emails, no page
content after login) to calibration/login-<site>.txt so the steps can be tuned.
"""
import base64, os, re, time
import requests
from playwright.sync_api import sync_playwright

SITES = [
    ("piletilevi", "https://www.piletilevi.ee/", "PILETILEVI_USER", "PILETILEVI_PASS"),
]
COOKIE_WORDS = ["Luban kõik küpsised", "Nõustun", "Nõustu", "Luba kõik", "Aktsepteeri", "Accept all", "Accept", "Allow all", "OK"]
LOGIN_WORDS = ["Logi sisse", "Sisene", "Sisselogimine", "Log in", "Login", "Sign in", "Minu konto", "My account"]
STEP_WORDS = ["E-post", "E-mail", "Email", "Parool", "Parooliga", "Password", "Jätka", "Continue", "Edasi"]
LOGGED_IN_WORDS = ["Logi välja", "Välju", "Log out", "Logout", "Sign out"]
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")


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
    body = {"message": f"login test: {path}", "content": base64.b64encode(text.encode()).decode()}
    if old.status_code == 200:
        body["sha"] = old.json()["sha"]
    print("commit", path, requests.put(url, headers=h, json=body, timeout=60).status_code)


def safe(s):
    s = re.sub(r"\S+@\S+", "[email]", s or "")
    return re.sub(r"\s+", " ", s).strip()[:80]


def snapshot(page, log, label):
    """Record what is on screen: URL path, inputs and button/link texts (before login only)."""
    try:
        log.append(f"\n## {label}\nurl: {page.url.split('?')[0]}\ntitle: {safe(page.title())}")
        for el in page.locator("input:visible").all()[:15]:
            log.append(f"input type={el.get_attribute('type')} name={el.get_attribute('name')} "
                       f"placeholder={safe(el.get_attribute('placeholder'))}")
        texts = []
        for el in page.locator("button:visible, a:visible, [role=button]:visible").all()[:60]:
            t = safe(el.inner_text(timeout=500)) or safe(el.get_attribute("aria-label"))
            if t and t not in texts:
                texts.append(t)
        log.append("clickables: " + " | ".join(texts[:40]))
    except Exception as e:
        log.append(f"snapshot error: {e}")


EMAIL_SEL = ("input[type=email], input[name*=mail i], input[autocomplete=username], "
             "input[name*=user i], input[name*=login i]")
OPENER_RE = re.compile(r"login|logi|sisene|account|konto|profile|profiil|kasutaja|user|minu", re.I)


def header_items(page):
    items = page.locator("header a, header button, nav a, nav button, [class*=header i] a, "
                         "[class*=header i] button, [class*=user i], [class*=account i], [class*=profile i]")
    out = []
    for i in range(min(items.count(), 60)):
        el = items.nth(i)
        try:
            if not el.is_visible():
                continue
            desc = " ".join(f"{a}={safe(el.get_attribute(a))}" for a in ("href", "aria-label", "title", "class")
                            if el.get_attribute(a))
            out.append((el, desc))
        except Exception:
            pass
    return out


def login_email(page):
    """A visible login email box, skipping the footer newsletter signup."""
    loc = page.locator(EMAIL_SEL)
    for i in range(min(loc.count(), 10)):
        el = loc.nth(i)
        try:
            if not el.is_visible():
                continue
            bad = el.evaluate("e => !!e.closest('footer, [class*=newsletter i], [class*=subscribe i], [id*=newsletter i]')")
            if not bad:
                return el
        except Exception:
            pass
    return None


def click_text(scope, words, timeout=2500):
    for w in words:
        loc = scope.get_by_role("button", name=re.compile(re.escape(w), re.I))
        if loc.count() == 0:
            loc = scope.get_by_text(re.compile(rf"^\s*{re.escape(w)}\s*$", re.I))
        for i in range(min(loc.count(), 3)):
            el = loc.nth(i)
            try:
                if el.is_visible():
                    el.click(timeout=timeout)
                    return w
            except Exception:
                pass
    return None


def visible(page, selector):
    loc = page.locator(selector)
    return any(loc.nth(i).is_visible() for i in range(min(loc.count(), 5)))


# ---------- basket discovery (Linnateater -> Piletilevi) ----------
WATCH_WORDS = ["agamemnon", "krum", "uskuja", "christians"]
EXACT_WORDS = ["öö"]
BUY_WORDS = ["Osta pilet", "Osta piletid", "Osta", "Vali piletid", "Vali kohad", "Parimad kohad", "Vali parimad kohad",
             "Best available", "Buy tickets", "Jätka", "Edasi", "Continue"]
BASKET_WORDS = ["Lisa ostukorvi", "Ostukorvi lisamine", "Lisa piletid ostukorvi", "Edasi", "Lisa korvi", "Ostukorvi", "Add to cart", "Add to basket"]


def page_facts(pg, log, label):
    """Inputs, buttons and iframes on the page, skipping header/nav (no personal data)."""
    try:
        log.append(f"\n## {label}\nurl: {pg.url.split('?')[0]}\ntitle: {safe(pg.title())}")
        for f in pg.frames[1:14]:
            log.append(f"iframe: {f.url.split('?')[0][:100]}")
        for el in pg.locator("main input:visible, form input:visible, select:visible").all()[:15]:
            log.append(f"input type={el.get_attribute('type')} name={el.get_attribute('name')} "
                       f"placeholder={safe(el.get_attribute('placeholder'))}")
        texts = []
        for el in pg.locator("button:visible, a:visible, [role=button]:visible").all()[:120]:
            try:
                if el.evaluate("e => !!e.closest('header, nav, footer')"):
                    continue
                t = safe(el.inner_text(timeout=500)) or safe(el.get_attribute("aria-label"))
                if t and t not in texts:
                    texts.append(t)
            except Exception:
                pass
        log.append("clickables: " + " | ".join(texts[:50]))
        seats = pg.locator("[class*=seat i]:visible, svg circle").count()
        log.append(f"seat-like elements: {seats}")
    except Exception as e:
        log.append(f"facts error: {type(e).__name__}")


def pick_linnateater(ctx, log):
    """Find one Linnateater session with a real ticket link. Waits for the schedule to load."""
    pg = ctx.new_page()
    pg.goto("https://linnateater.ee/en/schedule/", wait_until="domcontentloaded", timeout=45000)
    time.sleep(3)
    click_text(pg, COOKIE_WORDS)
    try:
        pg.wait_for_function(
            "() => [...document.querySelectorAll('a.schedule__session-button')]"
            ".some(a => a.href && !a.getAttribute('href').startsWith('#'))", timeout=25000)
    except Exception:
        pass
    sessions = pg.locator(".schedule__session-content")
    n = sessions.count()
    log.append(f"\n## linnateater schedule\ntitle: {safe(pg.title())}\nsessions on page: {n}")
    pick, fallback, real = None, None, 0
    for i in range(min(n, 300)):
        s = sessions.nth(i)
        btn = s.locator("a.schedule__session-button")
        if btn.count() == 0:
            continue
        href = btn.first.get_attribute("href") or ""
        if href.startswith("#") or "is-disabled" in (btn.first.get_attribute("class") or ""):
            continue
        real += 1
        try:
            title = safe(s.locator("[class*=session-title]").first.inner_text(timeout=1000)).lower()
        except Exception:
            title = "?"
        if any(w in title for w in WATCH_WORDS) or title in EXACT_WORDS:
            pick = pick or (title, href)
        fallback = fallback or (title, href)
    log.append(f"sessions with a ticket link: {real}")
    for i in range(min(n, 3)):
        try:
            bt = sessions.nth(i).locator("a.schedule__session-button, .schedule__session-button").first
            log.append(f"sample button: class={bt.get_attribute('class')} href={(bt.get_attribute('href') or '')[:60]} text={safe(bt.inner_text(timeout=800))}")
        except Exception:
            pass
    return pick or fallback


def pick_piletilevi(ctx, log):
    """Fallback for the test: any event on the Piletilevi front page (same basket as Linnateater)."""
    pg = ctx.new_page()
    pg.goto("https://www.piletilevi.ee/", wait_until="domcontentloaded", timeout=45000)
    time.sleep(6)
    click_text(pg, COOKIE_WORDS)
    links = pg.locator("main a[href]:visible, a[href]:visible")
    seen, single = [], None
    for i in range(min(links.count(), 200)):
        el = links.nth(i)
        try:
            if el.evaluate("e => !!e.closest('header, nav, footer')"):
                continue
            href = el.get_attribute("href") or ""
        except Exception:
            continue
        if not href or href.startswith("#") or href in ("/",) or "javascript" in href:
            continue
        full = href if href.startswith("http") else "https://www.piletilevi.ee" + href
        if "piletilevi.ee" not in full or any(x in full for x in ("kinkepilet", "konto", "info", "kkk", "kontakt")):
            continue
        t = safe(el.inner_text(timeout=800))[:60]
        seen.append(f"{t} -> {full.split('?')[0][:90]}")
        if len(seen) == 1:
            first = (t.lower() or "piletilevi event", full)
        if "/piletid/" in full and not single:
            single = (t.lower() or "piletilevi event", full)
        if len(seen) >= 30 and single:
            break
    log.append("\n## piletilevi front page links\n" + "\n".join(seen[:10]))
    return single or (first if seen else None)


def set_two(buy, log):
    """Try to set the ticket count to 2 (select box, number box or a plus button)."""
    try:
        sel = buy.locator("select:visible")
        if sel.count():
            sel.first.select_option("2")
            return "select=2"
    except Exception:
        pass
    try:
        num = buy.locator("input[type=number]:visible")
        if num.count():
            num.first.fill("2")
            return "number=2"
    except Exception:
        pass
    try:
        plus = buy.locator("button:visible").filter(has_text=re.compile(r"^\s*\+\s*$"))
        if plus.count():
            plus.first.click()
            time.sleep(1)
            plus.first.click()
            return "plus x2"
    except Exception:
        pass
    return "no count control found"


def seat_facts(pg, log, label):
    """Count seat-map shapes and list buttons, to learn the seat picker."""
    try:
        counts = pg.evaluate("""() => {
          const q = s => document.querySelectorAll(s).length;
          const cls = {};
          document.querySelectorAll('svg *[class], canvas, [data-seat], [data-seat-id], [class*=seat i]').forEach(e => {
            const c = (e.getAttribute('class') || e.tagName).toString().split(' ')[0];
            cls[c] = (cls[c] || 0) + 1; });
          return {svg: q('svg'), circle: q('svg circle'), rect: q('svg rect'), path: q('svg path'),
                  canvas: q('canvas'), dataSeat: q('[data-seat],[data-seat-id]'),
                  classes: Object.entries(cls).sort((a,b)=>b[1]-a[1]).slice(0,12)};
        }""")
        log.append(f"\n## {label}\nurl: {pg.url.split('?')[0]}\nshapes: {counts}")
        btns = []
        for el in pg.locator("button:visible, [role=button]:visible").all()[:60]:
            try:
                t = safe(el.inner_text(timeout=400)) or safe(el.get_attribute("aria-label"))
                if t and t not in btns:
                    btns.append(t[:40])
            except Exception:
                pass
        log.append("buttons: " + " | ".join(btns[:40]))
    except Exception as e:
        log.append(f"seat facts error: {type(e).__name__}")


def sum_value(pg):
    """Euro total shown on the Summa button, or 0 when nothing is chosen."""
    try:
        loc = pg.locator("button:visible, [role=button]:visible").filter(has_text=re.compile(r"Summa", re.I))
        if loc.count() == 0:
            return 0.0
        m = re.search(r"(\d+[.,]\d{2})", loc.first.inner_text(timeout=800))
        return float(m.group(1).replace(",", ".")) if m else 0.0
    except Exception:
        return 0.0


def pick_two_seats(pg, log):
    """Click seats one by one and keep only clicks that raise the total, until 2 are chosen."""
    seats = pg.locator("svg circle.place[data-seat-status='0']")
    if seats.count() == 0:
        seats = pg.locator("[data-seat], [data-seat-id], svg circle.place")
    n = seats.count()
    try:
        sample = pg.evaluate("""() => [...document.querySelectorAll('[data-seat],[data-seat-id],svg circle.place')]
            .slice(0, 400).map(e => [...e.attributes].filter(a => !['cx','cy','r','d','transform','id'].includes(a.name))
            .map(a => a.name + '=' + String(a.value).slice(0, 20)).join(' '))
            .reduce((m, k) => (m[k] = (m[k] || 0) + 1, m), {})""")
        top = sorted(sample.items(), key=lambda x: -x[1])[:8]
        log.append("seat attribute patterns: " + " || ".join(f"{k} x{v}" for k, v in top))
    except Exception as e:
        log.append(f"seat sample error: {type(e).__name__}")
    chosen, tried, total = 0, 0, sum_value(pg)
    order = list(range(n))
    # start from the middle of the list, where free seats are more likely than in the front rows
    order = order[n // 2:] + order[:n // 2]
    for i in order:
        if chosen >= 2 or tried >= 80:
            break
        tried += 1
        try:
            seats.nth(i).click(timeout=1500, force=True)
        except Exception:
            continue
        time.sleep(1.2)
        new = sum_value(pg)
        if new > total + 0.001:
            chosen += 1
            total = new
        elif new < total - 0.001:
            # that click removed a seat we had chosen; put it back
            try:
                seats.nth(i).click(timeout=1500, force=True)
                time.sleep(1)
                total = sum_value(pg)
            except Exception:
                pass
    log.append(f"seats chosen: {chosen} after {tried} clicks, total now {total}")
    return chosen


def seatmap_steps(buy, log):
    """Pick a sector with plenty of seats, then try to pick 2 seats."""
    sec = buy.get_by_text(re.compile(r"^\s*(Sektor|PARTER|Parter|Rõdu|RÕDU|Saal|SAAL)\b.*20\+\s*$")).locator("visible=true")
    if sec.count() == 0:
        sec = buy.get_by_text(re.compile(r"^\s*(Sektor|PARTER|Rõdu|Saal)\b", re.I)).locator("visible=true")
    log.append(f"sector options: {sec.count()}")
    if sec.count():
        try:
            sec.first.click(timeout=5000)
            log.append(f"sector clicked: {safe(sec.first.inner_text(timeout=800))[:50]}")
        except Exception as e:
            log.append(f"sector click failed: {type(e).__name__}")
        time.sleep(6)
    seat_facts(buy, log, "after sector")
    hit = click_text(buy, ["Parimad kohad", "Vali parimad kohad", "Best available", "Automaatne valik"])
    log.append(f"best-available button: {hit}")
    if not hit:
        pick_two_seats(buy, log)
    time.sleep(3)
    seat_facts(buy, log, "after seat choice")


def basket_discovery(ctx, log):
    """Pick one Linnateater show with tickets and try to put 2 tickets in the basket."""
    chosen = pick_linnateater(ctx, log) or pick_piletilevi(ctx, log)
    if not chosen:
        log.append("\nbasket: no Linnateater show with tickets found (schedule and Piletilevi front page)")
        return "no show with tickets found"
    title, href = chosen
    log.append(f"\nbasket: chosen show '{title}'")
    buy = ctx.new_page()
    buy.goto(href, wait_until="domcontentloaded", timeout=45000)
    time.sleep(6)
    click_text(buy, COOKIE_WORDS)
    page_facts(buy, log, "buy page")
    if "/series/" in buy.url:
        try:
            d = buy.get_by_text(re.compile(r"\d{2}\.\d{2}\.\d{4}\s*•")).locator("visible=true").first
            d.click(timeout=5000)
            log.append("series page: opened first date")
            time.sleep(6)
            page_facts(buy, log, "after choosing date")
        except Exception as e:
            log.append(f"series page: could not open a date ({type(e).__name__})")
    for step in range(4):
        if "/seatmap" in buy.url:
            log.append("seat map reached")
            break
        hit = click_text(buy, BUY_WORDS)
        if not hit:
            for fr in buy.frames[1:]:
                if "piletilevi" in fr.url or "pilet" in fr.url:
                    hit = click_text(fr, BUY_WORDS)
                    if hit:
                        hit = f"{hit} (in frame {fr.url.split('?')[0][:60]})"
                        break
        log.append(f"step {step + 1} clicked: {hit}")
        if not hit:
            break
        time.sleep(5)
        page_facts(buy, log, f"after step {step + 1}")
    if "/seatmap" in buy.url:
        seatmap_steps(buy, log)
    log.append(f"ticket count: {set_two(buy, log)}")
    time.sleep(2)
    added = None
    summa = buy.locator("button:visible, [role=button]:visible").filter(has_text=re.compile(r"Summa", re.I))
    if summa.count():
        try:
            summa.first.click(timeout=5000)
            added = "Summa button"
        except Exception as e:
            log.append(f"Summa click failed: {type(e).__name__}")
    if added:
        time.sleep(3)
        page_facts(buy, log, "after Summa")
        final = click_text(buy, ["Lisa ostukorvi"])
        log.append(f"Lisa ostukorvi clicked: {final}")
        if final:
            added = "Summa + Lisa ostukorvi"
        else:
            added = None
    added = added or click_text(buy, BASKET_WORDS)
    if not added:
        for fr in buy.frames[1:]:
            if "pilet" in fr.url:
                added = click_text(fr, BASKET_WORDS)
                if added:
                    break
    log.append(f"basket button clicked: {added}")
    time.sleep(6)
    page_facts(buy, log, "after basket click")
    try:
        txt = buy.locator("body").inner_text(timeout=3000)
        m = re.search(r"(ostukorv[^\n]{0,60}|broneering[^\n]{0,60}|\d{1,2}:\d{2}\s*min[^\n]{0,30})", txt, re.I)
        log.append(f"basket hint on page: {safe(m.group(1)) if m else None}")
    except Exception:
        pass
    if not added:
        return f"reached '{title}' but no basket button found"
    return f"2 seats added to basket for '{title}' - please check your Piletilevi basket"


def login(p, site, home, user, pw, log):
    b = p.chromium.launch()
    ctx = b.new_context(user_agent=UA, viewport={"width": 390, "height": 844}, locale="et-EE")
    page = ctx.new_page()
    try:
        page.goto(home, wait_until="domcontentloaded", timeout=45000)
        time.sleep(3)
        log.append(f"cookie banner: {click_text(page, COOKIE_WORDS)}")
        snapshot(page, log, "home")

        try:
            page.locator("#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll").click(timeout=3000)
            log.append("cookiebot accepted")
        except Exception:
            pass
        time.sleep(1)
        pw_sel = "input[type=password], input[name=password], input[placeholder*=Parool i], input[placeholder*=Password i]"
        items = header_items(page)
        log.append("\n## header items\n" + "\n".join(d for _, d in items[:40]))
        hit = None
        for el, desc in items:
            if OPENER_RE.search(desc):
                try:
                    el.click(timeout=3000)
                    hit = desc
                    break
                except Exception:
                    pass
        if not hit:
            hit = click_text(page, LOGIN_WORDS)
        log.append(f"login opener: {hit}")
        time.sleep(3)
        snapshot(page, log, "after opening login")

        if not login_email(page) and not visible(page, pw_sel):
            log.append(f"step button: {click_text(page, STEP_WORDS)}")
            time.sleep(2)
            snapshot(page, log, "after step button")

        email = None
        if visible(page, pw_sel):
            # Use the email box in the same form as the password box, not the newsletter one.
            pwb = page.locator(pw_sel).locator("visible=true").first
            for anc in ("xpath=ancestor::form[1]", "xpath=ancestor::div[.//input[@type='email' or contains(@name,'mail')]][1]"):
                try:
                    scope = pwb.locator(anc)
                    if scope.count():
                        cand = scope.locator(EMAIL_SEL).locator("visible=true")
                        if cand.count():
                            email = cand.first
                            log.append(f"email box taken from the login form ({anc.split('::')[1][:4]})")
                            break
                except Exception:
                    pass
        email = email or login_email(page)
        if not email:
            return "no login email field found (newsletter box ignored)"
        email.fill(user)
        if not visible(page, pw_sel):
            log.append("password box not visible yet, pressing Enter after email")
            email.press("Enter")
            time.sleep(3)
            log.append(f"after email, step: {click_text(page, STEP_WORDS)}")
            time.sleep(3)
            snapshot(page, log, "after email step")
        if not visible(page, pw_sel):
            return "no password field after email (site may offer only Smart-ID or code login)"
        box = page.locator(pw_sel).locator("visible=true").first
        box.fill(pw)
        log.append("password filled")
        box.press("Enter")
        time.sleep(6)

        # After login: record only yes/no facts, never page content.
        still_pw = visible(page, pw_sel)
        out = any(page.get_by_text(re.compile(re.escape(w), re.I)).count() for w in LOGGED_IN_WORDS)
        err = page.get_by_text(re.compile(r"\bvale\b|vale parool|vale e-post|incorrect|invalid|ebaõnnestus|wrong|vigane", re.I)).count() > 0
        log.append(f"\n## after submit\nurl: {page.url.split('?')[0]}\npassword field still visible: {still_pw}\n"
                   f"logout text found: {out}\nerror text found: {err}")
        if err:
            return "site shows an error (check email/password in the secrets)"
        if out or not still_pw:
            if site == "piletilevi":
                try:
                    return "OK. " + basket_discovery(ctx, log)
                except Exception as e:
                    return f"OK, basket step failed: {type(e).__name__}: {str(e)[:100]}"
            return "OK"
        return "unclear, password form still showing"
    except Exception as e:
        return f"error: {type(e).__name__}: {str(e)[:120]}"
    finally:
        b.close()


def main():
    results = []
    with sync_playwright() as p:
        for site, home, uk, pk in SITES:
            user, pw = os.environ.get(uk), os.environ.get(pk)
            log = [f"# {site} login test"]
            if not (user and pw):
                res = f"secret {uk} or {pk} missing"
            else:
                try:
                    res = login(p, site, home, user, pw, log)
                except Exception as e:
                    res = f"crash: {type(e).__name__}: {str(e)[:120]}"
            log.append(f"\nRESULT: {res}")
            commit(f"calibration/login-{site}.txt", "\n".join(log))
            print("\n".join(log))
            results.append(f"{site}: {res}")
            time.sleep(5)
    tg("Ticket watcher login test\n" + "\n".join(results))


if __name__ == "__main__":
    main()
