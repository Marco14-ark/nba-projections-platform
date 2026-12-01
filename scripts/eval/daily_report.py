"""Per-NBA-date report (V26), generated automatically after each date's games are over. Never overwritten.

  python scripts/eval/daily_report.py REPORTS_DIR [--days 4]

For every ET date whose last game tipped more than 6 h ago (within the last N days): reports/<date>.json with
  1 games projected / evaluated, 2 best hits and biggest errors, 3 player props and game markets,
  4 over/under vs real pregame quotes, 5 Champion vs challengers (pairwise, that date only), 6 starters right/wrong,
  7 ledger and data sources, 8 problems detected and actions needed.
If the date's numbers change later (a late verified box, a settlement), the new version is written as
<date>.r2.json, .r3.json ... and the earlier files stay untouched. index.json lists every file."""
import glob, hashlib, json, os, sqlite3, sys, tempfile
from datetime import datetime, timedelta, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "eval"))

D = os.environ.get("NBA_DATA_DIR", "/home/claude/data")


def _load(p):
    return json.load(open(p)) if os.path.exists(p) else None


def report_for(date, now):
    import performance_report as PR
    import starters_audit as SA
    from nba_platform.results.prospective_eval import evaluate
    with tempfile.NamedTemporaryFile(suffix=".json") as t:
        w = PR.main(t.name, date, date)["windows"]["custom"]
    props = {m: {k: v.get(k) for k in ("n", "mae", "bias_proj_minus_real", "cover80", "status")} for m, v in w["props"].items()}
    st_rows = [r for r in SA.audit(D) if r["date"] == date and r["is_last"]]
    st = SA.summarize(st_rows)["overall_last_snapshot"] if st_rows else None
    pairs = evaluate(D, only_dates={date})["challengers"]
    health = _load(os.path.join(D, "..", "web", "data", "health.json")) or _load(os.path.join(os.path.dirname(D), "web", "data", "health.json"))
    lu = _load(os.path.join(D, "odds", "lineups_status.json")) or {}
    sc = _load(os.path.join(D, "odds", "scores_status.json")) or {}
    alt = _load(os.path.join(D, "odds", "alt_results_status.json")) or {}
    lck = [json.loads(l) for l in open(os.path.join(D, "live", "ledger_checks.jsonl")) if l.strip()] if os.path.exists(os.path.join(D, "live", "ledger_checks.jsonl")) else []
    g = w["games"]
    problems = []
    if g["with_verified_result"] < g["scheduled"]:
        problems.append({"problem": f"{g['scheduled'] - g['with_verified_result']} partido(s) sin resultado verificado",
                         "action": "el ciclo reintenta la puntuación y el box score automáticamente"})
    if g["with_player_box"] < g["with_verified_result"]:
        problems.append({"problem": f"{g['with_verified_result'] - g['with_player_box']} partido(s) sin box de jugadores (props pendientes)",
                         "action": "se aceptan cuando el box de Highlightly coincide con el marcador independiente"})
    if g["with_real_quotes_before_tip"] < g["scheduled"]:
        problems.append({"problem": f"{g['scheduled'] - g['with_real_quotes_before_tip']} partido(s) sin cuotas reales antes del inicio",
                         "action": "presupuesto diario de The Odds API / ventana de props; ver la causa por partido en la página"})
    up = w["updates"]
    if up["refresh_failed"]:
        problems.append({"problem": f"{up['refresh_failed']} refresco(s) fallido(s)", "action": "revisar refresh_errors en el log del ciclo"})
    if sum(up["windows_missed"].values()):
        problems.append({"problem": f"ventanas perdidas 90/30/15: {up['windows_missed']}", "action": "el temporizador y el watchdog reintentan; se registra incidente"})
    if up.get("injury_news_not_incorporated_before_tip_games"):
        problems.append({"problem": f"{up['injury_news_not_incorporated_before_tip_games']} partido(s) con lesiones sin incorporar al inicio",
                         "action": "revisar fallos de refresco de esa fecha"})
    # current system health is a snapshot of the moment the report is written (section 7), not a fact of that date
    return {"date": date, "generated_at": now.isoformat(timespec="seconds"),
            "rule": "último snapshot pregame publicado de cada partido contra resultados verificados; nada posterior al inicio se usa para el pronóstico",
            "1_games": {**g, "evaluated_game_markets": w["game_markets"].get("n", 0)},
            "2_best_hits": w.get("best_hits", []), "2_biggest_errors": w.get("top_errors", [])[:10],
            "3_player_props": props, "3_game_markets": w["game_markets"],
            "4_over_under": {"all_props": w["ou_all_props"], "by_market": w["ou"], "probability_bands": w.get("ou_probability_bands")},
            "5_champion_vs_challengers": pairs,
            "6_starters": {"summary": st, "errors": [e | {"team": r["team"]} for r in st_rows for e in r["errors"]][:20],
                           "note": "titulares reales: box oficial o quinteto post-partido de Highlightly verificado contra el oficial"},
            "7_ledger_and_sources": {"ledger_checks_today": [x for x in lck if x.get("at", "")[:10] >= date], "lineups": {k: lu.get(k) for k in ("pregame", "verification_postgame", "errors", "used_today_calls")},
                                     "scores": {k: sc.get(k) for k in ("state", "still_pending", "verification")},
                                     "results_provider": {k: (alt.get("providers") or {}).get("highlightly", {}).get(k) for k in ("state", "validation")}},
            "8_problems_and_actions": problems,
            "system_health_when_written": [{"code": i["code"], "detail": i["detail"]} for i in (health or {}).get("issues") or []]}


def main(out_dir, days=4):
    os.makedirs(out_dir, exist_ok=True)
    now = datetime.now(timezone.utc)
    P = sqlite3.connect(f"file:{os.path.join(D, 'live', 'prospective.db')}?mode=ro", uri=True)
    dates = [r[0] for r in P.execute("SELECT game_date_et, MAX(tip_utc) FROM games WHERE game_date_et >= ? GROUP BY game_date_et HAVING MAX(tip_utc) <= ?",
                                     ((now - timedelta(days=days)).date().isoformat(), (now - timedelta(hours=6)).isoformat()))]
    P.close()
    written = []
    for d in dates:
        rep = report_for(d, now)
        # only facts of that date decide a new revision (sources/ledger/health status are a snapshot of the moment)
        body = {k: v for k, v in rep.items() if k not in ("generated_at", "7_ledger_and_sources", "system_health_when_written")}
        digest = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
        existing = sorted(glob.glob(os.path.join(out_dir, f"{d}*.json")))
        if existing:
            last = json.load(open(existing[-1]))
            if last.get("content_sha256") == digest:
                continue                                    # nothing new for that date
            path = os.path.join(out_dir, f"{d}.r{len(existing) + 1}.json")
        else:
            path = os.path.join(out_dir, f"{d}.json")
        if os.path.exists(path):
            raise SystemExit(f"refusing to overwrite {path}")
        rep["content_sha256"] = digest
        rep["revision"] = len(existing) + 1
        json.dump(rep, open(path, "w"), indent=1, default=str)
        written.append(os.path.basename(path))
    idx = sorted(os.path.basename(p) for p in glob.glob(os.path.join(out_dir, "2*.json")))
    json.dump({"generated_at": now.isoformat(timespec="seconds"), "files": idx}, open(os.path.join(out_dir, "index.json"), "w"), indent=1)
    return written


if __name__ == "__main__":
    a = sys.argv[1:]
    print(json.dumps({"written": main(a[0], int(a[a.index("--days") + 1]) if "--days" in a else 4)}))
