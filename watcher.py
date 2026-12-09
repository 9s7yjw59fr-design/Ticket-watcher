"""Theatre ticket watcher for Linnateater and Draamateater.

  python watcher.py            normal run (scheduled every 5 min)
  python watcher.py calibrate  saves page snapshots into the repo (calibration/)
  python watcher.py test       sends a test alert
  python watcher.py seats      one-off Draamateater free-seat check through the proxy
  python watcher.py fienta     one-off check: Linnateater dates read + Fienta basket test

Linnateater: when a watched date opens, 2 tickets are put in the Piletilevi basket (basket.py)
and the alert says so. Draamateater is alert-only: before alerting, the real free seats per area
are read on Piletimaailm through the proxy (pm_check.py); alerts only when 2+ seats are free.
Turn the basket off with settings: auto_basket: false in config.yaml.
"""
import base64, html, json, os, random, re, sys, time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests, yaml

TZ = ZoneInfo("Europe/Tallinn")
ROOT = Path(__file__).parent
STATE_FILE = ROOT / "state.json"
DEBUG = ROOT / "debug"
CFG = yaml.safe_load((ROOT / "config.yaml").read_text())
SET = CFG["settings"]
MODE = (sys.argv[1] if len(sys.argv) > 1 else "watch").strip().lower()
UA = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
                    "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"}

NTFY_TOPIC = os.environ.get("NTFY_TOPIC")
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
TG_CHAT = os.environ.get("TELEGRAM_CHAT_ID")

ET_DAYS = {"E": 0, "T": 1, "K": 2, "N": 3, "R": 4, "L": 5, "P": 6}
EN_DAYS = {"Mo": 0, "Tu": 1, "We": 2, "Th": 3, "Fr": 4, "Sa": 5, "Su": 6}
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


# ---------- helpers ----------

def now():
    return datetime.now(TZ)


def parse(s):
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=TZ)


def load_state():
    st = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    for k in ("sessions", "checked", "warned", "burst_done"):
        st.setdefault(k, {})
    return st


def save_state(st):
    STATE_FILE.write_text(json.dumps(st, indent=2, ensure_ascii=False))


def notify(title, text, url=None, urgent=True):
    print(f"[ALERT] {title} | {text} | {url}")
    if TG_TOKEN and TG_CHAT:
        msg = f"{title}\n{text}" + (f"\n{url}" if url else "")
        r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                          json={"chat_id": TG_CHAT, "text": msg,
                                "disable_notification": not urgent}, timeout=15)
        if not r.ok:
            print(f"Telegram error {r.status_code}: {r.text[:200]}")
    if NTFY_TOPIC:
        body = {"topic": NTFY_TOPIC, "title": title, "message": text,
                "priority": 5 if urgent else 3}
        if url:
            body["click"] = url
        requests.post("https://ntfy.sh", json=body, timeout=10)


def commit_file(repo_path, data):
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not (token and repo):
        return
    url = f"https://api.github.com/repos/{repo}/contents/{repo_path}"
    h = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    try:
        old = requests.get(url, headers=h, timeout=20)
        body = {"message": f"calibration: {repo_path}", "content": base64.b64encode(data).decode()}
        if old.status_code == 200:
            body["sha"] = old.json()["sha"]
        print(f"Committed {repo_path}: {requests.put(url, headers=h, json=body, timeout=60).status_code}")
    except Exception as e:
        print(f"Commit {repo_path} failed: {e}")


def show_date(day, month, hhmm):
    """Build the show datetime, rolling into next year when the month has passed."""
    t = now()
    year = t.year + (1 if month < t.month - 1 else 0)
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime(year, month, day, h, m, tzinfo=TZ)


def clean(s):
    return html.unescape(re.sub(r"<[^>]+>", " ", s)).replace("\xa0", " ").strip()


# ---------- page parsers: return list of sessions ----------
# session = {"title", "when" (datetime), "available" (bool), "link"}

