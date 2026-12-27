// Reads what a public Steam profile shares, or the picture of a news article, and hands it to Burst. It keeps nothing.
// Everyone who uses Burst shares one key, and Steam allows 100,000 calls a day. A reading takes up to 4,
// so Counter allows 20,000 readings a day, 20 a minute, and 5 a minute for each person.
// STEAM_API_KEY is a secret set in Cloudflare. It never belongs in this repository.
import { DurableObject } from "cloudflare:workers";

const APP = "https://thehissed.github.io";

// The one counter for the whole world. Addresses stay in memory for a minute at most; only the day's total is saved.
export class Counter extends DurableObject {
  minute = 0;
  people = new Map();
  async allow(who, each = 5, all = 20, daily = 20000) {
    const now = Date.now(), minute = Math.floor(now / 6e4), day = Math.floor(now / 864e5);
    if (minute !== this.minute) { this.minute = minute; this.people.clear(); this.total = 0; }
    const mine = this.people.get(who) || 0;
    if (mine >= each || this.total >= all) return false;
    this.people.set(who, mine + 1);
    this.total++;
    let today = this.ctx.storage.kv.get("today");
    if (today?.day !== day) today = { day, count: 0 };
    if (today.count >= daily) return false;
    this.ctx.storage.kv.put("today", { day, count: today.count + 1 });
    return true;
  }
}

// Steam slows down name lookups before anything else. The public profile page holds the same number.
async function lookup(name) {
  const r = await fetch(`https://steamcommunity.com/id/${name}/?xml=1`);
  if (!r.ok) throw new Error(`Steam answered ${r.status}`);
  return (await r.text()).match(/<steamID64>(\d{17})</)?.[1];
}

// The picture a news article shares for links to it. Only its address is read, from the top of the page.
async function picture(page) {
  let url;
  try { url = new URL(page); } catch { return ""; }
  if (url.protocol !== "https:" || url.port || !/\.[a-z]{2,}$/i.test(url.hostname) || /\.workers\.dev$/i.test(url.hostname)) return "";
  const r = await fetch(url, { headers: { "User-Agent": "Mozilla/5.0 (compatible; news-collector/1.0)", Accept: "text/html" }, signal: AbortSignal.timeout(8000) });
  if (!r.ok || !/html/.test(r.headers.get("Content-Type") || "")) return "";
  const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
  let text = "";
  while (text.length < 4e5 && !text.includes("</head>")) {
    const { done, value } = await reader.read();
    if (done) break;
    text += value;
  }
  reader.cancel().catch(() => {});
  for (const want of ["og:image", "twitter:image"])
    for (const [tag] of text.matchAll(/<meta\b[^>]*>/gi)) {
      if (!new RegExp(`(?:property|name)\\s*=\\s*["']?${want}(?::secure_url|:src)?["'\\s>]`, "i").test(tag)) continue;
      const m = tag.match(/content\s*=\s*(?:"([^"]+)"|'([^']+)')/i);
      try {
        const src = new URL((m[1] || m[2]).replace(/&amp;/g, "&").replace(/^http:/, "https:"), r.url || url);
        if (src.protocol === "https:" && !/logo|placeholder|favicon|avatar/i.test(src.pathname.split("/").pop())) return src.href;
      } catch {}
    }
  return "";
}

export default {
  async fetch(request, env) {
    const headers = { "Access-Control-Allow-Origin": APP, Vary: "Origin", "Content-Type": "application/json", "Cache-Control": "no-store" };
    const reply = (status, body) => new Response(JSON.stringify(body), { status, headers });
    if (request.method !== "GET" || request.headers.get("Origin") !== APP) return reply(403, { error: "only Burst can use this" });
    const asked = new URL(request.url).searchParams, who = request.headers.get("CF-Connecting-IP") || "unknown";
    if (asked.has("picture")) {
      if (!(await env.COUNTER.getByName("pictures").allow(who, 20, 100, 30000).catch(() => false))) return reply(429, { error: "too many pictures" });
      return reply(200, { src: await picture(asked.get("picture")).catch(() => "") });
    }
    const name = asked.get("profile") || "";
    if (!/^[\w-]{2,64}$/.test(name)) return reply(400, { error: "not a profile" });
    const allowed = (await env.PERSON.limit({ key: who })).success && (await env.COUNTER.getByName("all").allow(who).catch(() => false));
    if (!allowed) return reply(429, { error: "too many readings" });
    const steam = async (path, query) => {
      const r = await fetch(`https://api.steampowered.com/${path}/?${new URLSearchParams({ ...query, key: env.STEAM_API_KEY })}`);
      if (!r.ok) throw new Error(`Steam answered ${r.status}`); // the address holds the key, so it stays out of the message
      return (await r.json()).response || {};
    };
    try {
      let id = name;
      if (!/^7656119\d{10}$/.test(name)) id = await steam("ISteamUser/ResolveVanityURL/v1", { vanityurl: name }).then((r) => r.steamid, () => lookup(name));
      if (!id) return reply(404, { error: "no such profile" });
      const [people, owned, wishlist] = await Promise.all([
        steam("ISteamUser/GetPlayerSummaries/v2", { steamids: id }),
        steam("IPlayerService/GetOwnedGames/v1", { steamid: id, include_played_free_games: "1" }),
        steam("IWishlistService/GetWishlist/v1", { steamid: id }).catch(() => ({})),
      ]);
      if (!people.players?.length) return reply(404, { error: "no such profile" });
      const games = (owned.games || []).map((g) => [g.appid, Math.round(g.playtime_forever / 6) / 10, Math.round((g.playtime_2weeks || 0) / 6) / 10]);
      return reply(200, {
        name: people.players[0].personaname,
        games: games.sort((a, b) => b[1] - a[1]).slice(0, 1500),
        wishlist: (wishlist.items || []).map((w) => w.appid).slice(0, 300),
      });
    } catch (e) {
      return reply(e.message.endsWith(" 429") ? 429 : 502, { error: e.message });
    }
  },
};
