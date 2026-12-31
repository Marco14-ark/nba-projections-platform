"""State branch helpers.
  restore DIR          reassemble <db>.gz.partNN chunks into <db> (and delete the chunks)
  baseline DIR OUT     record row counts of every table of every *.db
  verify DIR BASE      fail (exit 1) if any DB vanished, fails quick_check, or lost rows (append-only)
  pack DIR             gzip every *.db into 45 MB chunks <db>.gz.partNN and remove the raw *.db
GitHub rejects files > 100 MB; chunking keeps every DB pushable however large it grows.

Licensed sportsbook data (data/odds/*.db) is NEVER stored in clear in the public state branch: the
providers' terms forbid redistributing it as database files. It is encrypted (AES-256, PBKDF2) with the
repository secret ODDS_STATE_KEY into <db>.gz.enc.partNN. Without that key, an odds DB that contains
quotes is dropped at pack time instead of being published (and odds_cycle.py refuses to fetch)."""
import glob, gzip, json, os, shutil, sqlite3, subprocess, sys

CHUNK = 45 * 1024 * 1024
# V56: databases of concluded shadows. The cycle (STATE_SKIP_RETIRED=1) leaves their compressed chunks untouched in the state
# branch instead of unpacking and packing them every run; `restore` without the variable still rebuilds them for research.
RETIRED = {f"shadow_STACK_{x}.db" for x in ("V3_SIGMA", "V4_BLOWOUT", "V5_PACE", "V6_MINROLE", "V7_SCRIPT", "V8_TEAMVAR", "V9_COHERENT", "V10_MINUTES",
                                            "V11_STARTERS", "V12_LINEUPS", "V13_TOTALS", "V15_EST_RATES", "V16_A2_STARTERS", "V18_ROLE")}


def parked(d):
    """chunks of retired databases left compressed: {relative path: size}"""
    return {os.path.relpath(p, d): os.path.getsize(p) for p in sorted(glob.glob(os.path.join(d, "**", "*.db.gz.part*"), recursive=True))
            if os.path.basename(p).split(".gz.part")[0] in RETIRED}


def dbs(d):
    return sorted(glob.glob(os.path.join(d, "**", "*.db"), recursive=True))


def is_licensed(path):
    return os.sep + "odds" + os.sep in os.path.abspath(path)


def _openssl(args, src, dst):
    subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-salt", *args,
                    "-pass", "env:ODDS_STATE_KEY", "-in", src, "-out", dst], check=True)


def _join(parts, out):
    with open(out, "wb") as w:
        for p in parts:
            with open(p, "rb") as r:
                shutil.copyfileobj(r, w)


def _split(src, prefix):
    i = 0
    with open(src, "rb") as r:
        while True:
            b = r.read(CHUNK)
            if not b:
                break
            with open(f"{prefix}{i:02d}", "wb") as w:
                w.write(b)
            i += 1
    return i


def restore(d):
    key = os.environ.get("ODDS_STATE_KEY", "").strip()
    for h in sorted(glob.glob(os.path.join(d, "**", "*.db.gz.enc.part00"), recursive=True)):
        base = h[:-len(".gz.enc.part00")]
        parts = sorted(glob.glob(base + ".gz.enc.part*"))
        if not key:
            print("encrypted", os.path.relpath(base, d), "left as is (no ODDS_STATE_KEY)")
            continue
        _join(parts, base + ".gz.enc")
        _openssl(["-d"], base + ".gz.enc", base + ".gz")
        with gzip.open(base + ".gz", "rb") as r, open(base + ".tmp", "wb") as w:
            shutil.copyfileobj(r, w)
        os.replace(base + ".tmp", base)
        for p in parts + [base + ".gz.enc", base + ".gz"]:
            os.remove(p)
        print("restored (decrypted)", os.path.relpath(base, d), os.path.getsize(base))
    heads = sorted(glob.glob(os.path.join(d, "**", "*.db.gz.part00"), recursive=True))
    for h in heads:
        base = h[:-len(".gz.part00")]
        if os.environ.get("STATE_SKIP_RETIRED") == "1" and os.path.basename(base) in RETIRED:
            print("parked", os.path.relpath(base, d))
            continue
        parts = sorted(glob.glob(base + ".gz.part*"))
        tmp = base + ".gz"
        with open(tmp, "wb") as w:
            for p in parts:
                with open(p, "rb") as r:
                    shutil.copyfileobj(r, w)
        with gzip.open(tmp, "rb") as r, open(base + ".tmp", "wb") as w:
            shutil.copyfileobj(r, w)
        os.replace(base + ".tmp", base)
        for p in parts + [tmp]:
            os.remove(p)
        print("restored", os.path.relpath(base, d), os.path.getsize(base))