def parse_linnateater(page, base_url):
    """Each date is <div class="schedule__session" data-status=".." data-start="unix time">.
    Status: regular_presale = on sale, future_sale = not on sale yet, sold_out."""
    out = []
    heads = list(re.finditer(r'<div class="schedule__session"([^>]*)>', page))
    for i, h in enumerate(heads):
        attrs = h.group(1)
        b = page[h.end():heads[i + 1].start() if i + 1 < len(heads) else len(page)]
        status = (re.search(r'data-status="([^"]*)"', attrs) or [None, ""])[1]
        start = re.search(r'data-start="(\d+)"', attrs)
        t = re.search(r'schedule__session-title[^>]*>\s*([^<]+?)\s*<', b)
        if not (start and t) or clean(t.group(1)) in ("", "-"):
            continue
        a = re.search(r'<a[^>]*schedule__session-button[^>]*>', b)
        href = re.search(r'href="([^"]*)"', a.group(0)) if a else None
        link = html.unescape(href.group(1)) if href else ""
        if not link.startswith("http"):
            # Fienta dates carry the event link on the date itself (data-url)
            du = re.search(r'data-url="([^"]*)"', attrs)
            link = html.unescape(du.group(1)) if du else ""
        disabled = "is-disabled" in (a.group(0) if a else "")
        if status:
            on_sale = status not in ("sold_out", "future_sale", "cancelled", "canceled") and not disabled
        else:
            on_sale = link.startswith("http") and not disabled
        when = datetime.fromtimestamp(int(start.group(1)), TZ)
        sale = None
        m = re.search(r"Müük algab\s*(\d{1,2})\.(\d{1,2})\.?\s*(?:kl\.?|kell)?\s*(\d{1,2})[:.](\d{2})", b, re.I)
        if m:
            try:
                sale = datetime(when.year, int(m.group(2)), int(m.group(1)), int(m.group(3)),
                                int(m.group(4)), tzinfo=TZ)
                if sale > when:
                    sale = sale.replace(year=when.year - 1)
            except ValueError:
                sale = None
        out.append({"title": clean(t.group(1)),
                    "when": when,
                    "available": on_sale,
                    "status": status,
                    "sale_opens": sale,
                    "link": link if link.startswith("http") else base_url})
    return out


def parse_draamateater(page, base_url):
    out = []
    title = re.search(r"<title>([^<]+?)\s*-\s*Draamateater", page)
    for row in re.findall(r"<tr>(.*?)</tr>", page, flags=re.S):
        d = re.search(r"performances-table__date--short[^>]*>\s*<span>\w+&nbsp;</span>\s*(\d{1,2})\.(\d{1,2})", row)
        tm = re.search(r"cell--time\">\s*(\d{1,2}:\d{2})", row)
        if not (d and tm):
            continue
        actions = row.split("cell--actions", 1)[-1]
        buy = re.search(r'href="([^"]+)"', actions)
        out.append({"title": clean(title.group(1)) if title else "",
                    "when": show_date(int(d.group(1)), int(d.group(2)), tm.group(1)),
                    "available": bool(buy) and "Sold out" not in actions,
                    "link": html.unescape(buy.group(1)) if buy else base_url})
    return out


PARSERS = {"linnateater": parse_linnateater, "draamateater": parse_draamateater}
_cache = {}


LAST_SHOT = None


