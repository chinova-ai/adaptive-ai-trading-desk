"""Pre-registered rule studies on local daily bars. Research only, never a broker.

A study is a JSON spec: universe, family, and the rule parameters. The spec is
declared before the run and recorded verbatim in the output, so a later reader
can tell whether the rule was measured or fitted. Output is a
`research_proposal` artifact with `authority: NONE` - it can recommend a change
but can never authorize an order or edit a live rail.

Families:
  dip_recovery   the deployed dip sleeve, optional SPY trend filter and halt model
  trend_follow   long while close > SMA(n), exit on the close

Fill model: configurable slippage, $0.99 per order, $0.000166 per share sold.
Stops are checked before targets; a gap through a level fills at the open.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRESET_DIR = ROOT / "skills" / "research-harness" / "presets"
DEFAULT_BARS = ROOT / "data" / "daily"
SESSION_DIR = ROOT / "logs" / "session"
WINDOW_SESSIONS = 6

COMMON_DEFAULTS = {
    "slippage_bps": 5.0,
    "fee_per_order": 0.99,
    "activity_per_share": 0.000166,
    "start_cash": 100_000.0,
    "window_sessions": WINDOW_SESSIONS,
}

DIP_DEFAULTS = {
    "ret20_lookback": 20,
    "sma_long": 50,
    "sma_short": 20,
    "etf_threshold": -0.05,
    "equity_threshold": -0.07,
    "stop_pct": 0.05,
    "max_hold": 5,
    "size_usd": 30_000.0,
    "gross_usd": 120_000.0,
    "max_positions": 4,
    "max_qty": 170,
    "halt_mode": "daily",
    "daily_loss_usd": 2_500.0,
    "absolute_floor_usd": 97_500.0,
    "drawdown_floor_usd": 94_000.0,
    "trend_filter": "none",
    "decompose_overnight": False,
}

TREND_DEFAULTS = {"sma": 200}

FAMILY_DEFAULTS = {"dip_recovery": DIP_DEFAULTS, "trend_follow": TREND_DEFAULTS}

CAVEATS = [
    "In-sample measurement; a rule chosen after seeing these numbers is fitted, not validated",
    "Daily-bar fills; a live stop polled every 15 minutes can fill worse than the modelled level",
    "Overlapping windows are not independent, so the window sd understates true uncertainty",
    "No earnings gate, no Scout brief and no liquidity screen inside this study",
    "Research artifact: authority NONE, broker_writes 0; it cannot authorize or size an order",
]


class StudySpecError(ValueError):
    pass


def load_preset(name: str) -> dict:
    path = PRESET_DIR / f"{name}.json"
    if not path.exists():
        raise StudySpecError(f"unknown preset {name!r}; known: {sorted(p.stem for p in PRESET_DIR.glob('*.json'))}")
    return json.loads(path.read_text())


def list_presets() -> list[str]:
    return sorted(p.stem for p in PRESET_DIR.glob("*.json"))


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise StudySpecError(msg)


def normalise(spec: dict) -> dict:
    """Fill defaults and reject a spec that cannot be measured as written."""
    _require(isinstance(spec, dict), "spec must be an object")
    allowed = {"study_id", "family", "universe", "etfs", "symbol", "bars_dir",
               "notes", "extra_caveats", "recommendation", "requested_change", "params"}
    allowed |= set(COMMON_DEFAULTS) | set(DIP_DEFAULTS) | set(TREND_DEFAULTS)
    unknown = set(spec) - allowed
    _require(not unknown, f"unknown spec keys: {sorted(unknown)}")
    family = spec.get("family")
    _require(family in FAMILY_DEFAULTS, f"family must be one of {sorted(FAMILY_DEFAULTS)}")
    other = (set(TREND_DEFAULTS) | {"symbol"}) if family == "dip_recovery" else set(DIP_DEFAULTS)
    stray = set(spec) & other
    _require(not stray, f"params from another family: {sorted(stray)}")
    out = {k: v for k, v in COMMON_DEFAULTS.items()}
    out.update({k: v for k, v in FAMILY_DEFAULTS[family].items()})
    for key, value in spec.items():
        if key not in ("params", "extra_caveats", "notes", "recommendation", "requested_change"):
            out[key] = value
    params = spec.get("params") or {}
    _require(isinstance(params, dict), "params must be an object")
    unknown = set(params) - set(FAMILY_DEFAULTS[family]) - set(COMMON_DEFAULTS)
    _require(not unknown, f"unknown params for {family}: {sorted(unknown)}")
    out.update(params)
    out["family"] = family

    if family == "trend_follow":
        _require(isinstance(out.get("symbol"), str) and bool(out["symbol"]), "trend_follow requires a symbol")
        out.setdefault("universe", [out["symbol"]])
    _require(isinstance(out.get("universe"), list) and bool(out["universe"]), "universe must be a non-empty list")
    out.setdefault("etfs", [])
    if family == "dip_recovery":
        _require(set(out["etfs"]) <= set(out["universe"]), "etfs must be a subset of universe")
        _require(out["etf_threshold"] < 0 and out["equity_threshold"] < 0, "dip thresholds must be negative")
        _require(0 < out["stop_pct"] < 1, "stop_pct must be in (0, 1)")
        _require(out["halt_mode"] in ("daily", "absolute"), "halt_mode must be 'daily' or 'absolute'")
        _require(out["trend_filter"] in ("none", "spy_above_sma_long"),
                 "trend_filter must be 'none' or 'spy_above_sma_long'")
        _require(out["sma_long"] > out["ret20_lookback"], "sma_long must exceed ret20_lookback")
    else:
        _require(isinstance(out["sma"], int) and out["sma"] >= 5, "sma must be an int >= 5")
    _require(out["window_sessions"] >= 2, "window_sessions must be >= 2")
    _require(out["slippage_bps"] >= 0 and out["fee_per_order"] >= 0, "costs must be non-negative")
    return out


def _paths(spec: dict, bars_dir: Path | None) -> dict[str, Path]:
    base = Path(bars_dir or spec.get("bars_dir") or DEFAULT_BARS)
    symbols = list(spec["universe"]) if spec["family"] == "dip_recovery" else [spec["symbol"]]
    out = {}
    for sym in symbols:
        path = base / f"US_{sym}_1d.jsonl"
        if not path.exists():
            raise StudySpecError(f"missing bars for {sym}: {path}")
        out[sym] = path
    return out


def load_bars(sym: str, bars_dir: Path | None = None) -> dict[str, dict]:
    path = Path(bars_dir or DEFAULT_BARS) / f"US_{sym}_1d.jsonl"
    rows = [json.loads(l) for l in path.read_text().splitlines() if l.strip()]
    return {r["ts"][:10]: r for r in sorted(rows, key=lambda r: r["ts"])}


def data_digest(paths: dict[str, Path]) -> str:
    h = hashlib.sha256()
    for sym in sorted(paths):
        h.update(sym.encode())
        h.update(paths[sym].read_bytes())
    return h.hexdigest()


def _sma(values: list[float], n: int, i: int) -> float:
    return sum(values[i - n + 1:i + 1]) / n


def _window_stats(curve: list[float], first: int, w: int) -> dict:
    idx = list(range(first, len(curve) - w))
    xs = [(curve[i + w] / curve[i] - 1) * 100 for i in idx]
    if not xs:
        return {"n": 0}
    mean = sum(xs) / len(xs)
    sd = (sum((x - mean) ** 2 for x in xs) / (len(xs) - 1)) ** 0.5 if len(xs) > 1 else 0.0
    s = sorted(xs)
    p = lambda q: s[min(len(s) - 1, int(len(s) * q))]
    return {"n": len(xs), "mean_pct": round(mean, 3), "sd_pct": round(sd, 3),
            "p10_pct": round(p(0.10), 3), "p90_pct": round(p(0.90), 3),
            "worst_pct": round(s[0], 3), "best_pct": round(s[-1], 3),
            "positive_pct": round(sum(1 for x in xs if x > 0) / len(xs) * 100, 1),
            "_idx": idx, "_xs": xs}


def _dip(spec: dict, bars: dict[str, dict[str, dict]], dates: list[str]) -> dict:
    slip = spec["slippage_bps"] / 10_000.0
    fee, act = spec["fee_per_order"], spec["activity_per_share"]
    price = lambda d, s, f: bars[s][d][f] if d in bars[s] else None
    close = {s: [price(d, s, "close") for d in dates] for s in spec["universe"]}
    sma_long = {s: [None] * len(dates) for s in spec["universe"]}
    sma_short = {s: [None] * len(dates) for s in spec["universe"]}
    n = len(dates)
    for s in spec["universe"]:
        c = close[s]
        for i in range(spec["sma_long"] - 1, n):
            if None not in c[i - spec["sma_long"] + 1:i + 1]:
                sma_long[s][i] = _sma(c, spec["sma_long"], i)
        for i in range(spec["sma_short"] - 1, n):
            if None not in c[i - spec["sma_short"] + 1:i + 1]:
                sma_short[s][i] = _sma(c, spec["sma_short"], i)

    cash = spec["start_cash"]
    pos: dict[str, dict] = {}
    curve: list[float] = []
    trades: list[dict] = []
    halted_days, deep_halt, prev_eq = 0, False, spec["start_cash"]
    warmup = spec["sma_long"]

    def exit_pos(s: str, px: float, j: int, tag: str) -> None:
        nonlocal cash
        p = pos.pop(s)
        cash += p["qty"] * px - fee - act * p["qty"]
        trades.append({"sym": s, "entry": round(p["entry"], 2), "exit": round(px, 2),
                       "ret_pct": round((px * p["qty"] - p["cost"]) / p["cost"] * 100, 3),
                       "days": j - p["i"], "i": p["i"], "j": j, "exit_reason": tag})

    for i, d in enumerate(dates):
        for s in list(pos):
            bar = bars[s].get(d)
            if bar is None:
                continue
            p = pos[s]
            if bar["open"] <= p["stop"]:
                exit_pos(s, bar["open"], i, "stop_gap")
            elif bar["low"] <= p["stop"]:
                exit_pos(s, p["stop"], i, "stop")
            elif bar["open"] >= p["target"]:
                exit_pos(s, bar["open"], i, "target_gap")
            elif bar["high"] >= p["target"]:
                exit_pos(s, p["target"], i, "target")
            elif i - p["i"] >= spec["max_hold"]:
                exit_pos(s, bar["close"], i, "hold_cap")

        eq = cash + sum(p["qty"] * (bars[s].get(d) or {}).get("close", p["entry"]) for s, p in pos.items())
        limit = spec["absolute_floor_usd"] if spec["halt_mode"] == "absolute" else prev_eq - spec["daily_loss_usd"]
        blocked = deep_halt
        if eq <= spec["drawdown_floor_usd"]:
            for s in list(pos):
                exit_pos(s, bars[s][d]["close"], i, "drawdown_flatten")
            deep_halt = blocked = True
        elif eq <= limit:
            for s in list(pos):
                exit_pos(s, bars[s][d]["close"], i, "daily_halt")
            halted_days += 1
            eq, blocked = cash, True
        curve.append(eq)
        prev_eq = eq
        if blocked or i < warmup or i >= n - 1:
            continue

        if spec["trend_filter"] == "spy_above_sma_long":
            c, m = close.get("SPY", [None])[i], sma_long.get("SPY", [None])[i]
            if c is None or m is None or c <= m:
                continue
        cands = []
        for s in spec["universe"]:
            c = close[s][i]
            if c is None or sma_long[s][i] is None or s in pos:
                continue
            thr = spec["etf_threshold"] if s in spec["etfs"] else spec["equity_threshold"]
            ret20 = c / close[s][i - spec["ret20_lookback"]] - 1
            if ret20 <= thr and c < sma_long[s][i]:
                cands.append((ret20, s))
        if not cands:
            continue
        cands.sort(key=lambda t: (t[0], 0 if t[1] in spec["etfs"] else 1, t[1]))
        for _ret20, s in cands:
            if len(pos) >= spec["max_positions"]:
                break
            gross = sum(p["cost"] for p in pos.values())
            if gross >= spec["gross_usd"]:
                break
            entry = close[s][i] * (1 + slip)
            target = round(sma_short[s][i], 2)
            stop = math.floor(entry * (1 - spec["stop_pct"]) * 100) / 100
            if not (stop < entry < target):
                continue
            notional = min(spec["size_usd"], spec["gross_usd"] - gross)
            qty = min(spec["max_qty"], int(notional / entry))
            if qty < 1:
                continue
            cost = qty * entry + fee
            if cost > cash:
                continue
            cash -= cost
            pos[s] = {"qty": qty, "entry": entry, "stop": stop, "target": target, "cost": cost, "i": i}
            break

    w = spec["window_sessions"]
    windows = _window_stats(curve, warmup, w)
    rets = [curve[i] / curve[i - 1] - 1 for i in range(warmup + 1, len(curve))]
    mean = sum(rets) / len(rets)
    sd = (sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)) ** 0.5
    peak, dd = curve[warmup], 0.0
    for v in curve[warmup:]:
        peak = max(peak, v)
        dd = max(dd, (peak - v) / peak * 100)
    wins = [t for t in trades if t["ret_pct"] > 0]
    idx = windows.pop("_idx", [])
    xs = windows.pop("_xs", [])
    results = {
        "sessions": n, "trades": len(trades), "exposure_sessions": None,
        "hit_pct": round(len(wins) / len(trades) * 100, 1) if trades else 0.0,
        "mean_trade_pct": round(sum(t["ret_pct"] for t in trades) / len(trades), 3) if trades else 0.0,
        "total_return_pct": round((curve[-1] / spec["start_cash"] - 1) * 100, 2),
        "max_dd_pct": round(dd, 2),
        "sharpe": round(mean / sd * (252 ** 0.5), 2) if sd else 0.0,
        "halt_days": halted_days, "deep_halt": deep_halt, "halt_mode": spec["halt_mode"],
        "window_sessions": w, "window_windows": len(xs),
        **{f"window_{k}": v for k, v in windows.items()},
        "window_worst_start": dates[idx[xs.index(min(xs))]] if xs else None,
        "window_best_start": dates[idx[xs.index(max(xs))]] if xs else None,
    }
    out = {"results": results, "trades": trades}
    if spec["decompose_overnight"]:
        legs = []
        for t in trades:
            ds = [dates[k] for k in range(t["i"], t["j"] + 1)]
            on = sum(math.log(bars[t["sym"]][ds[k]]["open"] / bars[t["sym"]][ds[k - 1]]["close"])
                     for k in range(1, len(ds)))
            intra = sum(math.log(bars[t["sym"]][ds[k]]["close"] / bars[t["sym"]][ds[k]]["open"])
                        for k in range(1, len(ds)))
            legs.append({"trade_pct": t["ret_pct"], "overnight_pct": round(on * 100, 3),
                         "intraday_pct": round(intra * 100, 3)})
        out["overnight_decomposition"] = {
            "n": len(legs),
            "mean_trade_pct": round(sum(l["trade_pct"] for l in legs) / len(legs), 3) if legs else 0.0,
            "mean_overnight_pct": round(sum(l["overnight_pct"] for l in legs) / len(legs), 3) if legs else 0.0,
            "mean_intraday_pct": round(sum(l["intraday_pct"] for l in legs) / len(legs), 3) if legs else 0.0,
            "share_overnight_gt_intraday_pct": round(
                sum(1 for l in legs if l["overnight_pct"] > l["intraday_pct"]) / len(legs) * 100, 1) if legs else 0.0,
        }
    return out


def _trend(spec: dict, bars: dict[str, dict]) -> dict:
    sym, window = spec["symbol"], spec["sma"]
    slip = spec["slippage_bps"] / 10_000.0
    fee, act = spec["fee_per_order"], spec["activity_per_share"]
    dates = sorted(bars[sym])
    c = [bars[sym][d]["close"] for d in dates]
    n = len(c)
    cash, shares, in_pos, entry_eq = spec["start_cash"], 0.0, False, 0.0
    curve, trades = [], []
    for i in range(window, n):
        want = c[i] > _sma(c, window, i)
        if in_pos and not want:
            px = c[i] * (1 - slip)
            cash = shares * px - fee - act * shares
            trades.append({"exit": round(px, 2), "ret_pct": round((cash / entry_eq - 1) * 100, 3),
                           "exit_reason": "sma_cross"})
            shares, in_pos = 0.0, False
        elif not in_pos and want:
            entry_eq = curve[-1] if curve else spec["start_cash"]
            px = c[i] * (1 + slip)
            shares = (entry_eq - fee) / px
            cash = entry_eq - shares * px - fee
            in_pos = True
        curve.append(cash + shares * c[i])
    if in_pos:
        px = c[-1] * (1 - slip)
        cash = shares * px - fee - act * shares
        trades.append({"exit": round(px, 2), "ret_pct": round((cash / entry_eq - 1) * 100, 3),
                       "exit_reason": "end_of_sample"})
        curve.append(cash)
    w = spec["window_sessions"]
    windows = _window_stats(curve, 0, w)
    rets = [curve[i] / curve[i - 1] - 1 for i in range(1, len(curve))]
    mean = sum(rets) / len(rets)
    sd = (sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)) ** 0.5
    peak, dd = curve[0], 0.0
    for v in curve:
        peak = max(peak, v)
        dd = max(dd, (peak - v) / peak * 100)
    wins = [t for t in trades if t["ret_pct"] > 0]
    exposure = sum(1 for i in range(window, n) if c[i] > _sma(c, window, i))
    idx = windows.pop("_idx", [])
    xs = windows.pop("_xs", [])
    results = {
        "sessions": n, "trades": len(trades), "exposure_sessions": exposure,
        "exposure_pct": round(exposure / (n - window) * 100, 1),
        "hit_pct": round(len(wins) / len(trades) * 100, 1) if trades else 0.0,
        "mean_trade_pct": round(sum(t["ret_pct"] for t in trades) / len(trades), 3) if trades else 0.0,
        "total_return_pct": round((curve[-1] / spec["start_cash"] - 1) * 100, 2),
        "max_dd_pct": round(dd, 2),
        "sharpe": round(mean / sd * (252 ** 0.5), 2) if sd else 0.0,
        "halt_days": 0, "deep_halt": False, "halt_mode": "none",
        "window_sessions": w, "window_windows": len(xs),
        **{f"window_{k}": v for k, v in windows.items()},
        "window_worst_start": dates[window + idx[xs.index(min(xs))]] if xs else None,
        "window_best_start": dates[window + idx[xs.index(max(xs))]] if xs else None,
    }
    return {"results": results, "trades": trades}


def run(spec: dict, bars_dir: Path | None = None, *, now_utc: datetime | None = None) -> dict:
    spec = normalise(spec)
    paths = _paths(spec, bars_dir)
    if spec["family"] == "dip_recovery":
        bars = {s: load_bars(s, bars_dir or spec.get("bars_dir")) for s in spec["universe"]}
        dates = sorted(set.intersection(*(set(b) for b in bars.values())))
        if len(dates) < spec["sma_long"] + 10:
            raise StudySpecError(f"only {len(dates)} common sessions; need at least {spec['sma_long'] + 10}")
        body = _dip(spec, bars, dates)
        sample = {"universe": list(spec["universe"]), "first": dates[0], "last": dates[-1],
                  "sessions": len(dates), "signal_eligible_from": dates[spec["sma_long"]],
                  "windows": max(0, len(dates) - spec["sma_long"] - spec["window_sessions"]),
                  "in_sample": True}
    else:
        bars = {spec["symbol"]: load_bars(spec["symbol"], bars_dir or spec.get("bars_dir"))}
        dates = sorted(bars[spec["symbol"]])
        if len(dates) < spec["sma"] + spec["window_sessions"] + 2:
            raise StudySpecError(f"only {len(dates)} sessions for {spec['symbol']}; need more than SMA window")
        body = _trend(spec, bars)
        first_usable = spec["sma"]
        sample = {"universe": [spec["symbol"]], "first": dates[0], "last": dates[-1],
                  "sessions": len(dates), "signal_eligible_from": dates[first_usable],
                  "windows": max(0, len(dates) - first_usable - spec["window_sessions"]),
                  "in_sample": True}

    study = {
        "generated_by": "tea.research_harness",
        "model": "DAILY_BAR_RESEARCH_SIMULATED_FILLS",
        "broker_writes": 0,
        "study_id": spec.get("study_id", spec["family"]),
        "family": spec["family"],
        "generated_at_utc": (now_utc or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data_sha256": data_digest(paths),
        "spec": spec,
        "sample": sample,
        "results": body["results"],
        "caveats": CAVEATS + list(spec.get("extra_caveats") or []),
    }
    if spec.get("notes"):
        study["notes"] = spec["notes"]
    study.update({k: v for k, v in body.items() if k != "results"})
    return study


def proposal_id(study: dict) -> str:
    payload = {k: study[k] for k in ("study_id", "spec", "sample", "results")}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()[:24]


def build_proposal(study: dict, *, recommendation: str = "KEEP_CURRENT",
                   requested_change: dict | None = None) -> dict:
    proposal = {
        "type": "research_proposal",
        "version": 1,
        "authority": "NONE",
        "proposal_id": proposal_id(study),
        "study_id": study["study_id"],
        "generated_at_utc": study["generated_at_utc"],
        "data_sha256": study["data_sha256"],
        "broker_writes": 0,
        "study_spec": study["spec"],
        "sample": {
            "universe": study["sample"]["universe"],
            "first": study["sample"]["first"],
            "last": study["sample"]["last"],
            "sessions": study["sample"]["sessions"],
            "windows": study["sample"]["windows"],
            "in_sample": True,
        },
        "rule": {k: v for k, v in study["spec"].items() if k not in ("study_id", "bars_dir", "extra_caveats", "notes", "recommendation", "requested_change")},
        "fill_model": {
            "entry": f"close {'+' if study['spec']['slippage_bps'] else '-'}{study['spec']['slippage_bps']:g} bp",
            "costs": f"{study['spec']['fee_per_order']:.2f} per order + {study['spec']['activity_per_share']:g} per share sold",
            "stops": "checked before targets; a gap through a level fills at the open",
        },
        "results": {k: v for k, v in study["results"].items() if not k.startswith("_")},
        "caveats": study["caveats"],
        "recommendation": recommendation,
    }
    if requested_change is not None:
        proposal["requested_change"] = requested_change
    return proposal


def verify(proposal: dict, bars_dir: Path | None = None) -> dict:
    """Recompute a proposal from the bars it claims to use. Fails closed on any drift."""
    from .contracts import check_research_proposal
    check_research_proposal(proposal)
    study = run(proposal["study_spec"], bars_dir)
    if proposal["data_sha256"] != study["data_sha256"]:
        raise StudySpecError("DATA_CHANGED: the bars no longer hash to the proposal's data_sha256")
    if proposal["proposal_id"] != proposal_id(study):
        raise StudySpecError("PROPOSAL_ID_MISMATCH: recomputed results differ from the proposal")
    expected = {k: v for k, v in study["results"].items() if not k.startswith("_")}
    if proposal["results"] != expected:
        raise StudySpecError("RESULTS_MISMATCH: recomputed results differ from the proposal")
    return study


def _now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tea.research_harness", description=__doc__.splitlines()[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--preset")
    src.add_argument("--spec", type=Path)
    src.add_argument("--list", action="store_true")
    src.add_argument("--verify", type=Path, metavar="PROPOSAL")
    ap.add_argument("--bars-dir", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--emit-proposal", action="store_true")
    args = ap.parse_args(argv)
    if args.list:
        print("\n".join(list_presets()))
        return 0
    if args.verify:
        proposal = json.loads(args.verify.read_text())
        study = verify(proposal, args.bars_dir)
        print(f"PASS {proposal['proposal_id']} {proposal['study_id']} "
              f"data {study['data_sha256'][:12]} windows {study['results']['window_windows']}")
        return 0
    spec = load_preset(args.preset) if args.preset else json.loads(args.spec.read_text())
    study = run(spec, args.bars_dir)
    out = args.out or SESSION_DIR / f"{_now_stamp()}-{study['study_id']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(study, indent=2, sort_keys=True) + "\n")
    r = study["results"]
    print(f"{study['study_id']}: {r['trades']} trades, hit {r['hit_pct']}%, "
          f"mean {r['mean_trade_pct']}%, total {r['total_return_pct']}%, dd {r['max_dd_pct']}%, "
          f"window mean {r.get('window_mean_pct')}% worst {r.get('window_worst_pct')}%")
    print(f"wrote {out}")
    if args.emit_proposal:
        change = spec.get("requested_change")
        rec = spec.get("recommendation", "PROPOSE_CHANGE" if change else "KEEP_CURRENT")
        proposal = build_proposal(study, recommendation=rec, requested_change=change)
        path = SESSION_DIR / f"{_now_stamp()}-research-proposal-{study['study_id']}.json"
        path.write_text(json.dumps(proposal, indent=2, sort_keys=True) + "\n")
        print(f"proposal {proposal['proposal_id']} -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
