"""NBA_OPPORTUNITY_RATES_V1 + NBA_EFFICIENCY_V1 — per-possession opportunity and conversion rates.

Separates OPPORTUNITY from EFFICIENCY (spec §1):

  opportunity (per team possession while ON COURT, from play-by-play on-court tracking)
    use_rate   (FGA + TOV + FT trips) / team possessions on court       ~ usage
    fga/tov/trip split of those uses
    p3         3PA / FGA            prim   rim attempts / 2PA
    oreb_rate  OREB / team missed FG while on court      ("rebound chances" estimator)
    dreb_rate  DREB / opponent missed FG while on court
    ast_rate   AST / teammate made FG while on court     ("potential assists" estimator)
  efficiency
    3P%, rim FG%, non-rim 2P%, FT%, FTA per trip

Free data has no tracking (touches, potential assists, rebound chances). The on-court
denominators above are ESTIMATORS built from observable events; they are labelled as such and
validated through the downstream stat forecasts.

All rates are empirical-Bayes shrunk (beta/gamma style, prior strength in units of the
denominator) toward league means, with recency weights over the player's own games.
Team rates (pace, uses per possession, rebounding, assisted share) and opponent-allowed ratios
(defensive matchup) are fitted the same way at team-game level and shrunk toward 1.0.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from ..core.completeness import usable

from ..core.hashing import sha

RATES_NAME = "NBA_OPPORTUNITY_RATES_V1"
RATES_VERSION = "1.1.0"   # 1.1.0: hl 45 + league environment (promoted 2026-11-13)


@dataclass(frozen=True)
class RatesConfig:
    hl_player_games: float = 45.0      # 1.1.0 (1.0.0 = 20)
    hl_team_games: float = 25.0
    prior_season_weight: float = 0.5
    k_use: float = 150.0        # team possessions on court
    k_split: float = 60.0       # uses
    k_p3: float = 60.0          # FGA
    k_prim: float = 60.0        # 2PA
    k_3pct: float = 250.0       # 3PA  (3P% is very noisy: heavy shrinkage)
    k_rimpct: float = 120.0
    k_midpct: float = 150.0
    k_ftpct: float = 80.0
    k_reb: float = 150.0        # misses on court
    k_ast: float = 120.0        # teammate makes on court
    k_def_games: float = 20.0   # opponent-allowed ratios
    k_def_shoot_games: float = 40.0
    league_env: bool = True       # 1.1.0: current-season league pace/efficiency vs training average
    k_env_games: float = 60.0     # shrinkage (games) of the current-season league ratio toward 1
    # V9 challenger: "league" = champion (lg * h/lg * a/lg * env_pace); "team_mean" = h * a / mean(team
    # factors), no env_pace (team factors already carry the current season through recency weights).
    pace_norm: str = "league"
    # V10 SHOT_V2_USAGE: separate (shorter) recency half-life for usage and its FGA/TOV/FT-trip split;
    # 0 = champion (same half-life as every other rate)
    hl_use_games: float = 0.0
    # V24 TOTALS challenger (shadow only): measure the current scoring environment on the league's LAST N games instead
    # of the whole season-to-date (late-November 2026 scoring fell: real totals 228.6 -> 214.4 while projections stayed
    # ~227). 0 = champion (season-to-date).
    env_recent_games: int = 0
    # V29 STACK_V15_EST_RATES (shadow only): estimate the play-by-play fields of verified recent games from their box
    # score (nba_platform/sim/pbp_estimate.py) instead of leaving those games out of the rates. False = champion.
    pbp_estimate: bool = False
    # V44 STACK_V17_BOX_VOLUME (shadow only): verified recent games (box score, play-by-play fields estimated as in
    # pbp_estimate) enter ONLY the volume components - usage and its FGA/TOV/FT-trip split, 3PA share, rebound and assist
    # rates, team pace / uses per possession / rebounding / assisted share, opponent volume ratios, league pace. Shooting
    # percentages, rim/mid shot zones, FTA per trip, defensive shooting ratios, home-court and league efficiency stay on
    # games with official play-by-play (V44: the box adds nothing measurable to percentages and has no shot zones).
    # False = champion.
    box_volume: bool = False
    # V50 ROLE_PRIOR challenger (shadow only): every player rate is shrunk toward the mean of players in the same
    # pre-game minutes band (weighted minutes per game from the same recency-weighted rows) instead of the league mean,
    # which is dominated by high-minute players and pulls low-minute players' usage and shooting UP (measured: projected
    # PTS per 36 of players projected < 15 min +12.6%). Same k's. False = champion.
    role_prior: bool = False
    # V51 V18-B challenger: comma-separated rate keys that keep the LEAGUE prior while role_prior is on (e.g. "p3" =
    # 3-point share of FGA). "" = every rate uses the band prior (V18). Dropped from the digest when empty.
    role_prior_league: str = ""
    # V58 context (V18-B only): how possessions split among the players on the floor. Shrunk rates make the split too
    # even: high-usage players take more than their projected share, and more still when a regular scorer is missing.
    #   weight = use ** (use_gamma + use_gamma_miss * missing usage) x possessions on court
    # The team totals do not change (the weights are normalised). Fitted by likelihood on 2025-26 only; 1 / 0 = off.
    # The same idea for assists fitted better on average but worsened the top scorers, so it was not kept.
    use_gamma: float = 1.0
    use_gamma_miss: float = 0.0

    def digest(self) -> str:
        d = asdict(self)
        if d["pace_norm"] == "league":          # keep the champion fingerprint byte-identical
            del d["pace_norm"]
        if d["hl_use_games"] == 0.0:
            del d["hl_use_games"]
        if d["env_recent_games"] == 0:          # champion fingerprint stays byte-identical
            del d["env_recent_games"]
        if not d["pbp_estimate"]:
            del d["pbp_estimate"]
        if not d["box_volume"]:                 # champion fingerprint stays byte-identical
            del d["box_volume"]
        if not d["role_prior"]:                 # champion / V14 fingerprints stay byte-identical
            del d["role_prior"]
        if not d["role_prior_league"]:          # V18 fingerprint stays byte-identical
            del d["role_prior_league"]
        for k, off in (("use_gamma", 1.0), ("use_gamma_miss", 0.0)):     # every earlier fingerprint unchanged
            if d[k] == off:
                del d[k]
        return sha(d)


def _season_start(d: str) -> int:
    y, m = int(d[:4]), int(d[5:7])
    return y if m >= 8 else y - 1


def _recency_w(df: pd.DataFrame, key: str, hl: float, season: int, prior_w: float) -> np.ndarray:
    """recency weights recomputed inside df (rows sorted by key, date): V44 box_volume uses them so that efficiency
    fitted on official rows only is identical to the champion's (newer box-only games do not age those rows)"""
    age = df.groupby(key).cumcount(ascending=False).to_numpy()
    w = np.power(0.5, age / hl)
    old = np.array([_season_start(d) != season for d in df["game_date_et"]])
    return np.where(old, w * prior_w, w)


