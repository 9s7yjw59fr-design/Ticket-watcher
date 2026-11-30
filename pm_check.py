"""Piletimaailm free-seat check through the IPRoyal proxy (used for Draamateater dates).

free_seats(buy_url) -> list of {"area": str, "free": int}, or None if the page could not be read.
Opens the date's seat-choice page (no login needed), reads "Vabu kohti" per area. Nothing is
held or bought. Images, fonts, styles and trackers are blocked so one check uses very little data.
"""
import os, random, re, string, time

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36")
HEAVY_HOSTS = ("googletagmanager", "google-analytics", "analytics.google", "doubleclick", "facebook",
               "fbcdn", "cloudflareinsights", "maps.google", "maps.googleapis", "gstatic", "hotjar",
               "youtube", "vimeo")
BLOCK_WORDS = ("Attention Required", "Just a moment", "Sorry, you have been blocked", "Verify you are human")


def _lean(route):
    r = route.request
    if r.resource_type in ("image", "media", "font", "stylesheet") or any(h in r.url for h in HEAVY_HOSTS):
        return route.abort()
    return route.continue_()


def _proxy():
    server, user, pw = (os.environ.get(k) for k in ("PROXY_SERVER", "PROXY_USER", "PROXY_PASS"))
    if not (server and user and pw):
        return None
    sid = "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(8))
    if "_session-" in pw:
        pw = re.sub(r"_session-[^_]+", f"_session-{sid}", pw)
    return {"server": server, "username": user, "password": pw}


def _read(p, buy_url, proxy):
    b = p.chromium.launch(headless=False, proxy=proxy,
                          args=["--headless=new", "--disable-blink-features=AutomationControlled"])
    try:
        ctx = b.new_context(user_agent=UA, locale="et-EE", timezone_id="Europe/Tallinn",
                            viewport={"width": 1280, "height": 900})
        ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
        ctx.route("**/*", _lean)
        page = ctx.new_page()
        page.goto(buy_url, wait_until="domcontentloaded", timeout=60000)
        for _ in range(6):
            body = page.content()
            if "screens_list" in body or not any(w in body for w in BLOCK_WORDS):
                break
            time.sleep(5)
        body = page.content()
        areas = []
        for li in re.findall(r'<li[^>]*data-screen="\d+"[^>]*>(.*?)</li>', body, flags=re.S):
            name = re.search(r"<h2[^>]*>\s*([^<]+?)\s*</h2>", li)
            free = re.search(r"(?:Vabu kohti|Available seats):\s*(?:<[^>]+>\s*)*(\d+)", li)
            if name and free:
                areas.append({"area": name.group(1).strip(), "free": int(free.group(1))})
        if not areas and any(w in body for w in BLOCK_WORDS):
            raise RuntimeError("blocked by Cloudflare")
        return areas
    finally:
        b.close()


def free_seats(buy_url):
    proxy = _proxy()
    if not proxy or "piletimaailm" not in (buy_url or ""):
        return None
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        for attempt in range(3):
            try:
                return _read(p, buy_url, _proxy())
            except Exception as e:
                print(f"seat check attempt {attempt + 1} failed: {type(e).__name__}: {str(e)[:120]}")
                time.sleep(2)
    return None
