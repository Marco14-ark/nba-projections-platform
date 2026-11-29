"""Freely licensed player photos, matched by the official NBA personId (never by name).

Wikidata: people with "NBA.com player ID" (P3647) and an image (P18) -> Wikimedia Commons file.
Commons API: thumbnail URL + license + author for each file; only free licenses are kept
(CC0, CC BY, CC BY-SA, public domain). Images are not downloaded or re-hosted: the page shows the
Commons thumbnail with its author and license (attribution required by CC BY / BY-SA).
  python scripts/media/player_photos.py OUT_DIR [--ids ids.txt] [--max-age-h 24]
Writes OUT_DIR/photos.json: {generated_at, source, players: {P<personId>: {thumb, page, author, license, license_url}}}"""
import html, json, os, re, sys, time
from datetime import datetime, timezone
import requests

UA = {"User-Agent": "nba-projections-platform/1.0 (https://github.com/Marco14-ark/nba-projections-platform)"}
SPARQL = "https://query.wikidata.org/sparql"
COMMONS = "https://commons.wikimedia.org/w/api.php"
FREE = re.compile(r"^(cc0|cc[ -]by(-sa)?([ -][0-9.]+)?|public domain|pd\b|pd-)", re.I)


def wikidata_images():
    q = "SELECT ?nba ?img WHERE { ?p wdt:P3647 ?nba ; wdt:P18 ?img . }"
    r = requests.get(SPARQL, params={"query": q, "format": "json"}, headers=UA, timeout=60)
    r.raise_for_status()
    out = {}
    for b in r.json()["results"]["bindings"]:
        fn = requests.utils.unquote(b["img"]["value"].rsplit("/", 1)[-1])
        out.setdefault(f"P{b['nba']['value']}", fn)          # first image per player
    return out


def commons_info(files, width=256):
    info = {}
    files = sorted(set(files))
    for i in range(0, len(files), 50):
        chunk = files[i:i + 50]
        r = requests.get(COMMONS, params={"action": "query", "format": "json", "prop": "imageinfo", "iiprop": "url|extmetadata",
                                          "iiurlwidth": width, "titles": "|".join("File:" + f for f in chunk)}, headers=UA, timeout=60)
        r.raise_for_status()
        q = r.json().get("query", {})
        norm = {n["to"]: n["from"] for n in q.get("normalized", [])}
        for pg in q.get("pages", {}).values():
            ii = (pg.get("imageinfo") or [None])[0]
            if not ii:
                continue
            md = ii.get("extmetadata") or {}
            lic = (md.get("LicenseShortName") or {}).get("value", "")
            if not FREE.search(lic.strip()):
                continue
            author = html.unescape(re.sub(r"<[^>]+>", "", (md.get("Artist") or {}).get("value", ""))).strip()[:120]
            title = norm.get(pg["title"], pg["title"])
            info[title.split(":", 1)[1].replace("_", " ")] = {"thumb": ii.get("thumburl"), "page": ii.get("descriptionurl"),
                                                              "author": author or "Wikimedia Commons contributor", "license": lic,
                                                              "license_url": (md.get("LicenseUrl") or {}).get("value")}
        time.sleep(0.5)
    return info


def main():
    out_dir = sys.argv[1]
    os.makedirs(out_dir, exist_ok=True)
    out_p = os.path.join(out_dir, "photos.json")
    max_age = float(sys.argv[sys.argv.index("--max-age-h") + 1]) if "--max-age-h" in sys.argv else 24
    if os.path.exists(out_p):
        prev = json.load(open(out_p))
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(prev["generated_at"])).total_seconds() / 3600
        if age < max_age:
            print(json.dumps({"state": "FRESH", "age_h": round(age, 1), "players": len(prev["players"])}))
            return
    wanted = None
    if "--ids" in sys.argv:
        wanted = {l.strip() for l in open(sys.argv[sys.argv.index("--ids") + 1]) if l.strip()}
    if "--from-state" in sys.argv:                    # current players: official rosters + recently projected players
        import glob, sqlite3
        D = sys.argv[sys.argv.index("--from-state") + 1]
        wanted = set()
        for f in sorted(glob.glob(os.path.join(D, "live", "bundle_*.json")), reverse=True)[:1]:
            wanted |= {f"P{r['PLAYER_ID']}" for r in (json.load(open(f)).get("rosters") or [])}
        c = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
        wanted |= {r[0] for r in c.execute("""SELECT DISTINCT player_id FROM prop_forecasts WHERE snapshot_id IN
                    (SELECT snapshot_id FROM forecast_snapshots WHERE created_at >= datetime('now','-21 days'))""")}
    imgs = wikidata_images()
    if wanted is not None:
        imgs = {k: v for k, v in imgs.items() if k in wanted}
    meta = commons_info(imgs.values())
    players = {}
    for pid, fn in imgs.items():
        m = meta.get(fn.replace("_", " "))
        if m and m["thumb"]:
            players[pid] = m
    json.dump({"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "source": "Wikidata P3647 (NBA.com player ID) + P18 image; Wikimedia Commons free licenses only",
               "players": players}, open(out_p, "w"), separators=(",", ":"))
    print(json.dumps({"state": "UPDATED", "candidates": len(imgs), "free_licensed": len(players)}))


if __name__ == "__main__":
    main()
