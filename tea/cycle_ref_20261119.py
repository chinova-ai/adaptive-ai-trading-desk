"""Host-side finite reference generator for the 2026-11-19 ET Guard cycle.

Input: raw Moomoo quote_cur_kline (ktype=2, num=60, autype=0) closes.
Output: pasted, comparison-only lookup blocks. No runtime arithmetic is
delegated to the Guard; every value it may use is enumerated here.

Run: python3 tea/cycle_ref_20261119.py
"""
from fractions import Fraction
from decimal import Decimal as D

# (date, close) chronological, oldest first, from quote_cur_kline autype=0.
# The final row is the in-progress 20261119 bar and is EXCLUDED from completed closes.
BARS = {
    "US.QQQ": [
        (20261022, "704.47"), (20261023, "704.40"), (20261026, "712.20"),
        (20261027, "721.25"), (20261028, "725.61"), (20261029, "715.34"),
        (20261030, "690.49"), (20261102, "681.09"), (20261103, "685.28"),
        (20261104, "691.95"), (20261105, "647.05"), (20261106, "656.10"),
        (20261109, "679.35"), (20261110, "674.76"), (20261111, "690.38"),
        (20261112, "688.17"), (20261113, "679.89"), (20261116, "661.75"),
        (20261117, "656.95"), (20261118, "659.51"), (20261119, "664.88"),
    ],
    "US.GOOGL": [
        (20260827, "340.65"), (20260828, "346.59"), (20260831, "339.35"),
        (20260901, "335.02"), (20260902, "337.12"), (20260903, "342.48"),
        (20260904, "338.46"), (20260908, "338.36"), (20260909, "330.65"),
        (20260910, "332.60"), (20260911, "338.50"), (20260914, "349.39"),
        (20260915, "344.98"), (20260916, "342.87"), (20260917, "347.33"),
        (20260918, "349.54"), (20260921, "354.97"), (20260922, "351.16"),
        (20260923, "337.83"), (20260924, "342.36"), (20260925, "343.92"),
        (20260928, "342.75"), (20260929, "340.92"), (20260930, "344.08"),
        (20261001, "338.24"), (20261002, "343.50"), (20261005, "346.47"),
        (20261006, "347.68"), (20261007, "350.50"), (20261008, "348.29"),
        (20261009, "351.66"), (20261012, "352.72"), (20261013, "353.78"),
        (20261014, "347.64"), (20261015, "349.22"), (20261016, "340.59"),
        (20261019, "344.18"), (20261020, "340.275"), (20261021, "334.76"),
        (20261022, "324.22"), (20261023, "320.21"), (20261026, "316.80"),
        (20261027, "320.58"), (20261028, "324.89"), (20261029, "283.82"),
        (20261030, "279.84"), (20261102, "278.99"), (20261103, "280.03"),
        (20261104, "288.93"), (20261105, "282.57"), (20261106, "284.78"),
        (20261109, "288.15"), (20261110, "287.38"), (20261111, "293.45"),
        (20261112, "298.70"), (20261113, "295.77"), (20261116, "283.72"),
        (20261117, "280.20"), (20261118, "282.44"), (20261119, "289.175"),
    ],
    "US.NVDA": [
        (20260827, "227.98"), (20260828, "217.55"), (20260831, "220.78"),
        (20260901, "217.44"), (20260902, "224.41"), (20260903, "228.45"),
        (20260904, "230.36"), (20260908, "225.73"), (20260909, "223.67"),
        (20260910, "218.36"), (20260911, "218.29"), (20260914, "210.96"),
        (20260915, "212.17"), (20260916, "213.90"), (20260917, "219.34"),
        (20260918, "222.27"), (20260921, "227.38"), (20260922, "228.87"),
        (20260923, "225.51"), (20260924, "224.58"), (20260925, "225.07"),
        (20260928, "228.86"), (20260929, "227.21"), (20260930, "228.38"),
        (20261001, "230.86"), (20261002, "233.95"), (20261005, "238.90"),
        (20261006, "239.24"), (20261007, "237.47"), (20261008, "230.48"),
        (20261009, "229.28"), (20261012, "226.32"), (20261013, "228.52"),
        (20261014, "221.30"), (20261015, "217.23"), (20261016, "214.13"),
        (20261019, "217.09"), (20261020, "216.47"), (20261021, "221.97"),
        (20261022, "212.21"), (20261023, "210.96"), (20261026, "216.00"),
        (20261027, "217.94"), (20261028, "215.38"), (20261029, "213.66"),
        (20261030, "204.64"), (20261102, "202.06"), (20261103, "206.69"),
        (20261104, "200.13"), (20261105, "181.60"), (20261106, "186.64"),
        (20261109, "178.67"), (20261110, "168.89"), (20261111, "173.73"),
        (20261112, "166.19"), (20261113, "162.85"), (20261116, "156.14"),
        (20261117, "155.46"), (20261118, "150.96"), (20261119, "153.445"),
    ],
}

