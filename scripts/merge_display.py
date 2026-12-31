"""V44 public display: STACK_V17_BOX_VOLUME as the main EXPERIMENTAL projection, the Champion intact as fallback.

  python scripts/merge_display.py CHAMPION_DIR V17_DIR OUT_DIR [V17_CHECK_JSON]

Both inputs are complete exports of frozen snapshots (export_web.py; the V17 one with EXPORT_STACK, read-only). Nothing is
recomputed and no number is adjusted: every game page is ONE model's own snapshot, never a mix.

Per game, V17 is shown only if ALL hold, otherwise the Champion is shown with the reason:
  * the V17 export ran and passed its own validation (check_web_export against the V17 DB);
  * V17 has a game page with a pregame snapshot (created before tip) and full distributions;
  * that snapshot used the SAME information as the Champion's snapshot shown for the game: identical official statuses,
    available players and confirmed fives for the game (`info_fp`; the INJURY input hash also carries each model's own
    fitted play rates, so it is not a comparison of information).
For V17 pages no quote is labelled VALOR (the model is not validated): VALUE decisions become NO BET with the blocker
MODEL_NOT_VALIDATED. Results, performance, diagnostics, ledgers and every aggregate stay the Champion's. The complete
Champion export is also published under OUT/champion/ so the page can switch models. Rollback: skip this step (or set
DISPLAY_MODEL=CHAMPION) and the Champion export is published as before."""
from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime, timezone

V17 = "STACK_V17_BOX_VOLUME"
LABEL_V17 = "V17 experimental — validación en curso"
LABEL_CH = "Champion (respaldo)"
# V47: the same merge for any shadow (MERGE_MODEL / MERGE_STACK / MERGE_LABEL). With a BASE_DIR (an earlier merge, e.g. the
# V17 view) a game the shadow cannot show keeps the base's model (the last working one) instead of dropping to the Champion.
MODELS = {"V17": (V17, LABEL_V17), "V14": ("STACK_V14_USAGE", "V14 experimental (uso reciente) — validación en curso"),
          # V52: main experimental model since 2026-12-11 (owner's authorization); per game V18-B -> V14 -> V17 -> Champion
          "V18B": ("STACK_V18B_ROLE", "V18-B experimental (prior por rol) — principal, autorizado; validación en curso")}


def load(p):
    try:
        return json.load(open(p))
    except Exception:                            # noqa: BLE001
        return None


def demote_value(rows):
    n = 0
    for o in rows or []:
        if o.get("decision") == "VALUE":
            o["decision"] = "NO_BET"
            o["research"] = False
            o["blockers"] = list(o.get("blockers") or []) + ["MODEL_NOT_VALIDATED"]
            n += 1
    return n


