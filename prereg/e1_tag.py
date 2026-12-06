#!/usr/bin/env python3
"""E1-v1 宏观事件过滤：给主线单打事件窗口标签（只读，不改主线）。

用法：python3 -I e1_tag.py E1-events.csv 备份1.json [备份2.json ...]
  - 备份：p1.2（v3_plans）或 p1.3（v33_plans）页面导出的 JSON。
  - 事件表：CSV，列 date_et,time_et,type,source；时间是美东当地时间，脚本按夏令时/冬令时换算成 UTC。
输出：屏幕上的计数（窗口内 n 不到 40 时不显示收益，避免偷看）；同目录写 E1-tags.csv。
规则全部按已冻结的预注册（SHA256 359f4e3d…6298737），这里不得改动。
"""
import csv, json, math, sys, os
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

FREEZE_MS = int(datetime(2026, 12, 6, 7, 55, 18, tzinfo=timezone.utc).timestamp() * 1000)
H = 3600_000
WIN = 2 * H                      # 窗口 [T-2h, T+2h]
WEEK = 7 * 24 * H
COST = {"BTCUSDT": 3.4e-4, "XAUUSDT": 0.6e-4}   # 往返成本，同影子终端
SKIP = {"wait", "nofill", "open", "pending", "waiting", None}
ET = ZoneInfo("America/New_York")
TYPES = {"CPI", "NFP", "FOMC"}

def load_events(p):
    ev = []
    with open(p, encoding="utf-8") as f:
        for row in csv.DictReader(r for r in f if not r.lstrip().startswith("#")):
            t = row["type"].strip().upper()
            if t not in TYPES:
                sys.exit(f"事件类型不在冻结清单内：{t}")
            d = datetime.fromisoformat(f'{row["date_et"].strip()}T{row["time_et"].strip()}').replace(tzinfo=ET)
            ev.append((int(d.timestamp() * 1000), t, row["date_et"].strip()))
    if not ev:
        sys.exit("事件表是空的：先按官方日程填好再打标签。")
    return sorted(ev)

def plans_of(p):
    j = json.load(open(p, encoding="utf-8"))
    d = j.get("data", {})
    for key, line in (("v3_plans", "p1.2"), ("v33_plans", "p1.3")):
        if key in d:
            v = d[key]
            return line, (json.loads(v) if isinstance(v, str) else v)
    sys.exit(f"{os.path.basename(p)} 不是 p1.2/p1.3 备份，跳过不了，请只放主线备份。")

def net_r(p):
    res, plan, sym = p.get("res") or {}, p.get("aiPlan") or {}, p.get("sym")
    if plan.get("stop") is None or res.get("state") in SKIP or res.get("cancelled"):
        return None
    E, R = res.get("E"), res.get("R")
    if not isinstance(E, (int, float)) or not isinstance(R, (int, float)) or sym not in COST:
        return None
    risk = abs(plan["stop"] - E)
    return None if risk <= 0 else R - COST[sym] * E / risk

def tag(t, ev):
    for T, typ, d in ev:
        if T - WIN <= t <= T + WIN:
            return "in", f"{typ} {d}"
    for T, typ, d in ev:
        for s in (-WEEK, WEEK):
            P = T + s
            if P - WIN <= t <= P + WIN and not any(abs(P - U) <= 2 * WIN for U, _, _ in ev):
                return "placebo", f"{typ} {d} {'前' if s < 0 else '后'}一周"
    return "out", ""

def stats(x):
    n = len(x)
    if n < 2: return n, float("nan"), float("nan"), float("nan")
    m = sum(x) / n
    sd = math.sqrt(sum((v - m) ** 2 for v in x) / (n - 1))
    se = sd / math.sqrt(n)
    return n, m, (m / se if se > 0 else float("nan")), se

def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    ev = load_events(sys.argv[1])
    rows, seen = [], set()
    for p in sys.argv[2:]:
        line, plans = plans_of(p)
        for pl in plans:
            k = (line, pl.get("id"))
            if k in seen: continue
            seen.add(k)
            r = net_r(pl)
            et = (pl.get("res") or {}).get("entryT")
            if r is None or not isinstance(et, (int, float)) or et < FREEZE_MS:
                continue
            g, why = tag(et, ev)
            rows.append(dict(line=line, id=pl.get("id"), sym=pl.get("sym"), entryT=et,
                             entry_utc=datetime.fromtimestamp(et / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M"),
                             group=g, event=why, netR=round(r, 4)))
    rows.sort(key=lambda r: r["entryT"])
    out = os.path.join(os.path.dirname(os.path.abspath(sys.argv[1])), "E1-tags.csv")
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["line"])
        w.writeheader(); w.writerows(rows)
    last_ev = datetime.fromtimestamp(ev[-1][0] / 1000, timezone.utc).date()
    print(f"冻结后已结算主线单 {len(rows)} 笔（事件表覆盖到 {last_ev}）")
    grp = {g: [r["netR"] for r in rows if r["group"] == g] for g in ("in", "placebo", "out")}
    print(f"窗口内 {len(grp['in'])} 笔 | 安慰剂 {len(grp['placebo'])} 笔 | 窗口外 {len(grp['out'])} 笔")
    n_in = len(grp["in"])
    if n_in < 40:
        print("窗口内不到 40 笔：按预注册只计数，不显示收益。")
        return
    n, m, z, se = stats(grp["in"])
    print(f"窗口内 n={n} 均值 {m:+.3f}R z={z:+.2f} 95%CI [{m-1.96*se:+.3f}, {m+1.96*se:+.3f}]")
    if n < 60:
        hit = m >= 0.15 and z >= 1
        print("n=40 早退检查：" + ("触发 → 收掉，记为不通过" if hit else "未触发，继续"))
        return
    a, b = grp["in"][: n // 2], grp["in"][n // 2 :]
    print(f"前半均值 {stats(a)[1]:+.3f}R  后半均值 {stats(b)[1]:+.3f}R")
    pn, pm, pz, pse = stats(grp["placebo"])
    if pn >= 2:
        d = m - pm; dz = d / math.sqrt(se ** 2 + pse ** 2)
        print(f"安慰剂 n={pn} 均值 {pm:+.3f}R；窗口内−安慰剂 {d:+.3f}R z={dz:+.2f}")
    print("门槛 z 按判定当时账本的 k 取（单侧），由复盘时对照判定，本脚本不下结论。")

if __name__ == "__main__":
    main()
