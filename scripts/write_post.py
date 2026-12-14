#!/usr/bin/env python3
"""
Tohtally blog: writes one post a week with Google Gemini, finds a freely licensed photo
from public sources, and saves both to this repo. tohtally.com/blog reads them from here.

Runs in GitHub Actions (see .github/workflows/tohtally-blog.yml). No server, no Claude.

Environment:
  GEMINI_API_KEY   required (free key from Google AI Studio)
  GEMINI_MODEL     optional, e.g. "gemini-3.5-flash-lite"; otherwise a Flash model is picked
  BLOG_MODE        "auto" (scheduled: posts once a week at a random daytime slot) or "now"
  BLOG_TOPIC       optional, write about this instead of picking from config/topics.json
  PEXELS_API_KEY / UNSPLASH_ACCESS_KEY   optional extra photo sources
  BLOG_MOCK=1      test run without calling any API (makes a placeholder image)
"""
import datetime as dt
import io
import json
import os
import random
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
POSTS = ROOT / "posts"
IMAGES = ROOT / "images"
CONFIG = ROOT / "config"
TZ = ZoneInfo("Europe/London")
SITE = "https://tohtally.com"
LOGO_IMAGE = f"{SITE}/logo.png"
UA = "TohtallyBlogBot/1.0 (+https://tohtally.com/blog)"
MOCK = os.environ.get("BLOG_MOCK") == "1"

BANNED = [
    "delve", "tapestry", "landscape", "navigate", "navigating", "realm", "embark", "unlock", "unleash", "leverage",
    "seamless", "seamlessly", "robust", "elevate", "empower", "game-changer", "game changer", "harness", "foster",
    "crucial", "pivotal", "ever-evolving", "fast-paced", "in today's world", "in this day and age",
    "it's important to note", "it is important to note", "it's worth noting", "at the end of the day", "when it comes to",
    "the world of", "dive in", "deep dive", "let's dive", "buckle up", "here's the thing", "the bottom line",
    "a testament to", "stands as", "serves as", "boasts", "plethora", "myriad", "look no further", "in conclusion",
    "it's not just", "not only", "whether you're",
]
SWAP = {  # last-resort plain replacements if a revision still slips
    "delve into": "look at", "delve": "look", "navigate": "handle", "navigating": "handling", "leverage": "use",
    "seamless": "smooth", "seamlessly": "smoothly", "robust": "solid", "crucial": "important", "pivotal": "key",
    "foster": "build", "harness": "use", "elevate": "improve", "empower": "help", "plethora": "lot", "myriad": "many",
    "boasts": "has", "serves as": "is", "stands as": "is", "embark on": "start", "unlock": "open up",
}

BLOCKED_PHOTO_WORDS = {
    "nsfw", "nude", "naked", "topless", "lingerie", "bikini", "underwear", "bra", "thong",
    "erotic", "sensual", "sexy", "provocative", "boudoir", "fetish", "stripper", "burlesque",
    "webcam", "playboy", "pinup", "pin-up", "bare chest", "bare skin", "cleavage", "intimate",
}


def log(*a):
    print("[blog]", *a, flush=True)