def counts(path):
    c = sqlite3.connect(path)
    out = {t: c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
           for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    ok = c.execute("PRAGMA quick_check").fetchone()[0]
    c.close()
    return out, ok


def baseline(d, out):
    json.dump({**{os.path.relpath(p, d): counts(p)[0] for p in dbs(d)}, "__parked__": parked(d)}, open(out, "w"), indent=1)


def verify(d, base):
    b = json.load(open(base))
    bad = []
    now_parked = parked(d)
    for rel, size in b.pop("__parked__", {}).items():
        if now_parked.get(rel) != size:
            bad.append(f"{rel}: parked chunk changed or missing")
    for rel, tabs in b.items():
        p = os.path.join(d, rel)
        if not os.path.exists(p):
            bad.append(f"{rel}: missing")
            continue
        now, ok = counts(p)
        if ok != "ok":
            bad.append(f"{rel}: quick_check {ok}")
        for t, n in tabs.items():
            if now.get(t, 0) < n:
                bad.append(f"{rel}.{t}: {n} -> {now.get(t, 0)} rows")
    print(json.dumps({"verified": len(b), "problems": bad}))
    sys.exit(1 if bad else 0)


def _has_rows(path):
    try:
        c = sqlite3.connect(path)
        n = sum(c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"))
        c.close()
        return n > 0
    except sqlite3.Error:
        return True


def pack(d):
    key = os.environ.get("ODDS_STATE_KEY", "").strip()
    kept = {r.split(".gz.part")[0] for r in parked(d)}
    for p in dbs(d):
        if os.path.relpath(p, d) in kept:                # a step opened a parked database by mistake: its stored chunks win
            print("IGNORED", os.path.relpath(p, d), "(retired; stored chunks kept)")
            os.remove(p)
            continue
        if is_licensed(p):
            for old in glob.glob(p + ".gz.part*") + glob.glob(p + ".gz.enc.part*"):
                os.remove(old)
            if not key:
                if _has_rows(p):
                    print("DROPPED", os.path.relpath(p, d), "(licensed odds data, no ODDS_STATE_KEY: never published in clear)")
                    os.remove(p)
                    continue
            else:
                with open(p, "rb") as r, gzip.open(p + ".gz", "wb", compresslevel=6) as w:
                    shutil.copyfileobj(r, w)
                _openssl([], p + ".gz", p + ".gz.enc")
                n = _split(p + ".gz.enc", p + ".gz.enc.part")
                for x in (p + ".gz", p + ".gz.enc", p):
                    os.remove(x)
                print("packed (encrypted)", os.path.relpath(p, d), n, "chunk(s)")
                continue
        with open(p, "rb") as r, gzip.open(p + ".gz", "wb", compresslevel=6) as w:
            shutil.copyfileobj(r, w)
        i = 0
        with open(p + ".gz", "rb") as r:
            while True:
                b = r.read(CHUNK)
                if not b:
                    break
                with open(f"{p}.gz.part{i:02d}", "wb") as w:
                    w.write(b)
                i += 1
        os.remove(p + ".gz")
        os.remove(p)
        print("packed", os.path.relpath(p, d), i, "chunk(s)")


if __name__ == "__main__":
    cmd = sys.argv[1]
    {"restore": lambda: restore(sys.argv[2]), "baseline": lambda: baseline(sys.argv[2], sys.argv[3]),
     "verify": lambda: verify(sys.argv[2], sys.argv[3]), "pack": lambda: pack(sys.argv[2])}[cmd]()