def main(ch_dir, v_dir, out_dir, check_path=None, base_dir=None):
    model = os.environ.get("MERGE_MODEL", "V17").upper()
    stack, label = MODELS.get(model, (os.environ.get("MERGE_STACK", ""), os.environ.get("MERGE_LABEL", model)))
    mode = os.environ.get("DISPLAY_MODEL", model).upper()
    if os.path.exists(out_dir):
        shutil.rmtree(out_dir)
    shutil.copytree(base_dir or ch_dir, out_dir, ignore=shutil.ignore_patterns("champion", "v17", "v14"))   # base: Champion export (or earlier merge)
    if os.environ.get("MERGE_CHAMPION_COPY", "1") == "1":
        shutil.copytree(ch_dir, os.path.join(out_dir, "champion"))
    slate = load(os.path.join(out_dir, "slate.json")) or {"games": []}
    v_ok, why_all = True, None
    if mode != model:
        v_ok, why_all = False, "visualización fijada en el Champion (DISPLAY_MODEL)"
    elif not os.path.isdir(os.path.join(v_dir, "games")):
        v_ok, why_all = False, f"la exportación de {model} no se generó en este ciclo"
    else:
        chk = load(check_path) if check_path else None
        if check_path and (chk is None or chk.get("n_problems")):
            v_ok, why_all = False, f"la exportación de {model} no pasó su validación contra sus snapshots"
    vslate = {g["game_id"]: g for g in (load(os.path.join(v_dir, "slate.json")) or {}).get("games", [])} if v_ok else {}
    vopp = load(os.path.join(v_dir, "opportunities.json")) if v_ok else None
    summary = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "mode": mode, "model": model, "stack": stack,
               "label_v17": LABEL_V17, "label": label, "label_champion": LABEL_CH, "games": {}}
    v_games = set()
    for i, g in enumerate(slate["games"]):
        gid = g["game_id"]
        why = why_all
        vg = vslate.get(gid)
        vp = load(os.path.join(v_dir, "games", f"{gid}.json")) if (v_ok and vg) else None
        cf, vf = g.get("forecast") or {}, (vp or {}).get("forecast") or {}
        if why is None:
            if not cf:
                why = "sin pronóstico del Champion para comparar la información"
            elif not vp or not vf:
                why = f"{model} no tiene snapshot de este partido"
            elif vf.get("created_at", "9") >= g["tip_utc"]:
                why = f"el snapshot de {model} no es previo al inicio"
            elif not vf.get("has_distributions") or not vf.get("game_markets"):
                why = f"{model} sin distribuciones completas"
            elif not cf.get("info_fp") or vf.get("info_fp") != cf.get("info_fp"):
                why = f"{model} y el Champion no usaron la misma información (estados oficiales, jugadores disponibles o titulares distintos)"
        if why is None:
            demote_value(vf.get("odds", {}).get("rows"))
            vf["display"] = {"model": model, "label": label, "stack": stack, "fallback_reason": None,
                             "champion_snapshot_id": cf.get("snapshot_id")}
            json.dump(vp, open(os.path.join(out_dir, "games", f"{gid}.json"), "w"), separators=(",", ":"))
            vlite = dict(vg["forecast"])
            vlite["display"] = vf["display"]
            slate["games"][i] = {**g, "forecast": vlite}
            v_games.add(gid)
            summary["games"][gid] = {"model": model}
        elif (cf.get("display") or {}).get("model") not in (None, "CHAMPION"):
            # the base (earlier merge) already shows another experimental model for this game: keep it, note why
            cf["display"]["primary_unavailable"] = {"model": model, "reason": why}
            cp = load(os.path.join(out_dir, "games", f"{gid}.json"))
            if cp:
                cp["forecast"]["display"]["primary_unavailable"] = {"model": model, "reason": why}
                json.dump(cp, open(os.path.join(out_dir, "games", f"{gid}.json"), "w"), separators=(",", ":"))
            summary["games"][gid] = {"model": cf["display"]["model"], "reason": why}
        else:
            if cf:
                cp = load(os.path.join(out_dir, "games", f"{gid}.json"))
                disp = {"model": "CHAMPION", "label": LABEL_CH, "stack": "STACK_V2_ENV", "fallback_reason": why}
                if cp:
                    cp["forecast"]["display"] = disp
                    json.dump(cp, open(os.path.join(out_dir, "games", f"{gid}.json"), "w"), separators=(",", ":"))
                g["forecast"]["display"] = disp
            summary["games"][gid] = {"model": "CHAMPION", "reason": why}
    json.dump(slate, open(os.path.join(out_dir, "slate.json"), "w"), separators=(",", ":"))
    # opportunities: V17 rows for V17 games (VALUE demoted), Champion rows for the others
    opp = load(os.path.join(out_dir, "opportunities.json"))
    if opp is not None:
        rows = [o for o in opp.get("rows", []) if o.get("game_id") not in v_games]
        if vopp:
            vrows = [o for o in vopp.get("rows", []) if o.get("game_id") in v_games]
            demote_value(vrows)
            for o in vrows:
                o["model"] = model
            rows += vrows
        opp["rows"] = rows
        opp["n_total"] = len(rows)
        json.dump(opp, open(os.path.join(out_dir, "opportunities.json"), "w"), separators=(",", ":"))
    if v_ok and os.path.exists(os.path.join(v_dir, "teams.json")):          # V56: rosters and projected style of the shown model
        shutil.copy(os.path.join(v_dir, "teams.json"), os.path.join(out_dir, "teams.json"))
    summary["v17_games"] = sum(1 for v in summary["games"].values() if v["model"] == "V17")
    summary[f"{model.lower()}_games"] = len(v_games)
    summary["champion_games"] = sum(1 for v in summary["games"].values() if v["model"] == "CHAMPION")
    json.dump(summary, open(os.path.join(out_dir, "display.json"), "w"), indent=1)
    print(json.dumps({k: summary[k] for k in ("mode", "model", f"{model.lower()}_games", "v17_games", "champion_games")} | {"reasons": sorted({v.get("reason") for v in summary["games"].values() if v.get("reason")})}))


if __name__ == "__main__":
    main(*sys.argv[1:6])