def http(url, data=None, headers=None, method=None, timeout=60):
    h = {"User-Agent": UA}
    h.update(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode() if not isinstance(data, (bytes, bytearray)) else data
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.headers, r.read()


def load_index():
    p = POSTS / "index.json"
    return json.loads(p.read_text()) if p.exists() else []


# ---------------------------------------------------------------- schedule
def daytime_slots_left(now):
    """Scheduled runs (every 3 hours at :17) left this week between 07:00 and 22:00 London time."""
    end = (now + dt.timedelta(days=6 - now.weekday())).replace(hour=23, minute=59)
    n, t = 0, now
    while t <= end:
        if 7 <= t.hour <= 22:
            n += 1
        t += dt.timedelta(hours=3)
    return max(n, 1)


def due(index, now):
    week = now.isocalendar()[:2]
    for p in index:
        d = dt.datetime.fromisoformat(p["date"]).astimezone(TZ)
        if d.isocalendar()[:2] == week:
            log("already posted this week:", p["slug"])
            return False
    if not (7 <= now.hour <= 22):
        log("outside daytime hours")
        return False
    left = daytime_slots_left(now)
    roll = random.random()
    log(f"{left} daytime slots left this week, posting if {roll:.2f} < {1/left:.2f}")
    return roll < 1 / left


# ---------------------------------------------------------------- topic
def pick_topic(index):
    forced = os.environ.get("BLOG_TOPIC", "").strip()
    cfg = json.loads((CONFIG / "topics.json").read_text())
    if forced:
        return "Everyday", forced
    used = {p.get("topic") for p in index[:40]}
    recent_cats = [p.get("category") for p in index[:3]]
    pool = [t for t in cfg["topics"] if t[1] not in used and t[0] not in recent_cats] or \
           [t for t in cfg["topics"] if t[1] not in used] or cfg["topics"]
    return tuple(random.choice(pool))


# ---------------------------------------------------------------- gemini
def gemini_model(key):
    want = os.environ.get("GEMINI_MODEL", "").strip()
    if want:
        log("model:", want)
        return want
    try:
        _, _, b = http(f"https://generativelanguage.googleapis.com/v1beta/models?pageSize=200&key={key}", timeout=30)
        names = [m["name"].split("/")[-1] for m in json.loads(b).get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", [])]
    except Exception as e:
        log("could not list models:", e)
        return "gemini-3.5-flash-lite"
    def ok(n):
        return "flash" in n and not any(x in n for x in ("image", "tts", "audio", "live", "preview", "exp", "thinking"))
    def ver(n):
        m = re.search(r"(\d+(?:\.\d+)?)", n)
        return float(m.group(1)) if m else 0
    cands = sorted([n for n in names if ok(n)], key=ver, reverse=True)
    pick = cands[0] if cands else next((n for n in names if "flash" in n), "gemini-3.5-flash-lite")
    log("model:", pick)
    return pick


def gemini(key, model, system, prompt, search=False):
    if MOCK:
        return mock_draft(prompt)
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.9, "topP": 0.95, "maxOutputTokens": 8192},
    }
    if search:
        body["tools"] = [{"google_search": {}}]
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    for attempt in range(4):
        try:
            _, _, b = http(url, body, timeout=180)
            j = json.loads(b)
            cand = (j.get("candidates") or [{}])[0]
            text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))
            chunks = (cand.get("groundingMetadata") or {}).get("groundingChunks") or []
            web = [(c["web"].get("title", ""), c["web"].get("uri", "")) for c in chunks if c.get("web")]
            if text.strip():
                return text, web
            log("empty answer, retrying")
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="ignore")[:300]
            log(f"Gemini HTTP {e.code}: {msg}")
            if search and e.code == 400:
                body.pop("tools", None); search = False; continue
            if e.code in (429, 500, 503):
                time.sleep(20 * (attempt + 1)); continue
            raise
        except Exception as e:
            log("Gemini error:", e); time.sleep(10)
    raise SystemExit("Gemini didn't return a post")


FORMAT = """Return the post in exactly this format, with these labels in capitals, and nothing else:

TITLE: (6 to 12 words, sentence case, specific, no colon, no clickbait)
STANDFIRST: (one or two sentences, shown in bold under the title)
EXCERPT: (one or two sentences for the blog list, different wording from the standfirst)
SUMMARY: (about 60 words, plain, for a "Summarise" button)
IMAGE_QUERY: (2 to 4 plain words describing a real photo subject, e.g. friends sharing dinner)
IMAGE_ALT: (one sentence describing the photo you'd want, for screen readers)
TAGS: (3 to 5 lower-case tags, comma separated)
LINKEDIN:
(the LinkedIn post, as described in the style guide; put {LINK} on its own line where the link goes)
BODY:
(the article. Paragraphs separated by a blank line. Subheadings start with "## ". You may use **bold** for a few words and [link text](https://...) links to real sources.)
SOURCES:
(one per line: Title | https://url . Only real pages you actually used. Leave empty if none.)
END"""


