"""Adds a picture to every story, and Steam's player reviews to every game that is on Steam.

A story with "url" is about a game, so the picture comes from the game's page. Any other story is an
article and gets the picture its publisher shares for links (og:image). Pictures stay on the sites they
come from; Burst only links to them. The job writes to the published copy, never to the repository.
"""
import html
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

STEAM = re.compile(r"https://store\.steampowered\.com/app/(\d+)")
DULL = re.compile(r"logo|social-share|placeholder|favicon|default[-_.]|avatar", re.I)


def fetch(url, size):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; news-collector/1.0)", "Accept-Language": "en-US,en;q=0.9", "Accept": "*/*",
        "Cookie": "birthtime=283996801; mature_content=1; wants_mature_content=1" if STEAM.match(url) else ""})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.headers.get("Content-Type", ""), r.read(size).decode("utf-8", "replace")


def shared_picture(page, base):
    for want in ("og:image:secure_url", "og:image", "twitter:image", "twitter:image:src"):
        for tag in re.findall(r"<meta\b[^>]*>", page):
            if re.search(rf"""(?:property|name)\s*=\s*["']?{want}["'\s>]""", tag):
                m = re.search(r"""content\s*=\s*(?:"([^"]+)"|'([^']+)')""", tag)
                src = urllib.parse.urljoin(base, html.unescape(m[1] or m[2]).strip()) if m else ""
                src = re.sub(r"^http:", "https:", src)
                if src.startswith("https://") and not DULL.search(src.rsplit("/", 1)[-1]):
                    return src
    return ""


def player_reviews(page):
    row = re.search(r'data-tooltip-html="(\d+)% of the ([\d,]+) user reviews (?:in your language|for this game)[^"]*"[^>]*itemprop="aggregateRating"(.{0,1500})', page, re.S)
    word = row and re.search(r'itemprop="description">([^<]+)<', row[3])
    return [word[1].strip(), int(row[1]), int(row[2].replace(",", ""))] if word else None


def look(url):
    """The picture and reviews on one page. Steam pages are read fresh, since reviews change."""
    try:
        page = fetch(url, 3_000_000)[1]
        src = shared_picture(page, url)
        if src and not fetch(src, 2000)[0].startswith("image/"):
            raise ValueError("its picture doesn't load")
        return url, src, player_reviews(page) if STEAM.match(url) else None, "" if src else "no picture"
    except Exception as e:
        return url, "", None, str(e)


def add(items, seen):
    """`seen` holds pictures found earlier, by page address."""
    def pages(i):
        return ([("Game page", i["url"])] if i.get("url") else []) + [(l["label"], l["url"]) for l in i.get("links", []) if l["url"] != i.get("url")]
    items = [i for i in items if not i.get("trailer")]
    found, reviews, waiting = dict(seen), {}, items
    for step in range(4):  # first each story's main page, then the next link for those without a picture
        todo = {p[step][1] for i in waiting if len(p := pages(i)) > step and (p[step][1] not in found or STEAM.match(p[step][1]))}
        with ThreadPoolExecutor(6) as pool:
            for url, src, rating, problem in pool.map(look, sorted(todo)):
                if src:
                    found[url] = src
                if rating:
                    reviews[url] = rating
                if problem:
                    print(f"  no picture from {url}: {problem}")
        waiting = [i for i in waiting if not any(u in found for _, u in pages(i)[:step + 1])]
    for i in items:
        i.pop("pic", None), i.pop("players", None)
        hit = next(((label, u) for label, u in pages(i) if u in found), None)
        if hit:
            i["pic"] = {"src": found[hit[1]], "url": hit[1], "label": hit[0]}
        if i.get("url") in reviews:
            i["players"] = reviews[i["url"]]
    print(f"Pictures: {sum('pic' in i for i in items)} of {len(items)} stories, {len(reviews)} with player reviews")


def known(*editions):
    return {i["pic"]["url"]: i["pic"]["src"] for items in editions for i in items if i.get("pic") and not DULL.search(i["pic"]["src"].rsplit("/", 1)[-1])}
