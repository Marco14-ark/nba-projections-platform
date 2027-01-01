"""V59 pregame fast lane: freezes and PUBLISHES the T-10 evaluation of V18-B (and the Champion, same inputs) before tip.

  python scripts/ci/fastlane.py watch             stand by, one group of games after another (workflow pregame-fast.yml)
  python scripts/ci/fastlane.py merge DATA_DIR    add the lane's new rows to the databases of a normal cycle
  python scripts/ci/fastlane.py publish SITE_DIR  publish a normal cycle's site without undoing what the lane published

Why a separate job: a normal cycle takes 13-24 min from start to published page and shares one queue. Here everything slow
(download, unpack) is done at T-19 and only the essentials run at T-12: official injury report, pregame box (starters,
inactives), V18-B + Champion (10,000 simulations each, reused when no relevant input changed), the quotes already held, page.
No odds credits are spent. Branch `fastlane`: packs/ (new database rows, encrypted), site/ (public pieces), t10_log.jsonl."""
from __future__ import annotations

import ast
import glob
import gzip
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from nba_platform.ops import fastlane as F  # noqa: E402

MAIN = "STACK_V18B_ROLE"
REPO = os.environ.get("GITHUB_REPOSITORY", "")
TOKEN = os.environ.get("GH_TOKEN", "")
URL = os.environ.get("LANE_REMOTE") or (f"https://x-access-token:{TOKEN}@github.com/{REPO}.git" if TOKEN else "")
SITE = os.environ.get("LANE_SITE_URL") or ("https://{}.github.io/{}/".format(*REPO.lower().split("/")) if "/" in REPO else "")
TMP = os.environ.get("RUNNER_TEMP", "/tmp")
WATCH_S = int(os.environ.get("LANE_WATCH_S", 5 * 3600 + 900))
KEEP_DAYS = 5
BOT = ("-c", "user.name=nba-cycle-bot", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com")
# everything of the state branch the lane needs (databases of other models stay where they are)
STATE = ["data/*.pkl", "data/s2627/", "data/odds/odds.db*", "data/odds/pregame_evals.db*", "data/odds/*.json", "data/media/", "data/live/*.json",
         "data/live/*.jsonl", "data/live/prospective.db*", f"data/live/shadow_{MAIN}.db*"]
now = lambda: datetime.now(timezone.utc)  # noqa: E731


def say(*a):
    print(now().strftime("%H:%M:%S"), *a, flush=True)


def sh(*a, cwd=None, env=None, check=True, timeout=300):
    r = subprocess.run([str(x) for x in a], cwd=cwd, env={**os.environ, **(env or {})}, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        txt = f"{a[:4]} -> {r.returncode}: {r.stderr[-900:]} {r.stdout[-300:]}"
        raise RuntimeError(txt.replace(TOKEN, "***") if TOKEN else txt)
    return r.stdout


def git(*a, cwd=None, **k):
    return sh("git", *BOT, *a, cwd=cwd, **k)


def fresh(p):
    shutil.rmtree(p, ignore_errors=True)
    return p


# ------------------------------------------------------------------ branch `fastlane`
def lane_clone(p):
    fresh(p)
    if git("ls-remote", "--heads", URL, "fastlane").strip():
        git("clone", "-q", "--depth", "1", "-b", "fastlane", URL, p)
    else:
        os.makedirs(p)
        git("init", "-q", "-b", "fastlane", cwd=p)
        git("remote", "add", "origin", URL, cwd=p)
    return p


def lane_log(p) -> list[dict]:
    f = os.path.join(p, "t10_log.jsonl")
    return [json.loads(x) for x in open(f) if x.strip()] if os.path.exists(f) else []


def lane_push(p, msg):
    git("add", "-A", cwd=p)
    if git("status", "--porcelain", cwd=p).strip():
        git("commit", "-qm", msg, cwd=p)
        for k in range(4):
            try:
                git("push", "-q", "origin", "HEAD:fastlane", cwd=p)
                return
            except RuntimeError:
                if k == 3:
                    raise
                git("fetch", "-q", "--depth", "20", "origin", "fastlane", cwd=p)
                git("rebase", "-q", "FETCH_HEAD", cwd=p)


def _ssl(args, src, dst):
    sh("openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", *args, "-pass", "env:ODDS_STATE_KEY", "-in", src, "-out", dst)


def write_pack(p, name, pack):
    raw = os.path.join(TMP, name + ".gz")
    with gzip.open(raw, "wt", compresslevel=5) as f:
        json.dump(pack, f, separators=(",", ":"))
    os.makedirs(os.path.join(p, "packs"), exist_ok=True)
    _ssl(["-salt"], raw, os.path.join(p, "packs", name + ".json.gz.enc"))
    os.remove(raw)


def merge(p, data_dir) -> dict:
    """every pack of the lane into the databases of data_dir (rows already there are kept as they are)"""
    out = {}
    for f in sorted(glob.glob(os.path.join(p, "packs", "*.json.gz.enc"))):
        raw = os.path.join(TMP, "lane_in.gz")
        _ssl(["-d"], f, raw)
        with gzip.open(raw, "rt") as h:
            pack = json.load(h)
        os.remove(raw)
        for rel, d in pack.items():
            db = os.path.join(data_dir, rel)
            if os.path.exists(db):
                n = F.merge_delta(db, d)
                if n:
                    out.setdefault(os.path.basename(f), {})[rel] = n
    return out


def prune(p):
    lim = (now() - timedelta(days=KEEP_DAYS)).strftime("%Y%m%dT%H%M%S")
    for f in glob.glob(os.path.join(p, "packs", "*")):            # merged by every cycle of the last days long before this
        if os.path.basename(f)[:15] < lim:
            os.remove(f)
    for f in glob.glob(os.path.join(p, "site", "*.json")):
        if F.utc(json.load(open(f))["main"]["slate"]["tip_utc"]) < now() - timedelta(hours=12):
            os.remove(f)


def apply_site(p, site) -> list[str]:
    done = []
    for f in sorted(glob.glob(os.path.join(p, "site", "*.json"))):
        d = json.load(open(f))
        if F.overlay(site, d["main"]):
            done.append(d["main"]["game_id"])
        if d.get("champion") and os.path.isdir(os.path.join(site, "champion")):
            F.overlay(os.path.join(site, "champion"), d["champion"])
    json.dump(F.t10_summary(lane_log(p), now()), open(os.path.join(site, "t10.json"), "w"), indent=1)
    return done


# ------------------------------------------------------------------ model runs
def stack_args(name) -> list[str]:
    """the settings of the normal cycle, read from its source: the lane can never run a different configuration"""
    want, got = {"SHADOWS", "SHADOW_RATES", "SHADOW_JOINT"}, {}
    for n in ast.parse(open(os.path.join(ROOT, "scripts", "prospective_cycle.py")).read()).body:
        if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in want:
            got[n.targets[0].id] = ast.literal_eval(n.value)
    return ["--stack", name, "--minutes-cfg", json.dumps(got["SHADOWS"][name]), "--rates-cfg", json.dumps(got["SHADOW_RATES"].get(name, {})),
            "--joint-cfg", json.dumps(got["SHADOW_JOINT"].get(name, {}))]


class Lane:
    def __init__(self, tag):
        self.w = os.path.join(TMP, f"lane_{tag}")
        self.state, self.lane, self.pages = (os.path.join(self.w, x) for x in ("state", "branch", "pages"))
        self.D = os.path.join(self.state, "data")
        self.env = {"NBA_DATA_DIR": self.D, "NBA_CODE_DIR": ROOT, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}
        self.t = {}

    def step(self, name, t0):
        self.t[name] = round(time.time() - t0, 1)

    def prep(self):
        t0 = time.time()
        fresh(self.w); os.makedirs(self.w)

        def st():
            git("clone", "-q", "--depth", "1", "-b", "state", "--filter=blob:none", "--no-checkout", URL, self.state)
            git("sparse-checkout", "set", "--no-cone", *("/" + x for x in STATE), cwd=self.state)
            git("checkout", "-q", "state", cwd=self.state, timeout=600)
            self.state_sha = git("rev-parse", "HEAD", cwd=self.state).strip()
            sh(sys.executable, os.path.join(ROOT, "scripts/ci/state_tool.py"), "restore", self.D, timeout=600)
        with ThreadPoolExecutor(3) as ex:
            for f in [ex.submit(st), ex.submit(lane_clone, self.lane), ex.submit(lambda: git("clone", "-q", "--depth", "1", "-b", "gh-pages", URL, self.pages))]:
                f.result()
        self.dbs = {"live/prospective.db": None, f"live/shadow_{MAIN}.db": None, "odds/pregame_evals.db": None}
        merged = merge(self.lane, self.D)
        self.step("prep", t0)
        say("prepared", self.t, "merged", merged)

    def newer_odds(self):
        """quotes a normal cycle bought after the download (small file; nothing is purchased here)"""
        git("fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", "state", cwd=self.state)
        sha = git("rev-parse", "FETCH_HEAD", cwd=self.state).strip()
        if sha == self.state_sha:
            return False
        d = fresh(os.path.join(self.w, "odds_new"))
        os.makedirs(os.path.join(d, "odds"))
        for x in git("ls-tree", "--name-only", sha, "data/odds/", cwd=self.state).split():
            if os.path.basename(x).startswith("odds.db") or x.endswith("odds_status.json"):
                b = subprocess.run(["git", "show", f"{sha}:{x}"], cwd=self.state, capture_output=True, check=True, timeout=60).stdout
                open(os.path.join(d, "odds", os.path.basename(x)), "wb").write(b)
        sh(sys.executable, os.path.join(ROOT, "scripts/ci/state_tool.py"), "restore", d)
        for x in os.listdir(os.path.join(d, "odds")):
            shutil.copy(os.path.join(d, "odds", x), os.path.join(self.D, "odds", x))
        return True

    def run(self, gids, tip):
        T = time.time()
        cap, ids = os.path.join(self.w, "capture.json"), ",".join(gids)
        py = lambda *a, env=None, **k: sh(sys.executable, *a, env={**self.env, **(env or {})}, **k)  # noqa: E731
        for rel in self.dbs:
            p = os.path.join(self.D, rel)
            self.dbs[rel] = F.marks(p) if os.path.exists(p) else None
        with ThreadPoolExecutor(4) as ex:
            t0 = time.time()
            odds = ex.submit(self.newer_odds)
            py(os.path.join(ROOT, "scripts/fetch_capture.py"), cap, env={"FAST_GAMES": ids, "ODDS_API_KEY": "", "HIGHLIGHTLY_API_KEY": ""}, timeout=120)
            self.captured = json.load(open(cap))
            self.step("capture", t0)
            t0 = time.time()
            lf = os.path.join(ROOT, "scripts/live_forecast.py")
            fm = ex.submit(py, lf, cap, os.path.join(self.D, f"live/shadow_{MAIN}.db"), "--games", ids, *stack_args(MAIN),
                           "--availability-evidence", os.path.join(self.D, "live/transactions.json"))
            fc = ex.submit(py, lf, cap, os.path.join(self.D, "live/prospective.db"), "--games", ids)
            out = fm.result()
            self.results = {r["game_id"]: r for r in json.loads(out[out.index("{\n"):])["results"]}
            fc.result()
            self.step("model", t0)
            try:
                self.newer = odds.result()
            except Exception as e:  # noqa: BLE001   the quotes downloaded at T-19 stay valid (each keeps its own time)
                self.newer = f"{type(e).__name__}"
            t0 = time.time()
            ch, v, view = (fresh(os.path.join(self.w, x)) for x in ("ch", "v18b", "view"))
            ew, cw = os.path.join(ROOT, "scripts/export_web.py"), os.path.join(ROOT, "scripts/check_web_export.py")

            def exp(d, stack):
                e = {"EXPORT_GAMES": ids, "EXPORT_STACK": stack}
                py(ew, d, env=e)
                return json.loads(py(cw, d, env=e))
            a, b = ex.submit(exp, ch, ""), ex.submit(exp, v, MAIN)
            ca, cb = a.result(), b.result()
            if ca["n_problems"] or cb["n_problems"]:
                raise RuntimeError(f"export validation: {ca['problems'][:3]} {cb['problems'][:3]}")
            json.dump(cb, open(os.path.join(self.w, "check.json"), "w"))
            py(os.path.join(ROOT, "scripts/merge_display.py"), ch, v, view, os.path.join(self.w, "check.json"), env={"MERGE_MODEL": "V18B"})
            self.step("export", t0)
        # ---------------------------------------------------------------- record, then publish
        t0 = time.time()
        stamp = now().strftime("%Y%m%dT%H%M%S")
        self.rows, os_ = [], os.path.join(self.lane, "site")
        os.makedirs(os_, exist_ok=True)
        for g in gids:
            m, c = F.cut(view, g), F.cut(os.path.join(view, "champion"), g)
            r, ok = self.results.get(g), False
            if m and (m["slate"]["forecast"].get("display") or {}).get("model") == "V18B":
                json.dump({"main": m, "champion": c}, open(os.path.join(os_, f"{g}.json"), "w"), separators=(",", ":"))
                ok = F.evaluated_at(m["slate"]["forecast"]) >= (tip - timedelta(minutes=15)).isoformat()
            self.rows.append({"game_id": g, "tip_utc": tip_of[g], "captured_at": self.captured["captured_at"],
                              "evaluated_at": F.evaluated_at(m["slate"]["forecast"]) if m else None, "result": (r or {}).get("status") or "ALREADY_DONE",
                              "error": None if ok and (r or {}).get("status") != "FAILED" else str((r or {}).get("detail") or "V18-B not shown for this game")[:200],
                              "starters": {s: ((m or {}).get("slate", {}).get("forecast", {}).get("starters") or {}).get(s, {}).get("state") for s in ("home", "away")},
                              "lane_run": os.environ.get("GITHUB_RUN_ID"), "code": sh("git", "rev-parse", "--short", "HEAD", cwd=ROOT, check=False).strip(), "seconds": self.t})
        write_pack(self.lane, f"{stamp}-{gids[0]}", {rel: F.make_delta(os.path.join(self.D, rel), m) for rel, m in self.dbs.items() if m is not None})
        prune(self.lane)
        lane_push(self.lane, f"pregame {stamp} {ids}")
        self.publish(gids)
        self.step("publish", t0)
        self.t["total"] = round(time.time() - T, 1)

    def publish(self, gids):
        for k in range(5):
            git("fetch", "-q", "--depth", "1", "origin", "gh-pages", cwd=self.pages)
            head = git("rev-parse", "FETCH_HEAD", cwd=self.pages).strip()
            git("reset", "-q", "--hard", head, cwd=self.pages)
            done = apply_site(self.lane, os.path.join(self.pages, "data"))
            git("add", "-A", cwd=self.pages)
            tree = git("write-tree", cwd=self.pages).strip()
            c = git("commit-tree", tree, "-m", f"site {now().isoformat(timespec='seconds')} pregame {','.join(gids)}", cwd=self.pages).strip()
            try:                                    # only on top of the page just read: a cycle publishing meanwhile is never undone
                git("push", "-q", f"--force-with-lease=refs/heads/gh-pages:{head}", "origin", f"{c}:refs/heads/gh-pages", cwd=self.pages)
                say("pushed", done, "attempt", k + 1)
                for r in self.rows:
                    r["pushed_at"] = now().isoformat(timespec="seconds")
                return
            except RuntimeError as e:
                say("page changed meanwhile, again:", str(e)[:120])
        raise RuntimeError("could not publish the page")

    def verify(self, tip, limit_s=420):
        """the real publication time: when the PUBLIC page serves this evaluation"""
        left, t0, again = {r["game_id"]: r for r in self.rows if r["evaluated_at"]}, time.time(), False
        while left and time.time() - t0 < limit_s:
            for g, r in list(left.items()):
                try:
                    q = urllib.request.Request(f"{SITE}data/games/{g}.json?t={int(time.time())}", headers={"User-Agent": "nba-pregame-check/1.0", "Cache-Control": "no-cache"})
                    f = json.load(urllib.request.urlopen(q, timeout=15))["forecast"]
                    if F.evaluated_at(f) >= r["evaluated_at"]:
                        r["live_at"] = now().isoformat(timespec="seconds")
                        left.pop(g)
                except Exception as e:  # noqa: BLE001
                    say("check", g, type(e).__name__)
            if left:
                if not again and time.time() - t0 > 150:      # overwritten or a stuck Pages build: publish once more
                    again = True
                    self.publish(list(left))
                time.sleep(6)
        for r in self.rows:
            say("T-10", r["game_id"], r["result"], "live", r.get("live_at"), "tip", r["tip_utc"], r["error"] or "")

    def record(self):
        with open(os.path.join(self.lane, "t10_log.jsonl"), "a") as f:
            for r in self.rows:
                f.write(json.dumps(r) + "\n")
        lane_push(self.lane, "t10 log")


def publish_site(site):
    """whole site of a normal cycle. The page's head is read BEFORE the lane's branch, and the push only succeeds on that head:
    a T-10 published meanwhile makes the push fail, and the next attempt includes it."""
    if not os.path.exists(os.path.join(site, "data", "slate.json")):
        raise SystemExit("the site has no slate.json: the current page stays")
    git("init", "-q", "-b", "gh-pages", cwd=site)
    for k in range(6):
        head = (git("ls-remote", URL, "refs/heads/gh-pages").split() or [""])[0]
        done = apply_site(lane_clone(os.path.join(TMP, "lane_branch")), os.path.join(site, "data"))
        git("add", "-A", cwd=site)
        c = git("commit-tree", git("write-tree", cwd=site).strip(), "-m", f"site {now().isoformat(timespec='seconds')} run {os.environ.get('GITHUB_RUN_ID')}", cwd=site).strip()
        try:
            git("push", "-q", f"--force-with-lease=refs/heads/gh-pages:{head}", URL, f"{c}:refs/heads/gh-pages", cwd=site)
            print(json.dumps({"published": now().isoformat(timespec="seconds"), "attempt": k + 1, "kept_from_fast_lane": done}))
            return
        except RuntimeError as e:
            say("page changed meanwhile, again:", str(e)[:200])
    raise SystemExit("could not publish")


tip_of: dict[str, str] = {}


def slate():
    q = urllib.request.Request(f"{SITE}data/slate.json?t={int(time.time())}", headers={"User-Agent": "nba-pregame-check/1.0"})
    return json.load(urllib.request.urlopen(q, timeout=30))["games"]


def _code():
    return sh("git", "rev-parse", "HEAD:scripts/ci/fastlane.py", "HEAD:nba_platform/ops", cwd=ROOT, check=False)


def watch():
    end, bad = time.time() + WATCH_S, 0
    mine = _code()
    tried: dict[str, int] = {}
    while True:
        sh("git", "pull", "-q", "--ff-only", cwd=ROOT, check=False)           # models and lane of this moment (a watch lasts hours)
        if _code() != mine:
            say("the lane's own code changed: starting it again")
            os.environ["LANE_WATCH_S"] = str(max(60, int(end - time.time())))
            os.execv(sys.executable, [sys.executable, os.path.abspath(__file__), "watch"])
        log = lane_log(lane_clone(os.path.join(TMP, "lane_peek")))
        done = {r["game_id"] for r in log if r.get("pushed_at") and not r.get("error")} | {g for g, n in tried.items() if n >= 2}
        games = slate()
        tip_of.update({g["game_id"]: g["tip_utc"] for g in games})
        nxt = F.next_group(games, now(), done)
        if nxt is None or (nxt[0] - timedelta(minutes=PREP)).timestamp() > end:
            say("nothing to freeze before this watch ends; next:", nxt)
            break
        tip, gids = nxt
        wait = (tip - timedelta(minutes=PREP) - now()).total_seconds()
        say("next", gids, "tip", tip.isoformat(), "preparing in", round(max(0, wait)), "s")
        if wait > 900:                              # look again on the way: tip times and the slate can change
            time.sleep(min(wait - 600, 1800))
            continue
        time.sleep(max(0, wait))
        for g in gids:
            tried[g] = tried.get(g, 0) + 1
        try:
            L = Lane(gids[0])
            L.prep()
            time.sleep(max(0, (tip - timedelta(minutes=F.LEAD_MIN) - now()).total_seconds()))
            say("freezing", gids)
            L.run(gids, tip)
            say("timing", L.t)
            L.verify(tip)
            L.record()
            bad += sum(1 for r in L.rows if r["error"] or not r.get("live_at"))
            fresh(L.w)
        except Exception as e:  # noqa: BLE001   one failed group never stops the watch; it is retried once while there is time
            say("FAILED", gids, repr(e)[:900])
            if all(tried[g] >= 2 for g in gids) or tip - now() < timedelta(minutes=F.LATEST_MIN):
                bad += len(gids)
                p = lane_clone(os.path.join(TMP, "lane_peek"))
                with open(os.path.join(p, "t10_log.jsonl"), "a") as f:
                    for g in gids:
                        f.write(json.dumps({"game_id": g, "tip_utc": tip_of[g], "result": "FAILED", "error": repr(e)[:200], "lane_run": os.environ.get("GITHUB_RUN_ID")}) + "\n")
                lane_push(p, "t10 log")
    sys.exit(1 if bad else 0)


PREP = F.PREP_MIN
if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "watch":
        watch()
    elif cmd == "publish":
        publish_site(sys.argv[2])
    else:
        P = lane_clone(os.path.join(TMP, "lane_branch"))
        print(json.dumps({"merged": merge(P, sys.argv[2])}))
        json.dump(F.t10_summary(lane_log(P), now()), open(os.path.join(sys.argv[2], "live", "t10.json"), "w"), indent=1)      # read by health.py