def build_prompt(cat, topic, index, today):
    recent = "\n".join(f"- {p['title']}" for p in index[:12]) or "- (none yet)"
    return f"""Write this week's post for the Tohtally blog.

Category: {cat}
Topic: {topic}
Today's date: {today:%d %B %Y}

Recent titles (don't repeat their angle or opening):
{recent}

Only list sources you actually used and already know to be accurate.
Prefer UK public sources (gov.uk, MoneyHelper, Citizens Advice, ONS, Which?) or well-known publications.

{FORMAT}"""


def parse(text):
    out, key, buf = {}, None, []
    def flush():
        if key:
            out[key] = "\n".join(buf).strip()
    for line in text.replace("\r", "").split("\n"):
        m = re.match(r"^\s*\**(TITLE|STANDFIRST|EXCERPT|SUMMARY|IMAGE_QUERY|IMAGE_ALT|TAGS|LINKEDIN|BODY|SOURCES|END)\**\s*:\s*(.*)$", line)
        if m:
            flush(); key, buf = m.group(1), ([m.group(2)] if m.group(2) else [])
            if key == "END":
                key = None
        elif key:
            buf.append(line)
    flush()
    need = ["TITLE", "STANDFIRST", "EXCERPT", "BODY", "IMAGE_QUERY"]
    miss = [k for k in need if not out.get(k)]
    if miss:
        raise ValueError("draft is missing " + ", ".join(miss))
    return out


def problems(d):
    txt = " ".join(d.get(k, "") for k in ("TITLE", "STANDFIRST", "EXCERPT", "BODY", "LINKEDIN"))
    low = txt.lower()
    p = []
    for w in BANNED:
        if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", low):
            p.append(f'uses "{w}"')
    if re.search(r"\s[—–]\s|—", txt):
        p.append("uses dashes (— or –) as punctuation")
    if "!" in d.get("BODY", ""):
        p.append("uses exclamation marks")
    if re.search(r"^\s*([-*•]|\d+[.)])\s", d.get("BODY", ""), re.M):
        p.append("uses a bullet or numbered list")
    words = len(re.findall(r"\w+", d.get("BODY", "")))
    if words < 380:
        p.append(f"body is too short ({words} words; aim for 450 to 750)")
    if words > 900:
        p.append(f"body is too long ({words} words; aim for 450 to 750)")
    if d.get("BODY", "").count("?") > 1:
        p.append("asks more than one question")
    if low.count("tohtally") > 3:
        p.append("mentions Tohtally too often (two mentions at most in the article)")
    return p


def scrub(s):
    s = re.sub(r"\s*[—–]\s*", ", ", s)
    s = s.replace("!", ".")
    for a, b in SWAP.items():
        s = re.sub(r"(?<![A-Za-z])" + re.escape(a) + r"(?![A-Za-z])", b, s, flags=re.I)
    return s


# ---------------------------------------------------------------- sources
def check_url(u):
    if MOCK:
        return u
    try:
        req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 " + UA}, method="GET")
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.geturl() if r.status < 400 else None
    except Exception:
        return None


