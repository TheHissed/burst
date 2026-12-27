// Reads what a public Steam profile shares and hands it to Burst. It keeps nothing.
// Everyone who uses Burst shares one key, and Steam allows 100,000 calls a day. A reading takes up to 4,
// so wrangler.toml limits readings per minute for each person and for everyone together.
// STEAM_API_KEY is a secret set in Cloudflare. It never belongs in this repository.
const APP = "https://thehissed.github.io";

export default {
  async fetch(request, env) {
    const headers = { "Access-Control-Allow-Origin": APP, Vary: "Origin", "Content-Type": "application/json", "Cache-Control": "no-store" };
    const reply = (status, body) => new Response(JSON.stringify(body), { status, headers });
    if (request.method !== "GET" || request.headers.get("Origin") !== APP) return reply(403, { error: "only Burst can use this" });
    const name = new URL(request.url).searchParams.get("profile") || "";
    if (!/^[\w-]{2,64}$/.test(name)) return reply(400, { error: "not a profile" });
    const who = request.headers.get("CF-Connecting-IP") || "unknown";
    if (!(await env.PERSON.limit({ key: who })).success || !(await env.EVERYONE.limit({ key: "all" })).success) return reply(429, { error: "too many readings" });
    const steam = async (path, query) => {
      const r = await fetch(`https://api.steampowered.com/${path}/?${new URLSearchParams({ ...query, key: env.STEAM_API_KEY })}`);
      if (!r.ok) throw new Error(`Steam answered ${r.status}`); // the address holds the key, so it stays out of the message
      return (await r.json()).response || {};
    };
    try {
      let id = name;
      if (!/^7656119\d{10}$/.test(name)) id = (await steam("ISteamUser/ResolveVanityURL/v1", { vanityurl: name })).steamid;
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
      return reply(502, { error: e.message });
    }
  },
};
