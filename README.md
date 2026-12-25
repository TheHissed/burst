# Burst

A bubble-themed gaming news app that installs from the browser and works offline.

- `site/` is the app. `news.json` holds the full edition, written every 3 days.
- `collector/` finds new stories every 4 hours with plain rules: indies from Steam's search, headlines from the feeds in `rules.json`. The app loads them when you refresh.
- `.github/workflows/site.yml` runs the collector and publishes `site/`.

The red tank (Swap) searches live from the phone: Bing's news feed read through rss2json.com, plus Wikipedia. No key is needed.