def sources(d, grounded):
    cand = []
    for line in d.get("SOURCES", "").split("\n"):
        if "|" in line:
            t, u = line.split("|", 1)
            cand.append((t.strip(" -*"), u.strip()))
    cand += grounded
    cand += [(t, u) for t, u in re.findall(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", d.get("BODY", ""))]
    out, seen = [], set()
    for t, u in cand:
        if not u.startswith("http"):
            continue
        final = check_url(u)
        if not final:
            log("dropped source (not reachable):", u); continue
        host = urllib.parse.urlparse(final).netloc
        if final in seen or "vertexaisearch" in host:
            continue
        seen.add(final)
        out.append({"title": (t or host)[:140], "url": final})
        if len(out) >= 5:
            break
    return out


def strip_dead_links(body, good):
    keep = {s["url"] for s in good}
    def fix(m):
        url = m.group(2)
        return m.group(0) if url in keep or check_url(url) else m.group(1)
    return re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", fix, body)


# ---------------------------------------------------------------- photo
OK_LICENCES = {"cc0", "pdm", "by", "by-sa"}


def is_appropriate_photo(candidate, query):
    haystack = " ".join([
        query or "",
        str(candidate.get("url") or ""),
        str(candidate.get("page") or ""),
        str(candidate.get("creator") or ""),
        str(candidate.get("title") or ""),
    ]).lower()
    for bad in BLOCKED_PHOTO_WORDS:
        if re.search(r"(?<![a-z0-9])" + re.escape(bad) + r"(?![a-z0-9])", haystack):
            log(f"skip photo (blocked term '{bad}'):", candidate.get("url"))
            return False
    return True


def sanitize_photo_query(query, cat):
    fallbacks = {
        "Splitting": "friends sharing coffee",
        "Budgeting": "notebook pen desk",
        "Trips": "friends walking outdoors",
        "Home": "bright living room table",
        "Everyday": "two friends talking cafe",
        "Inside Tohtally": "person holding phone cafe",
    }
    words = [w for w in re.findall(r"[a-z0-9]+", (query or "").lower()) if w not in BLOCKED_PHOTO_WORDS]
    cleaned = " ".join(words[:4]).strip()
    return cleaned or fallbacks.get(cat, "friends sharing coffee")


def openverse(q):
    url = "https://api.openverse.org/v1/images/?" + urllib.parse.urlencode(
        {"q": q, "license": ",".join(OK_LICENCES), "aspect_ratio": "wide", "size": "large", "mature": "false", "page_size": 20})
    _, _, b = http(url, timeout=40)
    for r in json.loads(b).get("results", []):
        if (r.get("width") or 0) >= 1200 and r.get("url"):
            yield {"url": r["url"], "title": r.get("title") or "",
                   "creator": r.get("creator") or "Unknown",
                   "creator_url": r.get("creator_url") or r.get("foreign_landing_url"),
                   "license": ("CC " + r["license"].upper() + " " + (r.get("license_version") or "")).strip()
                   if r.get("license") not in ("cc0", "pdm") else ("CC0" if r["license"] == "cc0" else "Public domain"),
                   "license_url": r.get("license_url"), "page": r.get("foreign_landing_url"),
                   "provider": (r.get("source") or "Openverse").replace("_", " ").title()}


def commons(q):
    url = "https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode({
        "action": "query", "format": "json", "generator": "search", "gsrsearch": q + " filetype:bitmap",
        "gsrnamespace": 6, "gsrlimit": 20, "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": 1800})
    _, _, b = http(url, timeout=40)
    pages = (json.loads(b).get("query") or {}).get("pages", {})
    for p in sorted(pages.values(), key=lambda x: x.get("index", 99)):
        ii = (p.get("imageinfo") or [{}])[0]
        md = ii.get("extmetadata") or {}
        lic = (md.get("LicenseShortName") or {}).get("value", "")
        if not re.search(r"CC0|Public domain|CC BY(-SA)? \d", lic, re.I) or (ii.get("width") or 0) < 1200:
            continue
        artist = re.sub("<[^>]+>", "", (md.get("Artist") or {}).get("value", "Unknown")).strip()
        yield {"url": ii.get("thumburl") or ii.get("url"), "title": p.get("title") or "",
               "creator": artist or "Unknown", "creator_url": ii.get("descriptionurl"),
               "license": lic, "license_url": (md.get("LicenseUrl") or {}).get("value"), "page": ii.get("descriptionurl"),
               "provider": "Wikimedia Commons"}


def pexels(q):
    k = os.environ.get("PEXELS_API_KEY")
    if not k:
        return
    _, _, b = http("https://api.pexels.com/v1/search?" + urllib.parse.urlencode({"query": q, "orientation": "landscape", "per_page": 15}),
                   headers={"Authorization": k}, timeout=40)
    for p in json.loads(b).get("photos", []):
        yield {"url": p["src"]["large2x"], "title": p.get("alt") or "",
               "creator": p.get("photographer", "Unknown"), "creator_url": p.get("photographer_url"),
               "license": "Pexels licence", "license_url": "https://www.pexels.com/license/", "page": p.get("url"), "provider": "Pexels"}