TODAY = 20261119
THRESHOLD = {"US.QQQ": D("-0.05"), "US.GOOGL": D("-0.07"), "US.NVDA": D("-0.07")}
TIER_CAP = D("30000")
MAX_QTY = 170


def cents(s):
    return int((D(s) * 100).to_integral_value())


def completed(sym):
    return [(d, c) for d, c in BARS[sym] if d != TODAY]


def check(name, got, want, tol=0):
    if abs(got - want) > tol:
        raise SystemExit(f"FAIL {name}: got {got} want {want}")
    print(f"ok   {name} = {got}")


def ret20(bars, prov):
    closes = [D(c) for _, c in bars] + [D(prov)]
    return closes[-1] / closes[-21] - 1


def sma(n, bars, prov):
    closes = [D(c) for _, c in bars] + [D(prov)]
    w = closes[-n:]
    assert len(w) == n
    return sum(w) / n


# --- anchor: reproduce the deployed qqq-reference-0030 numbers exactly -------
q = completed("US.QQQ")
check("QQQ last close", D(q[-1][1]), D("659.51"))
check("QQQ last date", q[-1][0], 20261118)
check("QQQ SMA20 window sum", sum(D(c) for _, c in q[-20:]), D("13725.99"))
check("QQQ SMA20 (completed)", sum(D(c) for _, c in q[-20:]) / 20, D("686.2995"))
check("QQQ SMA20 window head", q[-20][0], 20261022)
check("QQQ SMA20 window tail", q[-1][0], 20261118)

# --- per-symbol screen on completed closes + today's provisional -----------
prov = {s: BARS[s][-1][1] for s in BARS}
results = {}
for s in ("US.GOOGL", "US.NVDA"):
    b = completed(s)
    assert len(b) >= 51
    assert all(b[i][0] < b[i + 1][0] for i in range(len(b) - 1))
    base = D(b[-20][1])
    trig_c = int((base * (1 + THRESHOLD[s])) * 100)  # floor toward zero, positive
    # conservative: a price at the truncated cent still satisfies ret20 <= threshold
    while D(trig_c) / 100 / base - 1 > THRESHOLD[s]:
        trig_c -= 1
    r = ret20(b, prov[s])
    s50 = sma(50, b, prov[s])
    s20 = sma(20, b, prov[s])
    target_c = int((s20.quantize(D("0.01"), rounding="ROUND_HALF_UP") * 100))
    results[s] = dict(base=base, base_date=b[-20][0], trig_c=trig_c, ret20=r,
                      sma50=s50, sma20=s20, target_c=target_c,
                      below=D(prov[s]) < s50)
    print(f"\n{s} base {base} @{b[-20][0]}  trigger {trig_c/100:.2f}  "
          f"price {prov[s]}  ret20 {float(r)*100:.4f}%  "
          f"ret20_ok={r <= THRESHOLD[s]}  sma50 {float(s50):.4f}  "
          f"below_sma50={D(prov[s]) < s50}  sma20 {float(s20):.4f} "
          f"target {target_c/100:.2f}")

# --- comparison tables ------------------------------------------------------
def band(sym, lo_pct, hi_pct, cap_c=None):
    """Per-cent ask -> floor(ask*0.95*100) stop, over an inclusive cents band."""
    px = D(prov[sym])
    lo = int((px * (1 + lo_pct) * 100).to_integral_value())
    hi = int((px * (1 + hi_pct) * 100).to_integral_value())
    if cap_c is not None:
        hi = min(hi, cap_c)
    rows = []
    for a in range(lo, hi + 1):
        stop = (95 * a) // 100          # exact integer floor, cents
        assert stop == int(D(a) * D("0.95"))
        assert stop < a
        rows.append((a, stop))
    return rows