def _eb(num: np.ndarray | float, den: np.ndarray | float, prior: float, k: float):
    return (num + k * prior) / (den + k)


ROLE_BANDS = (0, 12, 20, 26, 30, 34, 60)


class _RolePrior:
    """Per-player prior = the ratio of sums over the players in the same minutes band (falls back to the league mean
    when the band has no denominator). Used only when RatesConfig.role_prior is True."""

    def __init__(self, S: pd.DataFrame, L: dict, league_keys: str = ""):
        self.league_keys = {k.strip() for k in league_keys.split(",") if k.strip()}
        mpg = S["minutes"] / S["wsum"].where(S["wsum"] > 0)
        self.band = pd.cut(mpg.fillna(0.0), list(ROLE_BANDS), labels=False, include_lowest=True).fillna(0).astype(int)
        self.S, self.L = S, L

    def __call__(self, num: str, den: str, key: str, S: pd.DataFrame | None = None) -> pd.Series:
        S = self.S if S is None else S
        if key in self.league_keys:              # V18-B: this rate keeps the league prior
            return self.L[key]
        g = S.groupby(self.band.reindex(S.index).fillna(0).astype(int))
        r = g[num].sum() / g[den].sum().where(g[den].sum() > 0)
        return self.band.reindex(S.index).fillna(0).astype(int).map(r).fillna(self.L[key]).astype(float)


