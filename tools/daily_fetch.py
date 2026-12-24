#!/usr/bin/env python3
"""Daily image bot for World of Images.

Runs on GitHub Actions (free for public repos) once a day, collects a fresh, varied batch
of free-licensed pictures and writes them into `daily.json` as the section «جديد النهارده».
The app merges that file at launch, so new pictures show up with no APK update.

Sources (free licences only — no Pinterest, no Google Images):
  1. Wikimedia Commons topic search (cars, nature, art, animals, space, food, ...)
  2. Wikimedia Commons featured/quality categories (curated, high quality)
  3. Openverse (aggregates CC images from many sites) — used when it answers; it is
     rate-limited for anonymous callers, so failures are skipped quietly.

Image bytes are never stored here: the catalogue points at the source URLs and the app
loads them directly. Only two small JSON files are committed.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://commons.wikimedia.org/w/api.php"
OPENVERSE = "https://api.openverse.org/v1/images/"
UA = "WorldOfImagesBot/1.1 (daily image feed; contact: woi.app@example.com)"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STATE = os.path.join(ROOT, "daily_state.json")
OUT = os.path.join(ROOT, "daily.json")

# varied topics — the bot walks a few of them per day, rotating
TOPICS = [
    "cars", "sports car", "motorcycle", "nature", "flowers", "roses", "cats", "dogs", "birds",
    "wildlife", "space", "galaxy", "sunset", "mountains", "sea", "waterfall", "forest", "autumn",
    "winter", "city", "architecture", "interior", "food", "dessert", "coffee", "art", "painting",
    "sculpture", "jewelry", "watches", "fashion", "shoes", "boats", "trains", "aircraft",
    "butterflies", "horses", "lions", "wolves", "underwater", "cactus", "tulips", "lavender",
]

FEATURED = [
    "Featured pictures of landscapes", "Featured pictures of nature", "Featured pictures of plants",
    "Featured pictures of birds", "Featured pictures of mammals", "Featured pictures of architecture",
    "Featured pictures of astronomy", "Featured pictures of vehicles", "Featured pictures of fungi",
    "Featured pictures of fish", "Featured pictures of reptiles",
]

BAD = re.compile(r"(lolicon|hentai|nude|naked|porn|erotic|topless|fetish|lingerie|underwear|nipple|"
                 r"genital|nsfw|bikini|_bra)", re.I)
PEOPLE = re.compile(r"\b(man|men|woman|women|portrait|people|crowd|girl|girls|boy|boys|child|children|"
                    r"family|person|selfie|conference|press|meeting|politician|singer|actor|actress|model|"
                    r"models|wedding|soldier|worker|farmer|dancer|player|team|protest|parade|festival|"
                    r"ceremony|statue of|monument to|grave|tomb|painting|drawing|map|diagram|chart|logo|"
                    r"flag|coat of arms|seal|signature|document|scan|manuscript|poster|screenshot|graph|"
                    r"scheme|icon|banner|stamp|banknote|coin|texture|close-?up|specimen|micrograph)\b", re.I)

PER_RUN = 48          # images added per day
TOPICS_PER_RUN = 6
PER_TOPIC = 8
FEATURED_PER_RUN = 12
KEEP_DAYS = 3
ALLOWED_LICENCES = ("cc0", "pdm", "by", "by-sa", "public domain", "cc by", "cc by-sa")


def http_json(url, tries=3, timeout=40):
    for t in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8", "replace")
            if raw.lstrip().startswith(("{", "[")):
                return json.loads(raw)
        except Exception:
            pass
        time.sleep(2 + t * 2)
    return None


def commons(params, tries=4):
    p = dict(params)
    p.update({"format": "json", "formatversion": "2"})
    return http_json(API + "?" + urllib.parse.urlencode(p), tries=tries)


def meta(ii, key):
    v = ((ii.get("extmetadata") or {}).get(key) or {}).get("value") or ""
    v = re.sub(r"<[^>]+>", "", str(v)).replace("&amp;", "&").strip()
    return v


def clean(title):
    t = re.sub(r"^File:", "", title or "").replace("_", " ")
    t = re.sub(r"\.[A-Za-z]{3,4}$", "", t)
    return t[:90]


def small(u):
    return re.sub(r"/\d+px-", "/500px-", u or "")


def ok_commons(pg, seen):
    ii = (pg.get("imageinfo") or [{}])[0]
    th, full = ii.get("thumburl"), ii.get("url")
    if not th or not full or ii.get("mime") not in ("image/jpeg", "image/png"):
        return None
    w, h = ii.get("width") or 0, ii.get("height") or 0
    if w < 1200 or h < 800:
        return None
    if w / max(h, 1) > 2.2 or h / max(w, 1) > 2.2:
        return None
    title = pg.get("title") or ""
    if title in seen or BAD.search(title) or PEOPLE.search(title):
        return None
    lic = meta(ii, "LicenseShortName") or "free"
    if not any(a in lic.lower() for a in ALLOWED_LICENCES):
        return None
    return {
        "f": small(th), "fb": th, "fu": full, "t": clean(title), "li": lic,
        "cr": meta(ii, "Artist")[:60], "pg": ii.get("descriptionurl") or "",
        "w": 500, "h": int(round(h * 500.0 / w)) if w else 0,
    }


def from_topic(topic, seen, want):
    out = []
    # 1) full-text search
    d = commons({"action": "query", "generator": "search", "gsrsearch": topic + " filetype:bitmap",
                 "gsrnamespace": "6", "gsrlimit": "40", "prop": "imageinfo",
                 "iiprop": "url|size|mime|extmetadata", "iiurlwidth": "960"})
    for pg in ((d or {}).get("query") or {}).get("pages") or []:
        it = ok_commons(pg, seen)
        if it:
            seen.add(pg.get("title"))
            out.append(it)
        if len(out) >= want:
            return out
    # 2) category fallback
    if len(out) < want:
        d2 = commons({"action": "query", "generator": "categorymembers",
                      "gcmtitle": "Category:" + topic.title(), "gcmtype": "file", "gcmlimit": "40",
                      "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": "960"})
        for pg in ((d2 or {}).get("query") or {}).get("pages") or []:
            it = ok_commons(pg, seen)
            if it:
                seen.add(pg.get("title"))
                out.append(it)
            if len(out) >= want:
                break
    return out


def from_featured(cat, seen, want):
    out = []
    d = commons({"action": "query", "generator": "categorymembers", "gcmtitle": "Category:" + cat,
                 "gcmtype": "file", "gcmlimit": "40", "prop": "imageinfo",
                 "iiprop": "url|size|mime|extmetadata", "iiurlwidth": "960"})
    for pg in ((d or {}).get("query") or {}).get("pages") or []:
        it = ok_commons(pg, seen)
        if it:
            seen.add(pg.get("title"))
            out.append(it)
        if len(out) >= want:
            break
    return out


def from_openverse(topic, seen, want):
    url = OPENVERSE + "?" + urllib.parse.urlencode({
        "q": topic, "page_size": str(want), "license": "cc0,pdm,by,by-sa", "mature": "false"})
    d = http_json(url, tries=1, timeout=30)
    if not d or not d.get("results"):
        return []
    out = []
    for r in d["results"]:
        th, full = r.get("thumbnail"), r.get("url")
        if not th or not full:
            continue
        key = "OV:" + str(r.get("id") or full)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "f": th, "fb": full, "fu": full, "t": str(r.get("title") or topic)[:90],
            "li": (str(r.get("license") or "cc").upper() + " " + str(r.get("license_version") or "")).strip(),
            "cr": str(r.get("creator") or "")[:60], "pg": r.get("foreign_landing_url") or "",
            "w": 500, "h": 0,
        })
        if len(out) >= want:
            break
    return out


def load(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def main():
    state = load(STATE, {"topic": 0, "featured": 0, "seen": [], "days": {}})
    seen = set(state.get("seen", []))
    days = state.get("days", {})
    today = time.strftime("%Y-%m-%d")
    items = []

    # varied topics
    ti = state.get("topic", 0)
    for k in range(TOPICS_PER_RUN):
        topic = TOPICS[(ti + k) % len(TOPICS)]
        got = from_topic(topic, seen, PER_TOPIC)
        if not got:
            got = from_openverse(topic, seen, PER_TOPIC)
        items.extend(got)
        print("topic %-14s +%d" % (topic, len(got)), flush=True)
        if len(items) >= PER_RUN - FEATURED_PER_RUN:
            break
        time.sleep(0.8)

    # curated featured pictures
    fi = state.get("featured", 0)
    for k in range(2):
        cat = FEATURED[(fi + k) % len(FEATURED)]
        got = from_featured(cat, seen, FEATURED_PER_RUN // 2)
        items.extend(got)
        print("featured %-40s +%d" % (cat, len(got)), flush=True)
        time.sleep(0.8)

    items = items[:PER_RUN + FEATURED_PER_RUN]
    days[today] = items
    for k in sorted(days.keys())[:-KEEP_DAYS]:
        days.pop(k, None)

    merged = []
    for k in sorted(days.keys(), reverse=True):
        merged.extend(days[k])

    out = {"v": 1, "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "sections": {"daily": {"name": "جديد النهارده", "items": merged}}}
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))

    state["topic"] = (ti + TOPICS_PER_RUN) % len(TOPICS)
    state["featured"] = (fi + 2) % len(FEATURED)
    state["seen"] = list(seen)[-8000:]
    state["days"] = days
    with open(STATE, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False)
    print("added %d, daily now %d, seen %d" % (len(items), len(merged), len(seen)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