def unsplash(q):
    k = os.environ.get("UNSPLASH_ACCESS_KEY")
    if not k:
        return
    _, _, b = http("https://api.unsplash.com/search/photos?" + urllib.parse.urlencode({"query": q, "orientation": "landscape", "per_page": 15}),
                   headers={"Authorization": "Client-ID " + k}, timeout=40)
    for p in json.loads(b).get("results", []):
        yield {"url": p["urls"]["regular"], "title": p.get("alt_description") or p.get("description") or "",
               "creator": p["user"]["name"], "creator_url": p["user"]["links"]["html"] + "?utm_source=tohtally&utm_medium=referral",
               "license": "Unsplash licence", "license_url": "https://unsplash.com/license", "page": p["links"]["html"], "provider": "Unsplash"}


def save_photo(raw, path):
    from PIL import Image
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    w, h = im.size
    if w < 1000:
        raise ValueError("too small")
    tw, th = w, int(w * 9 / 16)
    if th > h:
        th, tw = h, int(h * 16 / 9)
    left, top = (w - tw) // 2, (h - th) // 2
    im = im.crop((left, top, left + tw, top + th)).resize((1600, 900), Image.LANCZOS)
    im.save(path, "JPEG", quality=82, optimize=True, progressive=True)


def find_photo(query, cat, slug):
    if MOCK:
        from PIL import Image, ImageDraw
        im = Image.new("RGB", (1600, 900), (22, 163, 74)); ImageDraw.Draw(im).rectangle((80, 80, 1520, 820), outline=(255, 255, 255), width=12)
        out = IMAGES / f"{slug}.jpg"; im.save(out, "JPEG", quality=80)
        return {"file": out.name, "creator": "Test", "license": "CC0", "provider": "Test", "page": None, "creator_url": None, "license_url": None}
    safe_query = sanitize_photo_query(query, cat)
    queries = [safe_query, " ".join(safe_query.split()[:2]), {"Splitting": "friends sharing coffee", "Budgeting": "notebook pen desk",
               "Trips": "friends walking outdoors", "Home": "bright living room table", "Everyday": "two friends talking cafe",
               "Inside Tohtally": "person holding phone cafe"}.get(cat, "friends sharing coffee")]
    for q in queries:
        for source in (pexels, unsplash, openverse, commons):
            try:
                for c in source(q):
                    if not is_appropriate_photo(c, q):
                        continue
                    try:
                        _, _, raw = http(c["url"], timeout=60)
                        out = IMAGES / f"{slug}.jpg"
                        save_photo(raw, out)
                        c.pop("title", None)
                        c["file"] = out.name
                        log(f"photo: {c['provider']} / {c['creator']} / {c['license']}")
                        return c
                    except Exception as e:
                        log("skip photo:", e)
            except Exception as e:
                log(f"{source.__name__} search failed for '{q}':", e)
    return None


# ---------------------------------------------------------------- mock
def mock_draft(prompt):
    para = ("I paid for dinner last month and then spent a fortnight working out who owed what. Nobody was being difficult. "
            "We just never agreed the rules before the bill arrived, and that's where most of the awkwardness comes from. ") * 2
    body = "\n\n".join([para] * 7)
    return (f"TITLE: A fairer way to split the bill with friends\nSTANDFIRST: Most bill arguments start before the bill arrives.\n"
            f"EXCERPT: Agree the rules first and the maths takes care of itself.\nSUMMARY: Agree how you'll split before you order.\n"
            f"IMAGE_QUERY: friends sharing dinner\nIMAGE_ALT: Friends around a restaurant table.\nTAGS: splitting, restaurants, friends\n"
            f"LINKEDIN:\nMost bill arguments start before the bill arrives.\n\n{{LINK}}\n#splitting\nBODY:\n## Agree first\n\n{body}\n"
            f"SOURCES:\nMoneyHelper | https://www.moneyhelper.org.uk/\nEND", [])


# ---------------------------------------------------------------- main
def slugify(t):
    s = re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")
    return "-".join(s.split("-")[:9])[:80] or "post"


