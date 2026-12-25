"""Collects new stories for Burst into site/finds.json, using only rules, no AI.

Indies come from Steam's own search (dates, reviews, tags). News headlines come from the feeds in
rules.json and count only if they are newer than the edition in site/news.json. Leaks are left to
the full edition, because a rule can't judge whether a source is credible.
If a source fails, its last collected stories are kept from the live site.
"""
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
UTC = dt.timezone.utc
STORE = "https://store.steampowered.com"
INDIE = 492
# Steam tags behind each genre in the app's drop-down (GENRES in site/index.html).
GENRES = {
    "Action": ["Action"], "Adventure": ["Adventure"], "Co-op": ["Co-op", "Online Co-Op", "Local Co-Op"],
    "Cozy": ["Cozy"], "Deckbuilder": ["Deckbuilding", "Card Battler", "Roguelike Deckbuilder"],
    "Horror": ["Horror", "Psychological Horror", "Survival Horror"], "Idle": ["Idler", "Clicker"],
    "Metroidvania": ["Metroidvania"], "Platformer": ["Platformer", "2D Platformer", "3D Platformer", "Puzzle Platformer", "Precision Platformer"],
    "Puzzle": ["Puzzle", "Puzzle Platformer"], "Roguelike": ["Roguelike", "Roguelite", "Action Roguelike", "Roguelike Deckbuilder"],
    "RPG": ["RPG", "Action RPG", "JRPG", "Strategy RPG", "Party-Based RPG"], "Shooter": ["Shooter", "FPS", "Third-Person Shooter", "Top-Down Shooter", "Looter Shooter", "Hero Shooter"],
    "Simulation": ["Simulation", "Life Sim", "Farming Sim", "Colony Sim"], "Story-rich": ["Story Rich", "Visual Novel"],
    "Strategy": ["Strategy", "RTS", "Turn-Based Strategy", "Tower Defense", "Grand Strategy"], "Survival": ["Survival", "Survival Horror", "Open World Survival Craft"],
}
TAG_IDS = {
    "Action": 19, "Adventure": 21, "Co-op": 1685, "Cozy": 97376, "Deckbuilder": 32322, "Horror": 1667, "Idle": 615955,
    "Metroidvania": 1628, "Platformer": 1625, "Puzzle": 1664, "Roguelike": 1716, "RPG": 122, "Shooter": 1774,
    "Simulation": 599, "Story-rich": 1742, "Strategy": 9, "Survival": 1662,
}


def get(url, tries=3):
    for n in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (compatible; news-collector/1.0)",
                "Accept-Language": "en-US,en;q=0.9",
                "Cookie": "birthtime=283996801; mature_content=1; wants_mature_content=1; Steam_Language=english"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except Exception as e:
            if n == tries - 1:
                raise RuntimeError(f"{url}: {e}") from e
            time.sleep(4 * (n + 1))


def clean(text, limit):
    text = html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(text or "")))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[:end + 1] if end > 60 else cut.rsplit(" ", 1)[0].rstrip(",;:- ") + "…"


# ---------- Steam ----------
def rows(start, **query):
    q = {"query": "", "start": start, "count": 100, "category1": 998, "infinite": 1, "cc": "us", "l": "english", **query}
    body = json.loads(get(f"{STORE}/search/results/?{urllib.parse.urlencode(q)}"))["results_html"]
    out = []
    for a in re.findall(r"<a href=\"https://store\.steampowered\.com/app/.*?</a>", body, re.S):
        def find(pattern):
            m = re.search(pattern, a, re.S)
            return html.unescape(m[1].strip()) if m else ""
        try:
            date = dt.datetime.strptime(find(r"search_released[^>]*>\s*(.*?)\s*<"), "%b %d, %Y").date()
        except ValueError:
            continue  # "Coming soon", "Q1 2027" and the like
        out.append({"id": find(r'data-ds-appid="(\d+)"'), "date": date,
                    "review": re.match(r"((?:Very|Overwhelmingly) Positive)<br>(\d+)% of the ([\d,]+)", find(r'data-tooltip-html="(.*?)"'))})
    return out


def game(row):
    d = json.loads(get(f"{STORE}/api/appdetails?appids={row['id']}&cc=us&l=english"))[row["id"]]
    time.sleep(1.5)  # Steam allows about 200 of these in 5 minutes
    if not d.get("success"):
        return None
    d = d["data"]
    adult = {3, 4} & set((d.get("content_descriptors") or {}).get("ids") or [])
    if d.get("type") != "game" or adult or "English" not in (d.get("supported_languages") or ""):
        return None
    page = get(f"{STORE}/app/{row['id']}/?l=english").decode("utf-8", "replace")
    tags = {html.unescape(t).strip() for t in re.findall(r'class="app_tag"[^>]*>\s*([^<]+?)\s*<', page)}
    text = clean(d.get("short_description"), 260)
    if not text:
        return None
    price = "Free" if d.get("is_free") else (d.get("price_overview") or {}).get("final_formatted")
    facts = [price] if price else []
    if any(g.get("description") == "Early Access" for g in d.get("genres") or []):
        facts.append("Early Access")
    if row["review"]:
        facts.append(f"{row['review'][1]}, {row['review'][2]}% of {row['review'][3]} reviews")
    url = f"{STORE}/app/{row['id']}/"
    return {"title": d["name"].strip(), "url": url, "date": row["date"].isoformat(), "facts": facts, "text": text, "trailer": url,
            "image": d["header_image"], "genres": [g for g, names in GENRES.items() if tags & set(names)]}


