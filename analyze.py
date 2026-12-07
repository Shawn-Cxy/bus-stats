# -*- coding: utf-8 -*-
"""梦想巴士统计分析：读取 data/rounds/*.csv，生成 site/data.json。

四项统计（全部基于实际历史数据，不做预测）：
1. 各目的地到达间隔的平均/最少/最长轮数，支持按日期筛选；
2. 海岛/天空/银河的间隔按每10轮一档计数，找出显著高频档位；
3. 高星站长间隔后再次出现，10轮内再次出现的历史比例（按阈值分层）；
4. 高星站出现前10轮均为普通站时，记录该10站窗口，分析共同点；
   明细仅保留最近7天，更早只保留汇总结论。
"""
import csv
import json
import math
import os
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data", "rounds")
SITE_DIR = os.path.join(ROOT, "site")
TZ = timezone(timedelta(hours=8))

STATIONS = ["小镇", "山丘", "湖泊", "草原", "沙漠", "森林",
            "沙滩", "冰河", "雪山", "海岛", "天空", "银河"]
HIGH = ["海岛", "天空", "银河"]
HIGH_SET = set(HIGH)


def load_rounds():
    rounds = []
    if not os.path.isdir(DATA_DIR):
        return rounds
    for name in sorted(os.listdir(DATA_DIR)):
        if not (name.endswith(".csv") and len(name) == 14):
            continue
        with open(os.path.join(DATA_DIR, name), "r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                sid = row.get("session_id", "")
                if len(sid) == 12 and sid.isdigit():
                    rounds.append({
                        "sid": sid,
                        "name": row.get("station_name", ""),
                        "star": float(row.get("star") or 0),
                        "date": row.get("result_time", "")[:10],
                        "time": row.get("result_time", ""),
                    })
    rounds.sort(key=lambda r: r["sid"])
    # 去重（跨文件保险）
    dedup = {}
    for r in rounds:
        dedup[r["sid"]] = r
    return [dedup[k] for k in sorted(dedup)]


def occurrence_indexes(rounds):
    idx = defaultdict(list)
    for i, r in enumerate(rounds):
        idx[r["name"]].append(i)
    return idx


def stat1(rounds, idx):
    """间隔 = 两次到达的轮次序号差（连续到达记1）。归属到后一次到达的日期。"""
    per_date = defaultdict(lambda: defaultdict(list))
    overall = defaultdict(list)
    for name in STATIONS:
        pos = idx.get(name, [])
        for a, b in zip(pos, pos[1:]):
            gap = b - a
            per_date[rounds[b]["date"]][name].append(gap)
            overall[name].append(gap)

    def summarize(groups):
        out = {}
        for name in STATIONS:
            gaps = groups.get(name, [])
            if gaps:
                out[name] = {
                    "n": len(gaps),
                    "avg": round(sum(gaps) / len(gaps), 1),
                    "min": min(gaps),
                    "max": max(gaps),
                }
            else:
                out[name] = None
        return out

    result = {"全部": summarize(overall)}
    for date in sorted(per_date):
        result[date] = summarize(per_date[date])
    return result


def stat2(rounds, idx):
    """间隔按每10轮一档计数；与随机均匀模型的期望比较找高频档。"""
    total = len(rounds)
    out = {}
    for name in HIGH:
        pos = idx.get(name, [])
        gaps = [b - a for a, b in zip(pos, pos[1:])]
        if not gaps:
            out[name] = {"buckets": [], "hints": [], "n": 0}
            continue
        n = len(gaps)
        p = len(pos) / total if total else 0  # 每轮出现率
        buckets = Counter((g - 1) // 10 + 1 for g in gaps)
        max_b = max(buckets)
        rows = []
        hints = []
        for k in range(1, max_b + 1):
            obs = buckets.get(k, 0)
            # 几何分布期望: P(第k档) = (1-p)^(10(k-1)) * (1-(1-p)^10)
            exp = n * ((1 - p) ** (10 * (k - 1))) * (1 - (1 - p) ** 10) if 0 < p < 1 else 0
            rows.append({"bucket": k, "range": f"{(k-1)*10+1}-{k*10}",
                         "count": obs, "expected": round(exp, 1)})
            if obs >= 6 and exp >= 1 and obs >= 1.5 * exp:
                hints.append({
                    "range": f"{(k-1)*10+1}-{k*10}轮",
                    "count": obs, "expected": round(exp, 1),
                    "ratio": round(obs / exp, 2),
                })
        out[name] = {"buckets": rows, "hints": hints, "n": n,
                     "rate": round(p * 100, 2)}
    return out


def stat3(rounds, idx):
    """长间隔(>=T)后再现，10轮内再次出现的比例。仅统计已有下一次出现的事件。"""
    total = len(rounds)
    out = {}
    for name in HIGH:
        pos = idx.get(name, [])
        pairs = []  # (prev_gap, next_gap)
        for a, b, c in zip(pos, pos[1:], pos[2:]):
            pairs.append((b - a, c - b))
        baseline = (sum(1 for _, ng in pairs if ng <= 10) / len(pairs)) if pairs else 0
        max_gap = max((pg for pg, _ in pairs), default=0)
        thresholds = [t for t in (30, 50, 80, 100, 150, 200, 250, 300, 350, 400, 500)
                      if t <= max_gap]
        rows = []
        findings = []
        for t in thresholds:
            sample = [ng for pg, ng in pairs if pg >= t]
            n = len(sample)
            hit = sum(1 for ng in sample if ng <= 10)
            rate = hit / n if n else 0
            row = {"threshold": t, "n": n, "hit": hit,
                   "rate": round(rate * 100, 1)}
            rows.append(row)
            if n >= 8 and rate >= 0.5 and baseline > 0 and rate >= 1.8 * baseline:
                findings.append({
                    "threshold": t, "n": n, "hit": hit,
                    "rate": round(rate * 100, 1),
                    "baseline": round(baseline * 100, 1),
                })
        out[name] = {"rows": rows, "findings": findings,
                     "baseline": round(baseline * 100, 1),
                     "pairs": len(pairs), "max_gap": max_gap}
    return out


def stat4(rounds, idx):
    """高星站出现前10轮全是普通站 → 记录窗口。明细保留7天，结论用全量。"""
    now = datetime.now(TZ)
    cutoff = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    total = len(rounds)
    baseline_cnt = Counter(r["name"] for r in rounds)
    windows = []          # 全量（用于结论）
    recent_records = []   # 近7天明细
    for name in HIGH:
        for i in idx.get(name, []):
            if i < 10:
                continue
            window = rounds[i - 10:i]
            if any(w["name"] in HIGH_SET for w in window):
                continue
            windows.append({"target": name, "date": rounds[i]["date"],
                            "window": window})
            if rounds[i]["date"] >= cutoff:
                recent_records.append({
                    "time": rounds[i]["time"], "station": name,
                    "window": [w["name"] for w in window],
                })
    recent_records.sort(key=lambda r: r["time"], reverse=True)

    win_cnt = Counter()
    star_sum = 0.0
    week_cnt = Counter()
    for w in windows:
        for item in w["window"]:
            win_cnt[item["name"]] += 1
            star_sum += item["star"]
        try:
            d = datetime.strptime(w["date"], "%Y-%m-%d")
            iso = d.isocalendar()
            week_cnt[f"{iso[0]}-W{iso[1]:02d}"] += 1
        except ValueError:
            pass
    win_total = sum(win_cnt.values())
    lifts = []
    for name in STATIONS:
        if name in HIGH_SET:
            continue
        share = win_cnt.get(name, 0) / win_total if win_total else 0
        base = baseline_cnt.get(name, 0) / total if total else 0
        if base > 0:
            lifts.append({
                "station": name, "count": win_cnt.get(name, 0),
                "share": round(share * 100, 1),
                "base_share": round(base * 100, 1),
                "lift": round(share / base, 2),
            })
    lifts.sort(key=lambda x: -x["lift"])
    common = [x for x in lifts if x["lift"] >= 1.3 and x["count"] >= 10]
    conclusions = {
        "total_windows": len(windows),
        "avg_star": round(star_sum / win_total, 2) if win_total else 0,
        "overall_avg_star": round(
            sum(r["star"] for r in rounds) / total, 2) if total else 0,
        "lifts": lifts,
        "common": common,
        "weeks": [{"week": k, "count": v} for k, v in sorted(week_cnt.items())],
    }
    return {"conclusions": conclusions, "recent_records": recent_records,
            "keep_days": 7}


def completeness(rounds):
    per_date = Counter(r["date"] for r in rounds)
    days = [{"date": d, "count": c, "full": c >= 1440}
            for d, c in sorted(per_date.items())]
    # 缺口检测
    gaps = []
    for a, b in zip(rounds, rounds[1:]):
        try:
            t1 = datetime.strptime(a["sid"], "%Y%m%d%H%M")
            t2 = datetime.strptime(b["sid"], "%Y%m%d%H%M")
        except ValueError:
            continue
        miss = int((t2 - t1).total_seconds() // 60) - 1
        if miss > 0:
            gaps.append({"after": a["sid"], "missing": miss})
    return {"days": days, "total": len(rounds),
            "missing_gaps": gaps,
            "missing_total": sum(g["missing"] for g in gaps)}


def main():
    rounds = load_rounds()
    if not rounds:
        raise SystemExit("没有数据，请先运行 collector.py")
    idx = occurrence_indexes(rounds)
    payload = {
        "generated_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "latest_round": rounds[-1]["time"],
        "range": {"from": rounds[0]["time"], "to": rounds[-1]["time"]},
        "stations": STATIONS, "high": HIGH,
        "completeness": completeness(rounds),
        "stat1": stat1(rounds, idx),
        "stat2": stat2(rounds, idx),
        "stat3": stat3(rounds, idx),
        "stat4": stat4(rounds, idx),
    }
    os.makedirs(SITE_DIR, exist_ok=True)
    path = os.path.join(SITE_DIR, "data.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    print(f"分析完成: {len(rounds)} 轮 -> {path} "
          f"({os.path.getsize(path)/1024:.0f} KB)")


if __name__ == "__main__":
    main()
