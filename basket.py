"""Put 2 tickets in the Piletilevi basket for a Linnateater show.

Used by watcher.py when a watched Linnateater date opens up. Logs in with the
PILETILEVI_USER / PILETILEVI_PASS secrets, opens the show, picks 2 free seats
(side by side when possible) and presses Lisa ostukorvi. It never pays.
"""
import os, re, time
from playwright.sync_api import sync_playwright

from login_test import (UA, COOKIE_WORDS, LOGIN_WORDS, OPENER_RE, BUY_WORDS, safe, click_text,
                        header_items, login_email, visible, sum_value, pick_two_seats)

PW_SEL = "input[type=password], input[name=password], input[placeholder*=Parool i], input[placeholder*=Password i]"


def _login(page, user, pw):
    page.goto("https://www.piletilevi.ee/", wait_until="domcontentloaded", timeout=45000)
    time.sleep(3)
    click_text(page, COOKIE_WORDS)
    try:
        page.locator("#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll").click(timeout=2000)
    except Exception:
        pass
    opened = False
    for el, desc in header_items(page):
        if OPENER_RE.search(desc):
            try:
                el.click(timeout=3000)
                opened = True
                break
            except Exception:
                pass
    if not opened:
        click_text(page, LOGIN_WORDS)
    time.sleep(3)
    if not visible(page, PW_SEL):
        return False
    pwb = page.locator(PW_SEL).locator("visible=true").first
    email = None
    try:
        form = pwb.locator("xpath=ancestor::form[1]")
        cand = form.locator("input[type=email], input[name*=mail i]").locator("visible=true")
        if cand.count():
            email = cand.first
    except Exception:
        pass
    email = email or login_email(page)
    if not email:
        return False
    email.fill(user)
    pwb.fill(pw)
    pwb.press("Enter")
    time.sleep(6)
    return not visible(page, PW_SEL)


def _pick_pair(pg, n):
    """Choose n free seats next to each other (consecutive seat ids in one row). Returns seats chosen."""
    try:
        seats = pg.evaluate("""() => [...document.querySelectorAll("svg circle.place[data-seat-status='0']")]
            .map(e => [parseInt(e.getAttribute('data-seat-id')), Math.round(parseFloat(e.getAttribute('cy') || 0))])
            .filter(x => x[0]).sort((a, b) => a[0] - b[0])""")
    except Exception:
        seats = []
    for i in range(len(seats) - n + 1):
        grp = seats[i:i + n]
        block = [g[0] for g in grp]
        if block[-1] - block[0] != n - 1 or len({g[1] for g in grp}) != 1:
            continue
        start = sum_value(pg)
        ok = True
        for sid in block:
            try:
                pg.locator(f"svg circle.place[data-seat-id='{sid}']").click(timeout=2000, force=True)
                time.sleep(1.2)
            except Exception:
                ok = False
                break
        if ok and sum_value(pg) > start:
            return n
        # undo whatever got selected and try the next pair
        for sid in block:
            try:
                el = pg.locator(f"svg circle.place[data-seat-id='{sid}']")
                if el.get_attribute("data-seat-status") != "0":
                    el.click(timeout=1500, force=True)
                    time.sleep(0.8)
            except Exception:
                pass
    return 0


def add_to_basket(url, tickets=2):
    """Returns (True, note) when the tickets are in the basket, else (False, reason)."""
    user, pw = os.environ.get("PILETILEVI_USER"), os.environ.get("PILETILEVI_PASS")
    if not (user and pw):
        return False, "Piletilevi login secrets missing"
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(user_agent=UA, viewport={"width": 390, "height": 844}, locale="et-EE")
        try:
            page = ctx.new_page()
            if not _login(page, user, pw):
                return False, "could not log in to Piletilevi"
            buy = ctx.new_page()
            buy.goto(url, wait_until="domcontentloaded", timeout=45000)
            time.sleep(5)
            click_text(buy, COOKIE_WORDS)
            # Linnateater's own page: follow its buy button to Piletilevi
            if "piletilevi" not in buy.url:
                try:
                    with ctx.expect_page(timeout=8000) as newp:
                        click_text(buy, ["Osta pilet", "Buy ticket", "Osta"])
                    buy = newp.value
                except Exception:
                    pass
                buy.wait_for_load_state("domcontentloaded")
                time.sleep(5)
                click_text(buy, COOKIE_WORDS)
            for _ in range(4):
                if "/seatmap" in buy.url:
                    break
                if not click_text(buy, BUY_WORDS):
                    break
                time.sleep(5)
            if "/seatmap" in buy.url:
                time.sleep(3)
                chosen = _pick_pair(buy, tickets)
                together = chosen == tickets
                if not together:
                    chosen = pick_two_seats(buy, [])
                if chosen < tickets:
                    return False, "could not find 2 free seats"
                summa = buy.locator("button:visible, [role=button]:visible").filter(has_text=re.compile(r"Summa", re.I))
                if summa.count():
                    summa.first.click(timeout=5000)
                    time.sleep(3)
            else:
                together = None
            if not click_text(buy, ["Lisa ostukorvi"]):
                return False, "no Lisa ostukorvi button"
            time.sleep(5)
            seats = "side by side" if together else ("not side by side" if together is False else "")
            return True, f"{tickets} tickets in your Piletilevi basket {seats}".strip()
        except Exception as e:
            return False, f"basket error: {type(e).__name__}"
        finally:
            b.close()