def blocks(body):
    out = []
    for chunk in re.split(r"\n\s*\n", body.strip()):
        c = " ".join(l.strip() for l in chunk.split("\n")).strip()
        if not c:
            continue
        if c.startswith("### ") or c.startswith("## "):
            out.append({"t": "h2", "x": c.lstrip("#").strip()})
        else:
            out.append({"t": "p", "x": c})
    return out


def main():
    now = dt.datetime.now(TZ)
    index = load_index()
    mode = os.environ.get("BLOG_MODE", "auto")
    if mode == "auto":
        if not due(index, now):
            return
        wait = random.randint(0, 40 * 60)          # so posts don't all land at the same minute past the hour
        log(f"waiting {wait // 60} minutes before writing")
        if not MOCK:
            time.sleep(wait)
        now = dt.datetime.now(TZ)
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key and not MOCK:
        raise SystemExit("Add GEMINI_API_KEY in Settings > Secrets and variables > Actions")
    cat, topic = pick_topic(index)
    log("topic:", cat, "/", topic)
    system = (CONFIG / "style.md").read_text() + "\n\n" + (CONFIG / "facts.md").read_text()
    model = "mock" if MOCK else gemini_model(key)

    text, grounded = gemini(key, model, system, build_prompt(cat, topic, index, now), search=False)
    d = parse(text)
    issues = problems(d)
    if issues:
        log("revising:", "; ".join(issues))
        fix = (f"Revise this draft so it follows the house style. Fix these problems: {'; '.join(issues)}. "
               f"Keep the same topic and facts. Make it read like a person wrote it.\n\n{FORMAT}\n\nDRAFT:\n{text}")
        text2, g2 = gemini(key, model, system, fix, search=False)
        try:
            d = parse(text2); grounded += g2
        except ValueError as e:
            log("revision unusable, keeping first draft:", e)
    for k in ("TITLE", "STANDFIRST", "EXCERPT", "SUMMARY", "BODY", "LINKEDIN", "IMAGE_ALT"):
        if d.get(k):
            d[k] = scrub(d[k])
    left = problems(d)
    if any("too short" in x for x in left):
        raise SystemExit("draft too short even after revision; not publishing")
    if left:
        log("published with minor issues left:", "; ".join(left))

    slug = slugify(d["TITLE"])
    if any(p["slug"] == slug for p in index):
        slug = f"{slug}-{now:%Y%m%d}"
    srcs = sources(d, grounded)
    body = strip_dead_links(d["BODY"], srcs)

    IMAGES.mkdir(exist_ok=True)
    photo = find_photo(d["IMAGE_QUERY"], cat, slug)
    if not photo:
        raise SystemExit("no usable photo found; not publishing this time (it will try again on the next run)")

    words = len(re.findall(r"\w+", body))
    post = {
        "slug": slug, "title": d["TITLE"].strip().rstrip("."), "date": now.isoformat(timespec="minutes"),
        "category": cat, "topic": topic, "excerpt": d["EXCERPT"], "standfirst": d["STANDFIRST"],
        "summary": d.get("SUMMARY", ""), "tags": [t.strip().lower() for t in d.get("TAGS", "").split(",") if t.strip()][:5],
        "read_min": max(2, round(words / 220)), "image": {**photo, "alt": d.get("IMAGE_ALT", "")},
        "body": blocks(body), "sources": srcs, "linkedin": d.get("LINKEDIN", ""), "model": model,
        "author": {"name": "Tohtally editors", "role": "Editorial team", "avatar": LOGO_IMAGE},
    }
    (POSTS / f"{slug}.json").write_text(json.dumps(post, ensure_ascii=False, indent=1))
    card = {k: post[k] for k in ("slug", "title", "date", "category", "topic", "excerpt", "read_min", "tags")}
    card["image"] = {k: photo.get(k) for k in ("file", "creator", "license", "provider")}
    card["image"]["alt"] = post["image"]["alt"]
    index.insert(0, card)
    (POSTS / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1))
    log("published:", slug)
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"slug={slug}\ntitle={post['title']}\nurl={SITE}/blog?p={slug}\n")


if __name__ == "__main__":
    main()