def indies(today, known):
    picks = {}
    for start in range(0, 1500, 100):  # newest first, back to about a week ago
        page = rows(start, tags=INDIE, sort_by="Released_DESC")
        for r in page:
            if 0 <= (today - r["date"]).days <= 8 and r["review"]:
                picks.setdefault(r["id"], r)
        if not page or min(r["date"] for r in page) < today - dt.timedelta(days=8):
            break
    out_now = sorted(picks.values(), key=lambda r: -int(r["review"][3].replace(",", "")))[:40]
    soon = {}
    for tag in TAG_IDS.values():  # most wishlisted upcoming games of each genre
        due = [r for r in rows(0, tags=f"{INDIE},{tag}", filter="popularwishlist") if 0 <= (r["date"] - today).days <= 14]
        for r in due[:4]:
            if r["id"] not in picks:
                soon.setdefault(r["id"], {**r, "review": None})
    print(f"Steam: {len(picks)} out with great reviews, {len(soon)} due soon")
    found = [g for r in [*out_now, *soon.values()] if f"{STORE}/app/{r['id']}/" not in known for g in [game(r)] if g]
    return found


# ---------- news feeds ----------
def feed(topic, rules, since, known, last):
    """Feeds only reach back a few days, so stories collected earlier are carried over until the next edition."""
    r, out, errors = rules[topic], [], 0
    yes, no, never = (re.compile(x.replace("{series}", rules["series"]), re.I) for x in (r["any"], r["none"], rules["never"]))
    also = re.compile(r["also"], re.I) if "also" in r else None  # wanted even though "never" matches
    for label, url in r["feeds"]:
        try:
            entries = ET.fromstring(get(url)).findall("./channel/item")
        except Exception as e:
            errors += 1
            print(f"::warning::{topic}: {label} failed: {e}")
            continue
        kept = 0
        for e in entries:
            title, link = clean(e.findtext("title"), 120), (e.findtext("link") or "").strip().split("?")[0]
            when = parsedate_to_datetime(e.findtext("pubDate"))
            text = clean(re.sub(r"<p>The post .*", "", e.findtext("description") or "", flags=re.S), 240)
            fits = yes.search(title) and not no.search(title) and (not never.search(title) or also and also.search(title))
            if os.environ.get("SHOW"):
                print(f"  {'+' if fits else '-'} {when:%m-%d %H:%M} {title}")
            if fits and text and when > since and link.startswith("https://") and link not in known:
                kept += 1
                out.append({"title": title, "date": when.date().isoformat(), "at": when.isoformat(), "facts": [], "text": text,
                            "links": [{"label": label, "url": link}]})
        print(f"{topic}: {label}: {len(entries)} stories, {kept} kept")
    if errors == len(r["feeds"]):
        raise RuntimeError("every feed failed")
    have = {i["links"][0]["url"] for i in out} | known
    out += [i for i in last if i["links"][0]["url"] not in have and dt.datetime.fromisoformat(i["at"]) > since]
    return sorted(out, key=lambda i: dt.datetime.fromisoformat(i["at"]), reverse=True)[:12]


def main():
    now = dt.datetime.now(UTC)
    news = json.loads((SITE / "news.json").read_text())
    rules = json.loads((ROOT / "collector/rules.json").read_text())
    since = dt.datetime.fromisoformat(news["updated"].replace("Z", "+00:00"))
    known = set(news.get("skip", []))
    for t in news["topics"]:
        for g in t["groups"]:
            for i in g["items"]:
                known |= {i.get("url"), *(l["url"].split("?")[0] for l in i.get("links", []))}
    try:
        last = json.loads(get(os.environ["LIVE"] + "finds.json", 1)) if os.environ.get("LIVE") else {}
    except Exception:
        last = {}
    topics, failed = {}, []
    jobs = {"steam-indies": lambda: indies(now.date(), known)}
    jobs |= {t: (lambda t=t: feed(t, rules, since, known, (last.get("topics") or {}).get(t, []))) for t in ("nintendo", "playstation", "xbox", "big-releases", "updates-dlc")}
    for name, job in jobs.items():
        try:
            topics[name] = job()
        except Exception as e:
            print(f"::warning::{name} failed: {e}")
            failed.append(name)
            topics[name] = (last.get("topics") or {}).get(name, [])
    (SITE / "finds.json").write_text(json.dumps({"checked": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "failed": failed, "topics": topics}, ensure_ascii=False, indent=1))
    print({k: len(v) for k, v in topics.items()}, "failed:", failed)
    if len(failed) == len(jobs):
        sys.exit("nothing could be collected")


main()
