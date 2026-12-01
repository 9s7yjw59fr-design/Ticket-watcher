"""Put 2 regular tickets in the Fienta basket (Linnateater sells on Fienta from 7 Dec 2026).

Logs in with the FIENTA_USER / FIENTA_PASS secrets, opens the event, picks the regular
(full price) ticket type - never youth, student, senior or child tickets - sets 2,
chooses seats if there is a seat map, and stops before payment. It never pays.

add_to_basket(url, n) -> (ok, note, shots) where shots is a list of (name, png_bytes)
so the run can save what each step looked like.
"""
import os, re, time
from playwright.sync_api import sync_playwright

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")
COOKIE_WORDS = ["Luba kõik", "Nõustun", "Nõustu", "Accept all", "Accept", "Allow all", "OK"]
LOGIN_WORDS = ["Logi sisse", "Sisene", "Log in", "Login", "Sign in"]
# Ticket types to skip: discounted or age-limited
NOT_REGULAR = re.compile(r"noor|youth|õpila|üliõpila|student|pension|senior|laps|lapse|child|kids|"
                         r"soodus|discount|reduced|erivaja|puue|disab|grupp|group|kink|gift", re.I)
NEXT_WORDS = ["Vali kohad", "Vali istekohad", "Choose seats", "Select seats", "Edasi", "Jätka",
              "Continue", "Next", "Lisa ostukorvi", "Add to cart", "Osta", "Buy", "Checkout", "Kassasse"]
OPEN_WORDS = ["Osta pilet", "Osta piletid", "Vali piletid", "Osta", "Buy tickets", "Buy ticket",
              "Get tickets", "Tickets", "Piletid"]
PAY_RE = re.compile(r"maksa|pay now|makse|payment|kaardimakse|pangalink", re.I)


def _click(scope, words, timeout=2500):
    for w in words:
        loc = scope.get_by_role("button", name=re.compile(re.escape(w), re.I))
        if loc.count() == 0:
            loc = scope.get_by_role("link", name=re.compile(rf"^\s*{re.escape(w)}\s*$", re.I))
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


def _shot(page, shots, name):
    try:
        shots.append((name, page.screenshot(full_page=True)))
    except Exception:
        pass


def _cookies(page):
    _click(page, COOKIE_WORDS, 1500)


def _login(page, user, pw, shots):
    for url in ("https://fienta.com/et/login", "https://fienta.com/login"):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            break
        except Exception:
            continue
    time.sleep(3)
    _cookies(page)
    pw_sel = "input[type=password]"
    if not page.locator(pw_sel).locator("visible=true").count():
        _click(page, LOGIN_WORDS)
        time.sleep(3)
    email = page.locator("input[type=email], input[name*=mail i], input[autocomplete=username]").locator("visible=true")
    if email.count():
        email.first.fill(user)
    if not page.locator(pw_sel).locator("visible=true").count():
        # some sites ask for the email first, then the password
        _click(page, ["Jätka", "Continue", "Edasi", "Next"])
        time.sleep(3)
    pwb = page.locator(pw_sel).locator("visible=true")
    if not (email.count() and pwb.count()):
        _shot(page, shots, "01-login-page")
        return False, "login form not found (Fienta may use a code by email)"
    pwb.first.fill(pw)
    pwb.first.press("Enter")
    time.sleep(6)
    _shot(page, shots, "01-after-login")
    if page.locator(pw_sel).locator("visible=true").count():
        return False, "Fienta login was not accepted"
    return True, ""