class OpportunityRates:
    NAME = RATES_NAME
    VERSION = RATES_VERSION

    def __init__(self, logs: pd.DataFrame, games: pd.DataFrame, as_of: str, cfg: RatesConfig | None = None):
        self.cfg = cfg or RatesConfig()
        self.as_of = as_of
        if len(logs) and (logs["game_date_et"] >= as_of).any():
            raise ValueError("leakage guard: logs contain games on/after as_of")
        self.estimated_games: list[str] = []
        if self.cfg.pbp_estimate or self.cfg.box_volume:
            from .pbp_estimate import estimate_missing
            logs, games, self.estimated_games = estimate_missing(logs, games[games["game_date_et"] < as_of])
        # V44: games whose rows may only feed the volume components (empty unless box_volume)
        self._vol_only = set(self.estimated_games) if self.cfg.box_volume else set()
        games = games[games["game_date_et"] < as_of]
        season = _season_start(as_of)
        p = logs[logs["played"] == 1].copy()
        # V27: rates need play-by-play fields (shot zones, on-court context); rows from verified alternate boxes do not
        # carry them and are left to the minutes model (identical on official-only data)
        p = p.dropna(subset=[c for c in ("team_poss_on", "rim_fga", "ft_trips") if c in p.columns])
        p["mid_fgm"] = p["fgm"] - p["fg3m"] - p["rim_fgm"]
        p["fg2a"] = p["fga"] - p["fg3a"]
        p["uses"] = p["fga"] + p["tov"] + p["ft_trips"]
        p["tm_fgm_ex"] = p["team_fgm_on"] - p["fgm"]
        p = p.sort_values(["player_id", "game_date_et"])
        age = p.groupby("player_id").cumcount(ascending=False).to_numpy()
        w = np.power(0.5, age / self.cfg.hl_player_games)
        old = np.array([_season_start(d) != season for d in p["game_date_et"]])
        p["w"] = np.where(old, w * self.cfg.prior_season_weight, w)
        if self.cfg.hl_use_games > 0:
            wu = np.power(0.5, age / self.cfg.hl_use_games)
            p["w_use"] = np.where(old, wu * self.cfg.prior_season_weight, wu)
        self._fit_league(p)
        self._fit_players(p)
        self._fit_teams(p, games, season)

    # --------------------------------------------------------------------------- league
    def _fit_league(self, p: pd.DataFrame) -> None:
        s = p[["uses", "fga", "tov", "ft_trips", "fg3a", "fg3m", "fg2a", "rim_fga", "rim_fgm", "mid_fga",
               "mid_fgm", "fta", "ftm", "oreb", "dreb", "ast", "team_poss_on", "team_miss_on", "opp_miss_on",
               "tm_fgm_ex"]].sum()
        if self._vol_only:                       # V44 box_volume: efficiency-type league ratios from official rows only
            so = p[~p["game_id"].isin(self._vol_only)][["fg3a", "fg3m", "fg2a", "rim_fga", "rim_fgm", "mid_fga", "mid_fgm",
                                                        "fta", "ftm", "ft_trips"]].sum()
            s = s.copy()
            for k in ("fg3m", "rim_fga", "rim_fgm", "mid_fga", "mid_fgm", "ftm"):
                s[k] = so[k]
            s["fg3a_pct"], s["fg2a_off"], s["fta_off"], s["trips_off"] = so["fg3a"], so["fg2a"], so["fta"], so["ft_trips"]
        self.L = {
            "use": s.uses / s.team_poss_on, "f_fga": s.fga / s.uses, "f_tov": s.tov / s.uses,
            "f_trip": s.ft_trips / s.uses, "p3": s.fg3a / s.fga, "prim": s.rim_fga / s.get("fg2a_off", s.fg2a),
            "pct3": s.fg3m / s.get("fg3a_pct", s.fg3a), "pctrim": s.rim_fgm / s.rim_fga, "pctmid": s.mid_fgm / s.mid_fga,
            "pctft": s.ftm / s.get("fta_off", s.fta), "fta_trip": s.get("fta_off", s.fta) / s.get("trips_off", s.ft_trips),
            "oreb": s.oreb / s.team_miss_on,
            "dreb": s.dreb / s.opp_miss_on, "ast": s.ast / s.tm_fgm_ex,
        }

    # --------------------------------------------------------------------------- players
    def _fit_players(self, p: pd.DataFrame) -> None:
        cols = ["uses", "fga", "tov", "ft_trips", "fg3a", "fg3m", "fg2a", "rim_fga", "rim_fgm", "mid_fga",
                "mid_fgm", "fta", "ftm", "oreb", "dreb", "ast", "team_poss_on", "team_miss_on", "opp_miss_on",
                "tm_fgm_ex", "minutes"]
        W = p[cols].multiply(p["w"], axis=0)
        W["player_id"] = p["player_id"].to_numpy()
        S = W.groupby("player_id").sum()
        S["wsum"] = p.groupby("player_id")["w"].sum()
        S["n"] = p.groupby("player_id").size()
        c = self.cfg
        L = self.L
        RP = _RolePrior(S, self.L, c.role_prior_league) if c.role_prior else None
        if RP is not None:                       # V50: band priors (Series aligned on players) in place of league scalars
            S = S.copy()
            S["uses_c"] = S["uses"].clip(lower=0)
            RP.S = S
            L = dict(self.L)
            L["use"] = RP("uses_c", "team_poss_on", "use")
            for k_, n_ in (("f_fga", "fga"), ("f_tov", "tov"), ("f_trip", "ft_trips")):
                L[k_] = RP(n_, "uses_c", k_)
            L["p3"] = RP("fg3a", "fga", "p3")
            for k_, n_, d_ in (("oreb", "oreb", "team_miss_on"), ("dreb", "dreb", "opp_miss_on"), ("ast", "ast", "tm_fgm_ex")):
                L[k_] = RP(n_, d_, k_)
        uses = S["uses"].clip(lower=0)
        split_tot = uses + c.k_split
        out = pd.DataFrame(index=S.index)
        out["use"] = _eb(uses, S["team_poss_on"], L["use"], c.k_use)
        out["f_fga"] = (S["fga"] + c.k_split * L["f_fga"]) / split_tot
        out["f_tov"] = (S["tov"] + c.k_split * L["f_tov"]) / split_tot
        out["f_trip"] = (S["ft_trips"] + c.k_split * L["f_trip"]) / split_tot
        out["p3"] = _eb(S["fg3a"], S["fga"], L["p3"], c.k_p3)
        Se = S                                   # efficiency / zone sums (V44 box_volume: official rows only)
        if self._vol_only:
            po = p[~p["game_id"].isin(self._vol_only)]
            wo = _recency_w(po, "player_id", c.hl_player_games, _season_start(self.as_of), c.prior_season_weight)
            Wo = po[cols].multiply(wo, axis=0)
            Wo["player_id"] = po["player_id"].to_numpy()
            Se = Wo.groupby("player_id").sum().reindex(S.index).fillna(0.0)
        if RP is not None:                       # shooting priors from the efficiency sums, same minutes bands
            for k_, n_, d_ in (("prim", "rim_fga", "fg2a"), ("pct3", "fg3m", "fg3a"), ("pctrim", "rim_fgm", "rim_fga"),
                               ("pctmid", "mid_fgm", "mid_fga"), ("pctft", "ftm", "fta"), ("fta_trip", "fta", "ft_trips")):
                L[k_] = RP(n_, d_, k_, Se)
        out["prim"] = _eb(Se["rim_fga"], Se["fg2a"], L["prim"], c.k_prim)
        out["pct3"] = _eb(Se["fg3m"], Se["fg3a"], L["pct3"], c.k_3pct)
        out["pctrim"] = _eb(Se["rim_fgm"], Se["rim_fga"], L["pctrim"], c.k_rimpct)
        out["pctmid"] = _eb(Se["mid_fgm"], Se["mid_fga"], L["pctmid"], c.k_midpct)
        out["pctft"] = _eb(Se["ftm"], Se["fta"], L["pctft"], c.k_ftpct)
        out["fta_trip"] = _eb(Se["fta"], Se["ft_trips"], L["fta_trip"], 30.0)
        if c.hl_use_games > 0 and "w_use" in p:
            U = p[["uses", "fga", "tov", "ft_trips", "team_poss_on"]].multiply(p["w_use"], axis=0)
            U["player_id"] = p["player_id"].to_numpy()
            U = U.groupby("player_id").sum().reindex(S.index)
            uu = U["uses"].clip(lower=0)
            if RP is not None:
                U2 = U.assign(uses_c=uu)
                L["use"] = RP("uses_c", "team_poss_on", "use", U2)
                for k_, n_ in (("f_fga", "fga"), ("f_tov", "tov"), ("f_trip", "ft_trips")):
                    L[k_] = RP(n_, "uses_c", k_, U2)
            out["use"] = _eb(uu, U["team_poss_on"], L["use"], c.k_use)
            out["f_fga"] = (U["fga"] + c.k_split * L["f_fga"]) / (uu + c.k_split)
            out["f_tov"] = (U["tov"] + c.k_split * L["f_tov"]) / (uu + c.k_split)
            out["f_trip"] = (U["ft_trips"] + c.k_split * L["f_trip"]) / (uu + c.k_split)
        out["oreb"] = _eb(S["oreb"], S["team_miss_on"], L["oreb"], c.k_reb)
        out["dreb"] = _eb(S["dreb"], S["opp_miss_on"], L["dreb"], c.k_reb)
        out["ast"] = _eb(S["ast"], S["tm_fgm_ex"], L["ast"], c.k_ast)
        # effective sample sizes for uncertainty in skill (beta posterior strength)
        out["n3"] = Se["fg3a"] + c.k_3pct
        out["nrim"] = Se["rim_fga"] + c.k_rimpct
        out["nmid"] = Se["mid_fga"] + c.k_midpct
        out["nft"] = Se["fta"] + c.k_ftpct
        out["games"] = S["n"]
        self.P = out

    def player(self, pid: str) -> dict:
        if pid in self.P.index:
            r = self.P.loc[pid].to_dict()
            r["known"] = True
            return r
        L, c = self.L, self.cfg
        return {"use": L["use"] * 0.8, "f_fga": L["f_fga"], "f_tov": L["f_tov"], "f_trip": L["f_trip"],
                "p3": L["p3"], "prim": L["prim"], "pct3": L["pct3"], "pctrim": L["pctrim"], "pctmid": L["pctmid"],
                "pctft": L["pctft"], "fta_trip": L["fta_trip"], "oreb": L["oreb"], "dreb": L["dreb"], "ast": L["ast"],
                "n3": c.k_3pct, "nrim": c.k_rimpct, "nmid": c.k_midpct, "nft": c.k_ftpct, "games": 0, "known": False}

    # --------------------------------------------------------------------------- teams
    def _fit_teams(self, p: pd.DataFrame, games: pd.DataFrame, season: int) -> None:
        agg = ["uses", "fga", "fgm", "fg3a", "fg3m", "fg2a", "rim_fga", "rim_fgm", "mid_fga", "mid_fgm",
               "fta", "ftm", "ft_trips", "tov", "oreb", "dreb", "ast", "pts"]
        tg = p.groupby(["game_id", "team_id"])[agg].sum().reset_index()
        # pace / efficiency need measured possessions and periods: GAME_STATS_COMPLETE games only (V22)
        g = usable(games, "team_efficiency")[["game_id", "game_date_et", "home_team_id", "away_team_id", "home_poss", "away_poss", "periods"]]
        tg = tg.merge(g, on="game_id", how="inner")
        home = tg["team_id"] == tg["home_team_id"]
        tg["poss"] = np.where(home, tg["home_poss"], tg["away_poss"])
        tg["opp_id"] = np.where(home, tg["away_team_id"], tg["home_team_id"])
        tg["game_min"] = 48 + 5 * (tg["periods"] - 4)
        tg["pace48"] = tg["poss"] * 48 / tg["game_min"]
        opp = tg[["game_id", "team_id"] + agg].rename(columns={k: f"o_{k}" for k in agg + ["team_id"]})
        tg = tg.merge(opp, left_on=["game_id", "opp_id"], right_on=["game_id", "o_team_id"])
        tg = tg.sort_values(["team_id", "game_date_et"])
        age = tg.groupby("team_id").cumcount(ascending=False).to_numpy()
        w = np.power(0.5, age / self.cfg.hl_team_games)
        old = np.array([_season_start(d) != season for d in tg["game_date_et"]])
        tg["w"] = np.where(old, w * self.cfg.prior_season_weight, w)
        self.TG = tg
        L = self.L
        lg = {"pace48": float(tg["pace48"].mean()), "kappa": float((tg["uses"] / tg["poss"]).mean()),
              "oreb_t": float(tg["oreb"].sum() / (tg["fga"] - tg["fgm"]).sum()),
              "dreb_t": float(tg["dreb"].sum() / (tg["o_fga"] - tg["o_fgm"]).sum()),
              "ast_t": float(tg["ast"].sum() / tg["fgm"].sum())}
        self.LT = lg
        kd, ks = self.cfg.k_def_games, self.cfg.k_def_shoot_games

        def wavg(x, ww):
            return float((x * ww).sum() / ww.sum())

        rows = {}
        for t, d in tg.groupby("team_id"):
            ww = d["w"].to_numpy()
            n_eff = ww.sum()
            sh = lambda val, prior, k: (val * n_eff + prior * k) / (n_eff + k)  # noqa: E731
            de = d[~d["game_id"].isin(self._vol_only)] if self._vol_only else d     # V44: shooting ratios, official only
            we = _recency_w(de, "team_id", self.cfg.hl_team_games, season, self.cfg.prior_season_weight) if self._vol_only else de["w"].to_numpy()
            ne = we.sum()
            she = (lambda val, prior, k: (val * ne + prior * k) / (ne + k)) if ne > 0 else (lambda val, prior, k: prior)  # noqa: E731
            wavge = (lambda x: wavg(x, we)) if ne > 0 else (lambda x: 1.0)  # noqa: E731
            r = {
                "pace48": sh(wavg(d["pace48"], ww), lg["pace48"], 10.0),
                "kappa": sh(wavg(d["uses"] / d["poss"], ww), lg["kappa"], 10.0),
                "oreb_t": sh(wavg(d["oreb"] / (d["fga"] - d["fgm"]).clip(lower=1), ww), lg["oreb_t"], kd),
                "dreb_t": sh(wavg(d["dreb"] / (d["o_fga"] - d["o_fgm"]).clip(lower=1), ww), lg["dreb_t"], kd),
                "ast_t": sh(wavg(d["ast"] / d["fgm"].clip(lower=1), ww), lg["ast_t"], kd),
                # defensive ratios: what opponents do against this team relative to league
                "d_p3": sh(wavg((d["o_fg3a"] / d["o_fga"]) / L["p3"], ww), 1.0, kd),
                "d_pct3": she(wavge((de["o_fg3m"] / de["o_fg3a"].clip(lower=1)) / L["pct3"]), 1.0, ks),
                "d_pctrim": she(wavge((de["o_rim_fgm"] / de["o_rim_fga"].clip(lower=1)) / L["pctrim"]), 1.0, ks),
                "d_pctmid": she(wavge((de["o_mid_fgm"] / de["o_mid_fga"].clip(lower=1)) / L["pctmid"]), 1.0, ks),
                "d_trip": sh(wavg((d["o_ft_trips"] / d["o_uses"]) / L["f_trip"], ww), 1.0, kd),
                "d_tov": sh(wavg((d["o_tov"] / d["o_uses"]) / L["f_tov"], ww), 1.0, kd),
                "games": int(len(d)),
            }
            rows[int(t)] = r
        self.T = rows
        # home court (spec §33): measured, not assumed. Ratio of home to away points per possession.
        te = tg[~tg["game_id"].isin(self._vol_only)] if self._vol_only else tg   # V44: efficiency from official games
        hp = te[te["team_id"] == te["home_team_id"]]
        ap = te[te["team_id"] != te["home_team_id"]]
        self._fit_score_residuals(games)
        self._fit_league_env(tg, season)
        if len(hp) >= 100:
            r = (hp["pts"].sum() / hp["poss"].sum()) / (ap["pts"].sum() / ap["poss"].sum())
            self.home_eff = float(np.sqrt(r))      # home x sqrt(r), away / sqrt(r)
        else:
            self.home_eff = 1.0
        # residual SD of game pace around the multiplicative pace model. Only games with measured possessions:
        # a final settled from an alternate source (score only, no possessions/periods) must not turn the SD into NaN
        g = usable(g, "pace")
        pred = np.array([self.expected_pace(int(h), int(a)) for h, a in zip(g["home_team_id"], g["away_team_id"])]) \
            if len(g) else np.array([])
        if len(g):
            actual = ((g["home_poss"] + g["away_poss"]) / 2 * 48 / (48 + 5 * (g["periods"] - 4))).to_numpy()
            self.pace_sd = float(np.std(actual - pred))
        else:
            self.pace_sd = 5.0

    def _fit_score_residuals(self, games: pd.DataFrame) -> None:
        """Predictive SDs of game margin and total, from an additive offence/defence/home model
        on regulation games (recency-weighted), inflated for degrees of freedom. These are the
        targets the joint simulation is calibrated to (spec §26: correlations from data)."""
        g = games[(games["periods"] == 4)].dropna(subset=["home_score", "away_score"])
        self.sd_margin_t, self.sd_total_t, self.score_corr = 14.0, 18.0, 0.2
        self.score_flags = []
        if len(g) < 300:
            self.score_flags.append("UNCALIBRATED_SCORE_VARIANCE")
            return
        teams = sorted(set(g["home_team_id"]) | set(g["away_team_id"]))
        ix = {t: i for i, t in enumerate(teams)}
        nt = len(teams)
        n = len(g)
        X = np.zeros((2 * n, 2 * nt + 1))
        y = np.concatenate([g["home_score"].to_numpy(float), g["away_score"].to_numpy(float)])
        hi = np.array([ix[t] for t in g["home_team_id"]])
        ai = np.array([ix[t] for t in g["away_team_id"]])
        X[np.arange(n), hi] = 1
        X[np.arange(n), nt + ai] = 1
        X[np.arange(n), -1] = 1
        X[n + np.arange(n), ai] = 1
        X[n + np.arange(n), nt + hi] = 1
        beta = np.linalg.lstsq(X, y, rcond=None)[0]
        res = y - X @ beta
        infl = np.sqrt(2 * n / (2 * n - X.shape[1]))
        rh, ra = res[:n] * infl, res[n:] * infl
        self.sd_margin_t = float(np.std(rh - ra))
        self.sd_total_t = float(np.std(rh + ra))
        self.score_corr = float(np.corrcoef(rh, ra)[0, 1])

    def _fit_league_env(self, tg: pd.DataFrame, season: int) -> None:
        """Season-to-season environment shift (e.g. 2026-27 scoring fell ~4 pts/game vs 2025-26)."""
        self.env_pace, self.env_eff, self.env_n = 1.0, 1.0, 0
        if not self.cfg.league_env or not len(tg):
            return
        cur = tg[np.array([_season_start(d) == season for d in tg["game_date_et"]])]
        if self.cfg.env_recent_games > 0:                    # challenger: the league's last N games only
            cur = cur.sort_values(["game_date_et", "game_id"]).tail(2 * self.cfg.env_recent_games)
        n = len(cur) / 2.0                                   # team-games -> games
        self.env_n = int(n)
        if n == 0:
            return
        w = tg["w"].to_numpy()
        lg_pace = float(np.average(tg["pace48"], weights=w))
        te, ce = tg, cur
        if self._vol_only:                                   # V44 box_volume: league efficiency from official games only
            te, ce = tg[~tg["game_id"].isin(self._vol_only)].copy(), cur[~cur["game_id"].isin(self._vol_only)]
            te["w"] = _recency_w(te, "team_id", self.cfg.hl_team_games, season, self.cfg.prior_season_weight)
            if not len(ce):
                ce = cur
        lg_ppp = float((te["pts"] * te["w"]).sum() / (te["poss"] * te["w"]).sum())
        cur_pace = float(cur["pace48"].mean())
        cur_ppp = float(ce["pts"].sum() / ce["poss"].sum())
        ne = len(ce) / 2.0 if self._vol_only else n          # V44: efficiency shrinks on the games it was measured on
        k = self.cfg.k_env_games
        self.env_pace = float((n * cur_pace / lg_pace + k) / (n + k))
        self.env_eff = float((ne * cur_ppp / lg_ppp + k) / (ne + k))

    def team(self, tid: int) -> dict:
        if tid in self.T:
            return self.T[tid]
        lg = self.LT
        return {"pace48": lg["pace48"], "kappa": lg["kappa"], "oreb_t": lg["oreb_t"], "dreb_t": lg["dreb_t"],
                "ast_t": lg["ast_t"], "d_p3": 1.0, "d_pct3": 1.0, "d_pctrim": 1.0, "d_pctmid": 1.0, "d_trip": 1.0,
                "d_tov": 1.0, "games": 0}

    def expected_pace(self, home: int, away: int) -> float:
        if self.cfg.pace_norm == "team_mean" and self.T:
            lgw = float(np.mean([v["pace48"] for v in self.T.values()]))
            return self.team(home)["pace48"] * self.team(away)["pace48"] / lgw
        lg = self.LT["pace48"]
        return lg * (self.team(home)["pace48"] / lg) * (self.team(away)["pace48"] / lg) * getattr(self, "env_pace", 1.0)

    def fingerprint(self) -> str:
        d = {"n": self.NAME, "v": self.VERSION, "cfg": self.cfg.digest(), "as_of": self.as_of, "np": int(len(self.P))}
        if self.cfg.pbp_estimate:        # V30: shadow only - a newly estimable game (e.g. recovered FTA) forces a new snapshot
            d["est"] = sorted(self.estimated_games)
        return sha(d)