def qty_at(sym, a_c):
    notional_c = int(TIER_CAP * 100)
    return min(min(notional_c // a_c, MAX_QTY), MAX_QTY)


print("\n--- GOOGL ---")
g = results["US.GOOGL"]
gt = band("US.GOOGL", D("-0.03"), D("0.03"), cap_c=g["target_c"] - 1)
print(f"rows {len(gt)}  {gt[0][0]/100:.2f}..{gt[-1][0]/100:.2f}  "
      f"cap=target {g['target_c']/100:.2f} -0.01")
qs = sorted({qty_at("US.GOOGL", a) for a, _ in gt})
print("distinct qty:", [(q, min(a for a, _ in gt if qty_at('US.GOOGL', a) == q) / 100)
                        for q in qs])

print("\n--- NVDA ---")
n = results["US.NVDA"]
nt = band("US.NVDA", D("-0.03"), D("0.03"), cap_c=n["target_c"] - 1)
print(f"rows {len(nt)}  {nt[0][0]/100:.2f}..{nt[-1][0]/100:.2f}")
qs = sorted({qty_at("US.NVDA", a) for a, _ in nt})
print("distinct qty:", [(q, min(a for a, _ in nt if qty_at('US.NVDA', a) == q) / 100)
                        for q in qs])

# --- emit the prompt fragment ----------------------------------------------
def target_ranges(rows, s19):
    """ask-range -> round(sma20,2) where sma20 includes the provisional ask."""
    out = []
    lo = rows[0][0]
    prev = None
    for a, _ in rows:
        t = int(((s19 + D(a) / 100) / 20).quantize(D("0.01"), rounding="ROUND_HALF_UP") * 100)
        if t != prev:
            if prev is not None:
                out.append((lo, a - 1, prev))
            lo = a
            prev = t
    out.append((lo, rows[-1][0], prev))
    return out


def emit(name, sym, s, rows):
    b = completed(sym)
    s19 = sum(D(c) for _, c in b[-19:])
    s49 = sum(D(c) for _, c in b[-49:])
    tgt = target_ranges(rows, s19)
    out = []
    out.append(f"[{name}] 2026-11-19 New York regular session, 15:45 ET entry cycle only.")
    out.append(
        f"- ret20 base close {s['base']} dated {s['base_date']}. Numeric candidate only if "
        f"the provisional last price is <= {s['trig_c']/100:.2f}. Ret20 at that price is "
        f"<= {THRESHOLD[sym]} as a fraction. "
        f"Above {s['trig_c']/100:.2f} reject DIP_RETURN_LEG_NOT_MET; do not compute ret20.")
    w49 = b[-49:]
    out.append(
        f"- SMA50 gate window: 49 completed raw closes, oldest {w49[0][0]}={w49[0][1]}, "
        f"newest {w49[-1][0]}={w49[-1][1]}, integer-cent sum {int(s49*100)}. Numeric candidate "
        f"only if every dated close in this 49-close window matches the newly retrieved "
        f"unadjusted series exactly (full window, not endpoints or sum alone) AND the "
        f"provisional last price < {float(s['sma50']):.4f}. Otherwise reject "
        f"CLOSE_NOT_BELOW_SMA50 or CALCULATION_UNVERIFIED.")
    out.append("- SMA50 window closes (oldest to newest): "
               + "; ".join(f"{d}={c}" for d, c in w49))
    out.append(
        f"- Stop basis: stop = floor(0.95 x ask) to the cent, precomputed below. "
        f"The 19 completed closes from {b[-19][0]} carry integer-cent sum {int(s19*100)}.")
    out.append("- TARGET table, ask range (inclusive) -> targeted round(sma20,2):")
    for lo, hi, t in tgt:
        out.append(f"  {lo/100:.2f}..{hi/100:.2f} -> {t/100:.2f}")
    out.append(f"- QTY: " + "; ".join(f"ask<={lim:.2f} -> {q}" for lim, q in qty_breaks(sym, rows))
               + "; then the smaller of that and the sim_trade_max_buy_sell maximum, capped at 170.")
    out.append("- STOP table, ask->stop, explicit integer-cent pairs (grouped by dime):")
    cur = None
    line = []
    for a, st in rows:
        dime = a // 10
        if dime != cur:
            if line:
                out.append("  " + " ".join(line))
            line = []
            cur = dime
        line.append(f"{a/100:.2f}={st/100:.2f}")
    if line:
        out.append("  " + " ".join(line))
    out.append(
        f"- Band {rows[0][0]/100:.2f}..{rows[-1][0]/100:.2f} inclusive. An observed ask "
        f"outside this band, or a target row that would not satisfy stop < ask < target, "
        f"means NO_TRADE (BAND_NOT_ENUMERATED / TARGET_NOT_ABOVE_ENTRY); never extrapolate.")
    return "\n".join(out)


def qty_breaks(sym, rows):
    """[(max_ask_still_holding_this_qty, qty)] in ascending ask order."""
    out = []
    prev = None
    hi = None
    for a, _ in rows:
        q = qty_at(sym, a)
        if q != prev:
            if prev is not None:
                out.append((hi / 100, prev))
            prev = q
        hi = a
    out.append((hi / 100, prev))
    return out


frag = []
for sym, rows, nm in (("US.NVDA", nt, "NVDA"), ("US.GOOGL", gt, "GOOGL")):
    frag.append(emit(nm, sym, results[sym], rows))
open("logs/session/2026-11-19-guard-reference.txt", "w").write(
    "\n\n".join(frag) + "\n")
print("\nwrote logs/session/2026-11-19-guard-reference.txt")