def fetch_rendered(url):
    """Linnateater fills its schedule in with JavaScript, so open it in a real browser."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(user_agent=UA["User-Agent"], viewport={"width": 1280, "height": 900})
            pg.goto(url, wait_until="domcontentloaded", timeout=45000)
            try:
                pg.wait_for_function("() => !document.querySelector('.schedule__session.is-loading')",
                                     timeout=20000)
            except Exception:
                pass
            time.sleep(1)
            global LAST_SHOT
            try:
                LAST_SHOT = pg.screenshot(full_page=False)
            except Exception:
                pass
            return pg.content()
        finally:
            b.close()


def fetch(url):
    if url not in _cache:
        if "linnateater.ee" in url:
            _cache[url] = fetch_rendered(url)
        else:
            r = requests.get(url, headers=UA, timeout=30)
            r.raise_for_status()
            _cache[url] = r.text
    return _cache[url]


def sessions_for(watch):
    page = fetch(watch["url"])
    found = PARSERS[watch["theatre"]](page, watch["url"])
    match = [m.lower() for m in watch.get("match", [])]
    exact = [m.lower() for m in watch.get("match_exact", [])]
    if not (match or exact):
        return found
    return [s for s in found
            if any(m in s["title"].lower() for m in match) or s["title"].lower() in exact]


# ---------- basket (Linnateater via Piletilevi) ----------

_basket_used = False


def try_basket(watch, state, key, t):
    """Add to basket only for Linnateater, once per date, once per run, and not again for the
    same production within basket_hold_hours (so one basket at a time per show)."""
    global _basket_used
    if not SET.get("auto_basket", True) or watch["theatre"] != "linnateater" or _basket_used:
        return False
    tried = state.setdefault("basket", {})
    if key in tried:
        return False
    last = state.setdefault("basket_by_show", {}).get(watch["name"])
    if last and (t - parse(last)).total_seconds() < SET.get("basket_hold_hours", 12) * 3600:
        return False
    _basket_used = True
    tried[key] = t.isoformat()
    state["basket_by_show"][watch["name"]] = t.isoformat()
    return True


def add_to_basket_safe(url, n):
    try:
        from basket import add_to_basket
        return add_to_basket(url, n)
    except Exception as e:
        return False, f"{type(e).__name__}"


def fienta_basket_safe(url, n):
    try:
        from fienta_basket import add_to_basket
        return add_to_basket(url, n)
    except Exception as e:
        return False, f"{type(e).__name__}", []


def save_shots(shots, prefix):
    DEBUG.mkdir(exist_ok=True)
    for name, png in shots:
        (DEBUG / f"{prefix}-{name}.png").write_bytes(png)


# ---------- Draamateater: confirm real free seats on Piletimaailm (through the proxy) ----------

def draama_confirm(watch, state, key, s, label, day, preferred, t, was):
    """Returns True when this date is fully handled here (alerted with seat counts, or held back
    because fewer than 2 seats are really free). Returns False to fall back to the plain alert."""
    if not SET.get("confirm_draamateater", True) or "piletimaailm" not in s["link"]:
        return False
    if not os.environ.get("PROXY_SERVER"):
        state["sessions"][key] = was or "sold_out"   # no proxy in this run: decide nothing, no alert
        return True
    pm = state.setdefault("pm", {})
    info = pm.get(key, {})
    if was == "thin" and info.get("at") and \
            (t - parse(info["at"])).total_seconds() < SET.get("thin_recheck_min", 120) * 60:
        state["sessions"][key] = "thin"
        return True
    budget = state.setdefault("pm_budget", {})
    today = t.strftime("%Y-%m-%d")
    if budget.get("day") != today:
        budget.update(day=today, n=0)
    if budget["n"] >= SET.get("max_seat_checks_per_day", 20):
        state["sessions"][key] = "thin"
        return True
    budget["n"] += 1
    try:
        from pm_check import free_seats
        areas = free_seats(s["link"])
    except Exception as e:
        print(f"seat check error: {e}")
        areas = None
    if not areas:
        # Could not read the real seat count: no alert now, try again on the next run.
        state["sessions"][key] = "thin"
        pm[key] = {"at": (t - timedelta(minutes=SET.get("thin_recheck_min", 120) - 10)).isoformat(),
                   "areas": None}
        print(f"{watch['name']} {label}: seat count not readable, no alert, retry in about 10 min")
        return True
    n = SET.get("tickets", 2)
    best = max(areas, key=lambda a: a["free"])
    pm[key] = {"at": t.isoformat(), "areas": areas}
    if best["free"] < n:
        state["sessions"][key] = "thin"
        print(f"{watch['name']} {label}: only {best['free']} free in one area, no alert")
        return True
    star = "Thu-Sat" if day in preferred else "other day"
    where = ", ".join(f"{a['area']} {a['free']} free" for a in sorted(areas, key=lambda a: -a["free"]))
    text = (f"{label} ({star}): {where}. Tap the link, then tap {best['area']} and choose {n} seats.")
    notify(f"Tickets: {watch['name']}", text, s["link"],
           urgent=day in preferred or SET.get("alert_all_days", True))
    return True


# ---------- Linnateater: confirm real free seats on Piletilevi before alerting ----------

_pl_checks = 0


def pl_confirm(watch, state, key, s, label, t):
    """The Linnateater schedule can show a date as on sale while Piletilevi has nothing left
    (a returned ticket already bought again, or a same-day status change). Count the free seats
    on Piletilevi first. Returns the free-seat count when an alert should go out (-1 = free
    seating, count unknown), or None to stay silent; the date is then checked again next run."""
    global _pl_checks
    if not SET.get("confirm_linnateater", True):
        return -1
    if _pl_checks >= SET.get("max_piletilevi_checks_per_run", 4):
        state["sessions"][key] = "thin"
        return None
    _pl_checks += 1
    try:
        from pl_check import free_seats
        free = free_seats(s["link"])
    except Exception as e:
        print(f"Piletilevi check error: {e}")
        free = None
    n = SET.get("tickets", 2)
    if free is None or (0 <= free < n):
        state["sessions"][key] = "thin"
        why = "seat count not readable" if free is None else f"only {free} free"
        print(f"{watch['name']} {label}: {why} on Piletilevi, no alert")
        return None
    return free


# ---------- checking ----------

def check(watch, state, t):
    try:
        sessions = [s for s in sessions_for(watch) if s["when"] > t]
    except Exception as e:
        print(f"{watch['name']}: could not read page ({e})")
        return
    preferred = SET.get("preferred_days", ["Thu", "Fri", "Sat"])
    avail = sum(s["available"] for s in sessions)
    print(f"{t:%H:%M:%S} {watch['name']}: {len(sessions)} dates, {avail} with tickets")

    new_dates, fienta_open = [], []
    # First time this show's dates are read (e.g. after a page change): record them quietly
    quiet = not any(k.startswith(watch["name"] + "|") for k in state["sessions"])
    for s in sessions:
        key = f"{watch['name']}|{s['when'].isoformat()}"
        was = state["sessions"].get(key)
        state["sessions"][key] = "available" if s["available"] else "sold_out"
        day = DAY_NAMES[s["when"].weekday()]
        label = f"{day} {s['when']:%d.%m %H:%M}"
        if quiet:
            continue
        if was is None:
            new_dates.append(label)
        if watch["theatre"] == "draamateater" and s["available"] and was != "available":
            if draama_confirm(watch, state, key, s, label, day, preferred, t, was):
                continue
        free = None
        if watch["theatre"] == "linnateater" and s["available"] and was != "available" \
                and "piletilevi" in s["link"]:
            free = pl_confirm(watch, state, key, s, label, t)
            if free is None:
                continue          # fewer than 2 seats really free on Piletilevi: no alert
        if s["available"] and was != "available":
            star = "Thu-Sat" if day in preferred else "other day"
            n = SET.get("tickets", 2)
            seats = f" ({free} seats free on Piletilevi)" if free and free > 0 else ""
            text = f"{label} ({star}) has tickets{seats}. Buy {n} now."
            link = s["link"]
            if watch["theatre"] == "linnateater" and "piletilevi" not in link and link != watch["url"]:
                # Fienta (Linnateater from 7 Dec 2026): Fienta has no basket that can be handed over
                # to your phone (the seats live only in the bot's own browser), so alert at once
                # with the direct link to that date and let you buy.
                fienta_open.append((day not in preferred, s["when"], f"{label} ({star})", link))
                continue
            if s["link"] != watch["url"] and try_basket(watch, state, key, t):
                ok, note = add_to_basket_safe(s["link"], n)
                if ok:
                    text = f"{label} ({star}): {note}. Pay now, they are held only for a short time."
                    link = "https://www.piletilevi.ee/"
                else:
                    text += f" (Could not add to basket: {note}.)"
            notify(f"Tickets: {watch['name']}", text, link,
                   urgent=day in preferred or SET.get("alert_all_days", True))

    if fienta_open:
        # one message per show, Thu-Sat dates first, each with its own Fienta link
        fienta_open.sort()
        n = SET.get("linnateater_tickets", SET.get("tickets", 2))
        body = "\n\n".join(f"{lab}\n{lnk}" for _, _, lab, lnk in fienta_open)
        notify(f"Tickets: {watch['name']}",
               f"{len(fienta_open)} date(s) on sale now. Tap a link and buy {n}.\n\n{body}", None,
               urgent=any(not x[0] for x in fienta_open) or SET.get("alert_all_days", True))

    first_run = not any(k.startswith(watch["name"] + "|") for k in state.get("seen_before", {}))
    if new_dates and not first_run:
        notify(f"New dates: {watch['name']}", "Listed: " + ", ".join(new_dates[:10]),
               watch["url"], urgent=False)
    state.setdefault("seen_before", {})[f"{watch['name']}|"] = True
    state["checked"][watch["name"]] = t.isoformat()


def due(watch, state, t):
    keys = [k for k, v in state["sessions"].items() if k.startswith(watch["name"] + "|")]
    soon = any(t <= parse(k.split("|", 1)[1]) <= t + timedelta(hours=SET["near_show_hours"]) for k in keys)
    interval = SET["near_show_interval_min"] if soon else SET["normal_interval_min"]
    last = state["checked"].get(watch["name"])
    return not last or (t - parse(last)).total_seconds() >= interval * 60 - 60


def handle_openings(state):
    for op in (CFG.get("sale_openings") or []) + state.get("auto_openings", []):
        start = parse(op["opens"])
        end = start + timedelta(minutes=op.get("duration_min", 30))
        key = f"{op['opens']}|{op['theatre']}"
        t = now()
        if start - timedelta(minutes=20) <= t < start and key not in state["warned"]:
            notify("Ticket sale opens soon",
                   f"{op['theatre']} sale opens at {start:%H:%M}. The watcher checks every "
                   f"{SET['burst_interval_s']} s from then.", op.get("url"))
            state["warned"][key] = t.isoformat()
            save_state(state)
        if start - timedelta(minutes=12) <= t <= end and key not in state["burst_done"]:
            wait = (start - timedelta(minutes=1) - now()).total_seconds()
            if wait > 0:
                time.sleep(wait)
            watches = [w for w in CFG["watches"] if w["theatre"] == op["theatre"]]
            while now() <= end:
                t0 = time.time()
                _cache.clear()
                global _pl_checks
                _pl_checks = 0
                for w in watches:
                    check(w, state, now())
                save_state(state)
                time.sleep(max(0, SET["burst_interval_s"] - (time.time() - t0)))
            state["burst_done"][key] = now().isoformat()
            save_state(state)


# ---------- sale announcements ----------

MONTHS = {"jaanuar": 1, "veebruar": 2, "märts": 3, "aprill": 4, "mai": 5, "juuni": 6, "juuli": 7,
          "august": 8, "septemb": 9, "oktoob": 10, "novemb": 11, "detsemb": 12}   # stems: "novembril"
SALE_WORDS = ("müüki", "piletimüük", "müügipäev", "müügile")
NEWS_SOURCES = {
    "linnateater": {"api": "https://linnateater.ee/wp-json/wp/v2/posts?per_page=25",
                    "feed": "https://linnateater.ee/feed/", "hour": 11},
    "draamateater": {"api": "https://www.draamateater.ee/wp-json/wp/v2/posts?per_page=25",
                     "feed": "https://www.draamateater.ee/feed/", "hour": 10},
}


def latest_posts(src):
    """Return [(title, text, link)] from the WordPress API, or the RSS feed as fallback."""
    try:
        r = requests.get(src["api"], headers=UA, timeout=30)
        if r.ok and r.headers.get("content-type", "").startswith("application/json"):
            return [(clean(p["title"]["rendered"]),
                     clean(p.get("excerpt", {}).get("rendered", "")) + " " +
                     clean(p.get("content", {}).get("rendered", ""))[:1500], p["link"]) for p in r.json()]
    except Exception as e:
        print(f"News API failed: {e}")
    r = requests.get(src["feed"], headers=UA, timeout=30)
    items = re.findall(r"<item>(.*?)</item>", r.text, flags=re.S)[:25]
    out = []
    for it in items:
        g = lambda tag: (re.search(rf"<{tag}>(.*?)</{tag}>", it, flags=re.S) or [None, ""])[1]
        out.append((clean(g("title").replace("<![CDATA[", "").replace("]]>", "")),
                    clean(g("description").replace("<![CDATA[", "").replace("]]>", "")), clean(g("link"))))
    return out


def sale_moment(title, text, default_hour):
    """Find the sale start in an announcement, e.g. '2. novembril kell 10 ... müüki'."""
    if re.search(r"noorte|noorelt", title.lower()):
        return None                      # youth-night sales are age-limited
    body = f"{title}. {text}"
    sentences = re.split(r"(?<=[a-zäöüõ\)])[.!]\s+(?=[A-ZÄÖÜÕ])", body)
    for sent in sentences:
        low = sent.lower()
        if not any(w in low for w in SALE_WORDS) or "noorte" in low:
            continue
        d = re.search(r"(\d{1,2})\.\s*(" + "|".join(MONTHS) + r")", low)
        if not d:
            d2 = re.search(r"\b(\d{1,2})\.(\d{1,2})\b", low)
            if not d2:
                continue
            day, month = int(d2.group(1)), int(d2.group(2))
        else:
            day, month = int(d.group(1)), MONTHS[d.group(2)]
        tm = re.search(r"\b(?:kell|kl)\.?\s*(\d{1,2})(?:[.:](\d{2}))?", low)
        hh = int(tm.group(1)) if tm else default_hour
        mm = int(tm.group(2)) if tm and tm.group(2) else 0
        t = now()
        try:
            when = datetime(t.year, month, day, hh, mm, tzinfo=TZ)
        except ValueError:
            continue
        if month < t.month - 6:          # announced in December for a January sale
            when = when.replace(year=t.year + 1)
        return when
    return None


def check_news(state, report=None):
    last = state.get("news_checked")
    if report is None and last and (now() - parse(last)).total_seconds() < 3600:
        return
    state["news_checked"] = now().isoformat()
    seen = state.setdefault("news_seen", {})
    for theatre, src in NEWS_SOURCES.items():
        try:
            posts = latest_posts(src)
        except Exception as e:
            print(f"{theatre} news: could not read ({e})")
            continue
        for title, text, link in posts:
            when = sale_moment(title, text, src["hour"])
            if report is not None:
                report.append(f"{theatre} | {title} | sale: {when} | {link}")
                continue
            if not when or when < now() or link in seen:
                continue
            seen[link] = when.isoformat()
            state.setdefault("auto_openings", []).append(
                {"opens": when.isoformat(), "theatre": theatre, "duration_min": 30, "url": link})
            notify(f"Sale announced: {theatre.capitalize()}",
                   f"{title}\nSale starts {DAY_NAMES[when.weekday()]} {when:%d.%m} at {when:%H:%M}. "
                   f"You get a reminder 20 min before, and the watcher checks every "
                   f"{SET['burst_interval_s']} s for half an hour.", link)


def check_linnateater_sales(state):
    """Linnateater shows "Müük algab 07.12 KL 11:00" on every date of a new block, well before
    the sale. Turn each new sale start into a sale opening (reminder + 30 s checks), whether or
    not the theatre posts about it on its website."""
    w = next((w for w in CFG["watches"] if w["theatre"] == "linnateater"), None)
    if not w:
        return
    try:
        ses = parse_linnateater(fetch(w["url"]), w["url"])
    except Exception as e:
        print(f"Linnateater sale starts: could not read ({e})")
        return
    t = now()
    known = {parse(op["opens"]) for op in (CFG.get("sale_openings") or []) + state.get("auto_openings", [])}
    starts = {}
    for x in ses:
        if x.get("sale_opens") and x["sale_opens"] > t:
            starts.setdefault(x["sale_opens"], []).append(x)
    for when, block in sorted(starts.items()):
        if when in known:
            continue
        state.setdefault("auto_openings", []).append(
            {"opens": when.isoformat(), "theatre": "linnateater", "duration_min": 35, "url": w["url"]})
        ours = sorted({x["title"] for x in block for v in CFG["watches"] if v["theatre"] == "linnateater"
                       and (any(m.lower() in x["title"].lower() for m in v.get("match", []))
                            or x["title"].lower() in [m.lower() for m in v.get("match_exact", [])])})
        notify("Sale found: Linnateater",
               f"{len(block)} dates go on sale {DAY_NAMES[when.weekday()]} {when:%d.%m} at {when:%H:%M}"
               + (f", including {', '.join(ours)}" if ours else "") +
               f". You get a reminder 20 min before, and the watcher checks every "
               f"{SET['burst_interval_s']} s from then.", w["url"])


# ---------- main ----------

def main():
    if MODE == "test":
        notify("Ticket watcher test", "Alerts are working.")
        # Piletilevi seat check on the Linnateater dates the schedule shows as on sale
        from pl_check import free_seats
        t, lines, seen = now(), [], set()
        for w in [w for w in CFG["watches"] if w["theatre"] == "linnateater"]:
            try:
                ses = [x for x in sessions_for(w) if x["when"] > t and x["available"]
                       and "piletilevi" in x["link"]]
            except Exception as e:
                print(f"{w['name']}: page not read ({e})")
                continue
            for x in ses[:2]:
                if x["link"] in seen or len(seen) >= 4:
                    continue
                seen.add(x["link"])
                label = f"{x['title']} {DAY_NAMES[x['when'].weekday()]} {x['when']:%d.%m %H:%M}"
                f = free_seats(x["link"])
                lines.append(f"{label}: " + ("not readable" if f is None else
                             "free seating, tickets on sale" if f < 0 else f"{f} seats free"))
        notify("Piletilevi seat check", "\n".join(lines) or
               "No watched Linnateater date shows as on sale on Piletilevi right now.", urgent=False)
        return

    if MODE == "seats":
        # One-off report for every Draamateater show: each date, sold out or on sale, and for
        # dates on sale the real free seats per area read on Piletimaailm through the proxy.
        from pm_check import free_seats
        t, budget = now(), SET.get("max_seat_checks_report", 30)
        for w in [w for w in CFG["watches"] if w["theatre"] == "draamateater"]:
            try:
                ses = sorted((x for x in sessions_for(w) if x["when"] > t), key=lambda x: x["when"])
            except Exception as e:
                notify(w["name"], f"Page not read ({type(e).__name__})", w["url"], urgent=False)
                continue
            if not ses:
                notify(w["name"], "No dates listed", w["url"], urgent=False)
                continue
            lines = []
            for x in ses:
                label = f"{DAY_NAMES[x['when'].weekday()]} {x['when']:%d.%m %H:%M}"
                if not x["available"]:
                    lines.append(f"{label}: sold out")
                    continue
                if "piletimaailm" not in x["link"] or budget <= 0 or not os.environ.get("PROXY_SERVER"):
                    lines.append(f"{label}: on sale\n{x['link']}")
                    continue
                budget -= 1
                try:
                    areas = free_seats(x["link"])
                except Exception:
                    areas = None
                if areas:
                    where = ", ".join(f"{a['area']} {a['free']}" for a in sorted(areas, key=lambda a: -a["free"]))
                    lines.append(f"{label}: {where}\n{x['link']}")
                else:
                    lines.append(f"{label}: on sale, seat count not readable\n{x['link']}")
            notify(w["name"], "\n".join(lines), None, urgent=False)
        return

    if MODE == "fienta":
        # One-off check: are Linnateater dates read, and does the Fienta basket work?
        lines, t = [], now()
        fienta_link = None
        for w in [w for w in CFG["watches"] if w["theatre"] == "linnateater"]:
            try:
                ses = [x for x in sessions_for(w) if x["when"] > t]
            except Exception as e:
                lines.append(f"{w['name']}: page not read ({type(e).__name__})")
                continue
            onsale = [x for x in ses if x["available"]]
            shop = "Fienta" if any("fienta" in x["link"] for x in onsale) else (
                "Piletilevi" if onsale else "-")
            later = sum(x.get("status") == "future_sale" for x in ses)
            lines.append(f"{w['name']}: {len(ses)} dates, {len(onsale)} on sale ({shop}), "
                         f"{later} not on sale yet")
        try:
            sched = fetch(CFG["watches"][0]["url"])
            commit_file("calibration/linnateater-rendered.html", sched.encode())
            if LAST_SHOT:
                commit_file("calibration/linnateater-rendered.png", LAST_SHOT)
            allses = parse_linnateater(sched, "")
            lines.append(f"Linnateater schedule: {len(allses)} dates read in total")
            fienta_link = next((x["link"] for x in allses if x["available"] and "fienta" in x["link"]), None)
        except Exception as e:
            lines.append(f"Linnateater schedule not read ({type(e).__name__})")
        try:
            starts = sorted({x["sale_opens"] for x in allses if x.get("sale_opens") and x["sale_opens"] > t})
            for w_ in starts:
                lines.append(f"Next sale starts: {DAY_NAMES[w_.weekday()]} {w_:%d.%m} at {w_:%H:%M}")
        except Exception:
            pass
        notify("Linnateater / Fienta check", "\n".join(lines), None, urgent=False)
        return

    if MODE == "calibrate":
        DEBUG.mkdir(exist_ok=True)
        for n, w in enumerate(CFG["watches"], 1):
            try:
                page = fetch(w["url"])
            except Exception as e:
                print(f"Could not open {w['url']}: {e}")
                continue
            slug = f"{n:02d}-{w['theatre']}"
            (DEBUG / f"{slug}.html").write_text(page)
            commit_file(f"calibration/{slug}.html", page.encode())
            found = sessions_for(w)
            print(f"{w['name']}: {len(found)} dates, {sum(s['available'] for s in found)} with tickets")
        report = []
        check_news({}, report)
        commit_file("calibration/news.txt", "\n".join(report).encode())
        print("\n".join(report))
        return

    if SET.get("paused"):
        print("Watcher paused in config.yaml (settings: paused: true)")
        return

    state = load_state()
    check_news(state)
    if (now() - parse(state.get("sales_checked", "2000-01-01T00:00"))).total_seconds() >= 3600:
        state["sales_checked"] = now().isoformat()
        check_linnateater_sales(state)
    handle_openings(state)
    t = now()
    for w in CFG["watches"]:
        if due(w, state, t):
            check(w, state, t)
            time.sleep(random.uniform(*SET["delay_seconds"]))
    save_state(state)


if __name__ == "__main__":
    main()