def _set_regular_two(page, n):
    """Find the ticket-type rows, pick the regular one and press + until it shows n.
    Returns the ticket type name, or None."""
    rows = page.locator("tr, li, [class*=ticket i], [class*=row i]").filter(
        has=page.locator("button, select, input[type=number]"))
    best = None
    for i in range(min(rows.count(), 40)):
        r = rows.nth(i)
        try:
            txt = r.inner_text(timeout=1000).strip()
        except Exception:
            continue
        if not txt or len(txt) > 300 or not re.search(r"\d", txt) or NOT_REGULAR.search(txt):
            continue
        if not re.search(r"€|eur", txt, re.I):
            continue
        best = (r, txt.split("\n")[0][:60])
        break
    if not best:
        return None
    r, name = best
    sel = r.locator("select")
    if sel.count():
        try:
            sel.first.select_option(str(n))
            return name
        except Exception:
            pass
    num = r.locator("input[type=number]")
    if num.count():
        try:
            num.first.fill(str(n))
            return name
        except Exception:
            pass
    plus = r.locator("button").filter(has_text=re.compile(r"^\s*\+\s*$"))
    if not plus.count():
        plus = r.locator("button[aria-label*=lisa i], button[aria-label*=add i], button[aria-label*=increase i], "
                         "button[aria-label*=plus i]")
    if not plus.count():
        plus = r.locator("button").last
    for _ in range(n):
        try:
            plus.first.click(timeout=2000)
            time.sleep(0.6)
        except Exception:
            return None
    return name


def _pick_seats(page, n):
    """Click n free seats on a seat map, if there is one. Returns seats clicked (0 = no map)."""
    cand = page.locator("[class*=seat i][class*=avail i], [class*=seat i][class*=free i], "
                        "[data-status=available], [data-available=true], svg circle[class*=avail i], "
                        "svg [class*=seat i]:not([class*=taken i]):not([class*=sold i]):not([class*=reserved i])")
    total = cand.count()
    if total < n:
        return 0
    picked = 0
    start = total // 2            # middle of the hall rather than the edges
    for i in list(range(start, total)) + list(range(0, start)):
        try:
            cand.nth(i).click(timeout=1500, force=True)
            picked += 1
            time.sleep(0.8)
        except Exception:
            continue
        if picked >= n:
            break
    return picked


def add_to_basket(url, tickets=2):
    shots = []
    user, pw = os.environ.get("FIENTA_USER"), os.environ.get("FIENTA_PASS")
    if not (user and pw):
        return False, "Fienta login secrets missing", shots
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(user_agent=UA, viewport={"width": 390, "height": 844}, locale="et-EE")
        try:
            page = ctx.new_page()
            ok, why = _login(page, user, pw, shots)
            if not ok:
                return False, why, shots
            buy = ctx.new_page()
            buy.goto(url, wait_until="domcontentloaded", timeout=45000)
            time.sleep(4)
            _cookies(buy)
            # Linnateater's own page: follow its buy button to Fienta
            if "fienta" not in buy.url:
                try:
                    with ctx.expect_page(timeout=8000) as newp:
                        _click(buy, ["Osta pilet", "Buy ticket", "Osta", "Buy"])
                    buy = newp.value
                except Exception:
                    pass
                buy.wait_for_load_state("domcontentloaded")
                time.sleep(4)
                _cookies(buy)
            _shot(buy, shots, "02-event")
            name = _set_regular_two(buy, tickets)
            if not name:
                # ticket types often sit behind a buy button ("Osta pilet")
                if _click(buy, OPEN_WORDS):
                    time.sleep(4)
                    _shot(buy, shots, "02b-after-open")
                    name = _set_regular_two(buy, tickets)
            if not name:
                return False, "could not find the regular ticket type", shots
            _shot(buy, shots, "03-tickets-set")
            seats = 0
            for step in range(5):
                if PAY_RE.search(buy.url) or buy.locator("text=/pangalink|kaardimakse|card payment/i").count():
                    break
                if not seats:
                    seats = _pick_seats(buy, tickets)
                if not _click(buy, NEXT_WORDS):
                    break
                time.sleep(4)
                _shot(buy, shots, f"04-step{step + 1}")
            _shot(buy, shots, "05-final")
            body = buy.inner_text("body")[:4000]
            if re.search(r"ostukorv|cart|basket|tellimus|order|kokku|total", body, re.I) and \
                    not re.search(r"välja müüdud|sold out|pole saadaval", body, re.I):
                return True, f"{tickets} {name} tickets in the Fienta basket", shots
            return False, "tickets chosen but the basket step was not confirmed", shots
        except Exception as e:
            return False, f"basket error: {type(e).__name__}", shots
        finally:
            b.close()
