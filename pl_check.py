"""Piletilevi free-seat check (used for Linnateater dates before any alert is sent).

free_seats(url) -> int, or None if the page could not be read.
  n > 0  free seats counted on the seat map
  0      sold out (no free seat, or the shop says so)
  -1     tickets can be added but the shop has no seat map to count (free seating)
Opens the date's page in a browser, follows the buy button to the seat map and counts the
free seats. Nothing is held or bought. Tries without logging in first, then once logged in.
"""
import os, re, time
from playwright.sync_api import sync_playwright

from login_test import UA, COOKIE_WORDS, BUY_WORDS, click_text, visible

SOLD_WORDS = ("Välja müüdud", "Välja müüdud!", "Müüdud välja", "Piletid on otsas", "Pileteid ei ole",
              "Pileteid pole", "Müük on lõppenud", "Sold out", "No tickets available")
PW_SEL = "input[type=password]"
FREE_JS = "() => document.querySelectorAll(\"svg circle.place[data-seat-status='0']\").length"
ALL_JS = "() => document.querySelectorAll('svg circle.place').length"


def _sold_text(pg):
    try:
        body = pg.inner_text("body", timeout=3000)
    except Exception:
        return False
    return any(w.lower() in body.lower() for w in SOLD_WORDS)


def _read(ctx, url):
    pg = ctx.new_page()
    pg.goto(url, wait_until="domcontentloaded", timeout=45000)
    time.sleep(5)
    click_text(pg, COOKIE_WORDS)
    if "piletilevi" not in pg.url:
        try:
            with ctx.expect_page(timeout=8000) as newp:
                click_text(pg, ["Osta pilet", "Buy ticket", "Osta"])
            pg = newp.value
            pg.wait_for_load_state("domcontentloaded")
            time.sleep(5)
            click_text(pg, COOKIE_WORDS)
        except Exception:
            pass
    for _ in range(4):
        if "/seatmap" in pg.url or visible(pg, PW_SEL):
            break
        if not click_text(pg, BUY_WORDS):
            break
        time.sleep(5)
    if "/seatmap" in pg.url:
        for _ in range(10):
            if pg.evaluate(ALL_JS):
                break
            time.sleep(1)
        total, free = pg.evaluate(ALL_JS), pg.evaluate(FREE_JS)
        print(f"Piletilevi seat map: {free} free of {total}")
        return free if total else None
    if visible(pg, PW_SEL):
        return None                      # wants a login: the caller retries logged in
    if _has_basket_button(pg) and not _sold_text(pg):
        return -1
    if _sold_text(pg):
        return 0
    return None


def _has_basket_button(pg):
    try:
        return pg.get_by_role("button", name=re.compile("Lisa ostukorvi", re.I)).count() > 0
    except Exception:
        return False


def free_seats(url):
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            ctx = b.new_context(user_agent=UA, viewport={"width": 390, "height": 844}, locale="et-EE")
            try:
                n = _read(ctx, url)
            except Exception as e:
                print(f"Piletilevi check error: {type(e).__name__}")
                n = None
            if n is not None:
                return n
            user, pw = os.environ.get("PILETILEVI_USER"), os.environ.get("PILETILEVI_PASS")
            if not (user and pw):
                return None
            from basket import _login
            ctx2 = b.new_context(user_agent=UA, viewport={"width": 390, "height": 844}, locale="et-EE")
            if not _login(ctx2.new_page(), user, pw):
                print("Piletilevi check: could not log in")
                return None
            try:
                return _read(ctx2, url)
            except Exception as e:
                print(f"Piletilevi check error (logged in): {type(e).__name__}")
                return None
        finally:
            b.close()
