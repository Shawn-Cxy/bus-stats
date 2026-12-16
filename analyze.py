# -*- coding: utf-8 -*-
"""梦想巴士 / 星穹航线 统计分析。

巴士: data/rounds/*.csv    -> site/data.json
星穹: data/xingqiong/*.csv -> site/xingqiong.json

统计口径两游戏一致（全部基于实际历史数据，不做预测）；
巴士高星站=海岛/天空/银河，星穹高星站=土星/天王星/海王星。
用法: python analyze.py [--game bus|xingqiong]（默认两个都算）
"""
import csv
import json
import math
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
SITE_DIR = os.path.join(ROOT, "site")
TZ = timezone(timedelta(hours=8))

GAME_CFG = {
    "bus": {
        "data_dir": os.path.join(ROOT, "data", "rounds"),
        "out": "data.json",
        "stations": ["小镇", "山丘", "湖泊", "草原", "沙漠", "森林",
                     "沙滩", "冰河", "雪山", "海岛", "天空", "银河"],
        "high": ["海岛", "天空", "银河"],
        "title": "梦想巴士",
    },
    "xingqiong": {
        "data_dir": os.path.join(ROOT, "data", "xingqiong"),
        "out": "xingqiong.json",
        "stations": ["水星", "金星", "火星", "木星", "土星",
                     "天王星", "海王星"],
        "high": ["土星", "天王星", "海王星"],
        "title": "星穹航线",
    },
}
# 运行时由 configure() 设置
DATA_DIR = GAME_CFG["bus"]["data_dir"]
STATIONS = GAME_CFG["bus"]["stations"]
HIGH = GAME_CFG["bus"]["high"]
HIGH_SET = set(HIGH)


def configure(game):
    global DATA_DIR, STATIONS, HIGH, HIGH_SET
    cfg = GAME_CFG[game]
    DATA_DIR = cfg["data_dir"]
    STATIONS = cfg["stations"]
    HIGH = cfg["high"]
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
    """长间隔后再现：前置间隔按互不重叠区间分组，统计再现落在
    1-10 / 11-20 轮内的比例。仅统计已有下一次出现的事件。"""
    out = {}
    # 全部按 10 轮分档（30-40、41-50…），上界随数据自动扩展；
    # 无样本的区间不生成行，未来出现对应间隔时自动增加。
    for name in HIGH:
        pos = idx.get(name, [])
        pairs = []  # (prev_gap, next_gap)
        for a, b, c in zip(pos, pos[1:], pos[2:]):
            pairs.append((b - a, c - b))
        n_all = len(pairs)
        baseline = (sum(1 for _, ng in pairs if ng <= 10) / n_all) if n_all else 0
        baseline2 = (sum(1 for _, ng in pairs if 10 < ng <= 20) / n_all) if n_all else 0
        max_gap = max((pg for pg, _ in pairs), default=0)
        bands = [(lo, lo + 10) for lo in range(30, max(max_gap, 29) + 1, 10)]
        rows = []
        findings = []
        for lo, hi in bands:
            sample = [ng for pg, ng in pairs if lo <= pg <= hi]
            n = len(sample)
            if n == 0:
                continue  # 未出现过的区间不显示，未来有数据自动增加
            hit = sum(1 for ng in sample if ng <= 10)
            hit2 = sum(1 for ng in sample if 10 < ng <= 20)
            label = f"{lo}-{hi}"
            row = {"band": label, "lo": lo, "hi": hi, "n": n,
                   "hit": hit, "rate": round(hit / n * 100, 1) if n else 0,
                   "hit2": hit2, "rate2": round(hit2 / n * 100, 1) if n else 0}
            rows.append(row)
            if n >= 8 and baseline > 0 and hit / n >= 0.5 and hit / n >= 1.8 * baseline:
                findings.append({
                    "band": label, "n": n, "hit": hit,
                    "rate": row["rate"],
                    "baseline": round(baseline * 100, 1),
                })
        # 单区间样本不足时，从每个有样本的区间起点向后合并（补充视角，明确标注）
        merged = []
        for r in rows:
            lo = r["lo"]
            sample = [ng for pg, ng in pairs if pg >= lo]
            n = len(sample)
            if n < 8:
                continue
            hit = sum(1 for ng in sample if ng <= 10)
            if baseline > 0 and hit / n >= 0.5 and hit / n >= 1.8 * baseline:
                merged.append({
                    "band": f"{lo}+", "n": n, "hit": hit,
                    "rate": round(hit / n * 100, 1),
                    "baseline": round(baseline * 100, 1),
                })
        out[name] = {"rows": rows, "findings": findings, "merged": merged,
                     "baseline": round(baseline * 100, 1),
                     "baseline2": round(baseline2 * 100, 1),
                     "pairs": n_all, "max_gap": max_gap}
    return out


def _sum_band_stat(tuples, bands):
    """tuples: [(前置间隔之和, next_gap)]；按互不重叠区间统计 10 轮内再现。"""
    n_all = len(tuples)
    baseline = (sum(1 for _, ng in tuples if ng <= 10) / n_all) if n_all else 0
    baseline2 = (sum(1 for _, ng in tuples if 10 < ng <= 20) / n_all) if n_all else 0
    max_sum = max((s for s, _ in tuples), default=0)
    rows = []
    for lo, hi in bands:
        if lo > max_sum:
            continue
        sample = [ng for s, ng in tuples
                  if s >= lo and (hi is None or s <= hi)]
        n = len(sample)
        hit = sum(1 for ng in sample if ng <= 10)
        hit2 = sum(1 for ng in sample if 10 < ng <= 20)
        label = f"{lo}-{hi}" if hi is not None else f"{lo}+"
        rows.append({"band": label, "lo": lo, "hi": hi, "n": n, "hit": hit,
                     "rate": round(hit / n * 100, 1) if n else 0,
                     "hit2": hit2, "rate2": round(hit2 / n * 100, 1) if n else 0})
    return {"rows": rows, "baseline": round(baseline * 100, 1),
            "baseline2": round(baseline2 * 100, 1), "events": n_all}


def stat3b(rounds, idx):
    """连续两次间隔求和后再现：某次出现之前的两次间隔之和落在
    互不重叠区间时，统计其下一次出现落在 1-10 轮内的次数与比例。
    仅统计已有下一次出现的事件。"""
    bands = [(60, 99), (100, 149), (150, 199), (200, 249), (250, 299),
             (300, 399), (400, 499), (500, None)]
    out = {}
    for name in HIGH:
        pos = idx.get(name, [])
        tuples = [((b - a) + (c - b), d - c)
                  for a, b, c, d in zip(pos, pos[1:], pos[2:], pos[3:])]
        out[name] = _sum_band_stat(tuples, bands)
    return out


def stat3c(rounds, idx):
    """连续三次间隔求和后再现：某次出现之前的三次间隔之和落在
    互不重叠区间时，统计其下一次出现落在 1-10 轮内的次数与比例。
    仅统计已有下一次出现的事件。"""
    bands = [(90, 149), (150, 199), (200, 249), (250, 299), (300, 399),
             (400, 499), (500, 599), (600, 699), (700, None)]
    out = {}
    for name in HIGH:
        pos = idx.get(name, [])
        tuples = [((b - a) + (c - b) + (d - c), e - d)
                  for a, b, c, d, e in
                  zip(pos, pos[1:], pos[2:], pos[3:], pos[4:])]
        out[name] = _sum_band_stat(tuples, bands)
    return out


def stat3d(rounds, idx):
    """某高星站已连续未出现（干旱）刚满 T 轮时，另外两个高星站
    在其后 1-5 / 6-10 轮内是否出现、出现的是谁。
    口径（达到即观察）：行 = 旱满 T 轮那一刻（T=30,40,...），
    凡最终旱长 >= T 的干旱段都计入该行；同一段长旱会出现在它经历的
    每一行（行间样本有嵌套，非互斥分档），但各行观察时点不同，
    1-5 与 6-10 两个窗口互不重合。窗口未走完的事件不计入对应窗口。
    历史事实统计，不是预测。"""
    total = len(rounds)
    out = {}
    for name in HIGH:
        others = [n for n in HIGH if n != name]
        pos = idx.get(name, [])
        # 事件: (上次出现位置p, 最终连续未出现轮数d)；末次出现后的干旱未结束不计
        events = [(pos[k], pos[k + 1] - pos[k] - 1)
                  for k in range(len(pos) - 1)]
        max_d = max((d for _, d in events), default=0)
        rows = []
        for lo in range(30, max(max_d, 29) + 1, 10):
            evs = [p for p, d in events if d >= lo]
            if not evs:
                continue  # 无样本的档不显示，未来有数据自动增加
            # 观察时点 i = p + lo：旱刚满 lo 轮那一刻（d>=lo 保证该轮非本站）
            n1 = sum(1 for p in evs if p + lo + 5 < total)
            n2 = sum(1 for p in evs if p + lo + 10 < total)
            row = {"band": f"旱满{lo}轮时", "lo": lo, "hi": lo + 10,
                   "n": len(evs), "n1": n1, "n2": n2}
            for j, on in enumerate(others):
                op = set(idx.get(on, []))
                h1 = h2 = 0
                for p in evs:
                    i = p + lo
                    if i + 5 < total and any(t in op for t in range(i + 1, i + 6)):
                        h1 += 1
                    if i + 10 < total and any(t in op for t in range(i + 6, i + 11)):
                        h2 += 1
                row[f"w1_{j}"] = h1
                row[f"r1_{j}"] = round(h1 / n1 * 100, 1) if n1 else 0
                row[f"w2_{j}"] = h2
                row[f"r2_{j}"] = round(h2 / n2 * 100, 1) if n2 else 0
            rows.append(row)
        # 基线：任意时刻起 1-5 / 6-10 轮内出现另两站的概率（每10轮取样）
        base = []
        starts = list(range(0, max(total - 10, 0), 10))
        nb = len(starts)
        for on in others:
            op = set(idx.get(on, []))
            b1 = sum(1 for i in starts if any(t in op for t in range(i + 1, i + 6)))
            b2 = sum(1 for i in starts if any(t in op for t in range(i + 6, i + 11)))
            base.append({"name": on,
                         "b1": round(b1 / nb * 100, 1) if nb else 0,
                         "b2": round(b2 / nb * 100, 1) if nb else 0})
        out[name] = {"others": others, "rows": rows, "base": base,
                     "events": len(events)}
    return out


def stat7(rounds, idx):
    """爆发前序特征：某高星站 20 轮内出现 >=3 次的"爆发段"，
    其前序（前置间隔 / 段首前10轮高星密度 / 前10轮最常见普通站）
    与该站全体出现的对照。窗口重叠的爆发合并为一段。
    历史事实统计，不是预测。"""
    highset = set()
    for h in HIGH:
        highset.update(idx.get(h, []))
    out = {}
    for name in HIGH:
        pos = idx.get(name, [])
        k = len(pos)
        # 全体出现的对照
        all_gaps = [b - a for a, b in zip(pos, pos[1:])]
        all_mean = round(sum(all_gaps) / len(all_gaps), 1) if all_gaps else 0
        all_p60 = round(sum(1 for g in all_gaps if g >= 60) / len(all_gaps) * 100, 1) if all_gaps else 0
        all_p100 = round(sum(1 for g in all_gaps if g >= 100) / len(all_gaps) * 100, 1) if all_gaps else 0
        pure_all = sum(1 for p in pos
                       if not any(x in highset for x in range(max(p - 10, 0), p)))
        # 爆发段：pos[i+2]-pos[i] <= 19（20轮内>=3次），重叠合并
        hits = [i for i in range(k - 2) if pos[i + 2] - pos[i] <= 19]
        eps = []
        for i in hits:
            if eps and i <= eps[-1][1]:
                eps[-1] = (eps[-1][0], max(eps[-1][1], i + 2))
            else:
                eps.append((i, i + 2))
        pres = [pos[a] - pos[a - 1] for a, b in eps if a > 0]
        pre_mean = round(sum(pres) / len(pres), 1) if pres else 0
        pre_p60 = round(sum(1 for g in pres if g >= 60) / len(pres) * 100, 1) if pres else 0
        pre_p100 = round(sum(1 for g in pres if g >= 100) / len(pres) * 100, 1) if pres else 0
        pure_ep = sum(1 for a, b in eps
                      if not any(x in highset for x in range(max(pos[a] - 10, 0), pos[a])))

        # 前10轮最常见普通站：爆发段首 vs 全体出现
        def top_normals(positions):
            cnt = Counter()
            for p in positions:
                for x in range(max(p - 10, 0), p):
                    nm = rounds[x]["name"]
                    if nm not in HIGH_SET:
                        cnt[nm] += 1
            return [{"name": nm, "count": c}
                    for nm, c in cnt.most_common(3)]

        ep_top = top_normals([pos[a] for a, b in eps])
        all_top = top_normals(pos)
        # 明细（最近12段，倒序）
        detail = []
        for a, b in reversed(eps[-12:]):
            detail.append({
                "time": rounds[pos[a]]["time"][5:16],
                "pre": pos[a] - pos[a - 1] if a > 0 else None,
                "count": b - a + 1,
                "span": pos[b] - pos[a] + 1,
                "inner": [pos[j + 1] - pos[j] for j in range(a, b)],
                "post": pos[b + 1] - pos[b] if b + 1 < k else None,
            })
        out[name] = {
            "episodes": len(eps), "total": k,
            "all_mean": all_mean, "all_p60": all_p60, "all_p100": all_p100,
            "all_pure": round(pure_all / k * 100, 1) if k else 0,
            "pre_mean": pre_mean, "pre_p60": pre_p60, "pre_p100": pre_p100,
            "pre_n": len(pres),
            "ep_pure": round(pure_ep / len(eps) * 100, 1) if eps else 0,
            "ep_top": ep_top, "all_top": all_top, "detail": detail,
        }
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
    lifts.sort(key=lambda x: -x['lift'])
    common = [x for x in lifts if x['lift'] >= 1.3 and x['count'] >= 10]
    avg_star = round(star_sum / win_total, 2) if win_total else 0
    overall_avg_star = round(
        sum(r['star'] for r in rounds) / total, 2) if total else 0

    # —— 固定搭配挖掘：高星站出现前 2~4 轮的连续序列 ——
    # 全量扫描每个长度的序列，统计序列出现后下一轮是高星站的次数与概率，
    # 与该高星站的基础出现率对比找显著偏高的搭配。
    seq_stats = {}   # (L, seq_tuple) -> [total, Counter(high)]
    for L in (2, 3, 4):
        for i in range(L, total):
            seq = tuple(r['name'] for r in rounds[i - L:i])
            nxt = rounds[i]['name']
            entry = seq_stats.setdefault((L, seq), [0, Counter()])
            entry[0] += 1
            if nxt in HIGH_SET:
                entry[1][nxt] += 1
    base_rate = {n: baseline_cnt.get(n, 0) / total if total else 0
                 for n in HIGH}
    patterns = []
    for (L, seq), (occ, hits) in seq_stats.items():
        for name, hit in hits.items():
            p = base_rate[name]
            if p <= 0 or occ < 12 or hit < 4:
                continue
            rate = hit / occ
            # 显著性：观察次数须超出二项分布均值 + 3 个标准差
            mean = occ * p
            std = math.sqrt(occ * p * (1 - p))
            if rate >= 2.5 * p and hit >= mean + 3 * std:
                patterns.append({
                    'seq': list(seq), 'len': L, 'target': name,
                    'occ': occ, 'hit': hit,
                    'rate': round(rate * 100, 1),
                    'base': round(p * 100, 2),
                    'lift': round(rate / p, 1),
                })
    # 去冗余：若短序列已显著，其扩展长序列不再重复列出
    patterns.sort(key=lambda x: (-x['lift'], -x['hit']))
    kept = []
    for pt in patterns:
        redundant = False
        for k in kept:
            if (k['target'] == pt['target'] and k['len'] < pt['len']
                    and pt['seq'][-k['len']:] == k['seq']):
                redundant = True
                break
        if not redundant:
            kept.append(pt)
    kept = kept[:12]

    # 文字结论
    texts = []
    texts.append(f"在全部{total}轮中扫描了高星站出现前2~4轮的连续站点搭配，"
                 f"寻找出现该搭配后下一轮大概率是高星站的固定组合"
                 f"（判定标准：搭配出现≥12次、命中≥4次、概率达该站平时2.5倍以上，"
                 f"且超出随机波动3个标准差）。")
    if kept:
        for pt in kept:
            seq_txt = '-'.join(pt['seq'])
            texts.append(f"发现搭配：{seq_txt} → {pt['target']}。"
                         f"该搭配出现{pt['occ']}次，其中{pt['hit']}次下一轮就是"
                         f"{pt['target']}（{pt['rate']}%，平时仅{pt['base']}%，"
                         f"约{pt['lift']}倍）。")
        texts.append("注意：以上是历史统计中的显著搭配，样本仍有限，"
                     "不构成对下一轮的预测保证。")
    else:
        texts.append(f"未发现显著固定搭配：所有2~4轮序列之后出现{'/'.join(HIGH)}的概率，"
                     "均未显著超出各自平时的出现率。当前数据不支持"
                     "某组站点顺序预示高星站的规律。")
    if avg_star and overall_avg_star and abs(avg_star - overall_avg_star) / overall_avg_star >= 0.1:
        texts.append(f"补充（前置10轮全普通站的{len(windows)}个窗口）：窗口内平均星级"
                     f"{avg_star}，低于全量平均{overall_avg_star}，"
                     "高星站到来前往往先经历一段低星站密集期。")
    texts.append("前置窗口明细仅在本地保留7天用于按周复核，网页不展示原始记录。")
    conclusions = {
        'total_windows': len(windows),
        'avg_star': avg_star,
        'overall_avg_star': overall_avg_star,
        'patterns': kept,
        'common': common,
        'weeks': [{'week': k, 'count': v} for k, v in sorted(week_cnt.items())],
        'texts': texts,
    }
    # 明细仅写本地文件（7天滚动，随每次运行重建），不进网页数据
    os.makedirs(os.path.join(ROOT, "data"), exist_ok=True)
    suffix = "xingqiong" if DATA_DIR.endswith("xingqiong") else "bus"
    detail_path = os.path.join(ROOT, "data", f"stat4_recent_{suffix}.json")
    with open(detail_path, "w", encoding="utf-8") as f:
        json.dump({"keep_days": 7, "records": recent_records}, f,
                  ensure_ascii=False)
    return {"conclusions": conclusions, "keep_days": 7}


def stat5(rounds, idx):
    """短间隔（≤20轮）再现前置分析：与长间隔(>20轮)再现的前置窗口对比找共通点。

    对海岛/天空/银河每次“距上次出现≤20轮”的再现，取其前10轮窗口，
    统计普通站构成、平均星级、连站(与前一轮相同)次数，与长间隔再现
    的前置窗口对比；同时检查三站短间隔再现是否彼此聚集。
    """
    total = len(rounds)
    baseline_cnt = Counter(r["name"] for r in rounds)

    def profile(window):
        cnt = Counter(w["name"] for w in window)
        star = sum(w["star"] for w in window) / len(window) if window else 0
        return cnt, star

    short_cnt, long_cnt = Counter(), Counter()
    short_star, long_star = [], []
    short_rep, long_rep = [], []
    short_n = long_n = 0
    per_station = {}
    for name in HIGH:
        pos = idx.get(name, [])
        s_cnt = Counter()
        s_n = 0
        s_star = []
        for a, b in zip(pos, pos[1:]):
            gap = b - a
            if b < 10:
                continue
            window = rounds[b - 10:b]
            cnt, star = profile(window)
            rep = sum(1 for x, y in zip(window, window[1:])
                      if x["name"] == y["name"])
            if gap <= 20:
                short_cnt.update(cnt)
                short_star.append(star)
                short_rep.append(rep)
                short_n += 1
                s_cnt.update(cnt)
                s_n += 1
                s_star.append(star)
            else:
                long_cnt.update(cnt)
                long_star.append(star)
                long_rep.append(rep)
                long_n += 1
        per_station[name] = {"short_n": s_n, "cnt": s_cnt,
                             "star": round(sum(s_star) / len(s_star), 2)
                             if s_star else 0}

    def lifts_of(cnt):
        tot = sum(cnt.values())
        out = []
        for st in STATIONS:
            if st in HIGH_SET:
                continue
            share = cnt.get(st, 0) / tot if tot else 0
            base = baseline_cnt.get(st, 0) / total if total else 0
            if base > 0:
                out.append({"station": st, "count": cnt.get(st, 0),
                            "lift": round(share / base, 2)})
        out.sort(key=lambda x: -x["lift"])
        return out

    s_lifts = lifts_of(short_cnt)
    l_lifts = lifts_of(long_cnt)
    l_map = {x["station"]: x["lift"] for x in l_lifts}
    # 短间隔特有偏多站：短窗倍数≥1.3 且明显高于长窗倍数
    distinctive = [x for x in s_lifts
                   if x["lift"] >= 1.3 and x["count"] >= 20
                   and x["lift"] >= l_map.get(x["station"], 0) + 0.15]
    # 三站共通：在各自短窗中都偏多(≥1.15)的站
    shared = []
    for st in STATIONS:
        if st in HIGH_SET:
            continue
        base = baseline_cnt.get(st, 0) / total if total else 0
        if base <= 0:
            continue
        ok = True
        ratios = []
        for name in HIGH:
            ps = per_station[name]
            tot = sum(ps["cnt"].values())
            share = ps["cnt"].get(st, 0) / tot if tot else 0
            r = share / base
            ratios.append(round(r, 2))
            if r < 1.15 or ps["cnt"].get(st, 0) < 8:
                ok = False
        if ok:
            shared.append({"station": st, "ratios": ratios})

    s_star_avg = round(sum(short_star) / len(short_star), 2) if short_star else 0
    l_star_avg = round(sum(long_star) / len(long_star), 2) if long_star else 0
    s_rep_avg = round(sum(short_rep) / len(short_rep), 2) if short_rep else 0
    l_rep_avg = round(sum(long_rep) / len(long_rep), 2) if long_rep else 0

    # 高星站彼此聚集：短间隔再现前10轮内出现其他高星站的比例
    cluster = {}
    for name in HIGH:
        pos = idx.get(name, [])
        n = hit = 0
        for a, b in zip(pos, pos[1:]):
            if b - a > 20 or b < 10:
                continue
            n += 1
            if any(w["name"] in HIGH_SET and w["name"] != name
                   for w in rounds[b - 10:b]):
                hit += 1
        cluster[name] = {"n": n, "hit": hit,
                         "rate": round(hit / n * 100, 1) if n else 0}

    texts = []
    if short_n < 10:
        texts.append("短间隔（≤20轮）再现样本不足，暂无法分析。")
    else:
        texts.append(f"共分析{short_n}次短间隔（≤20轮）再现，"
                     f"与{long_n}次长间隔（>20轮）再现的前置10轮对比：")
        if distinctive:
            parts = [f"{x['station']}（短窗占比为平时{x['lift']}倍，"
                     f"长窗仅{l_map.get(x['station'], 0)}倍）" for x in distinctive]
            texts.append("短间隔再现的前置窗口中偏多的站：" + "；".join(parts) + "。")
        else:
            texts.append("短间隔再现的前置窗口中，没有哪个普通站显著偏多"
                         "（各站占比均不足平时1.3倍，或与长间隔窗口无差异），"
                         "即短间隔再现与普通站的构成无明显关联。")
        if shared:
            parts = [f"{x['station']}（海岛/天空/银河短窗分别为平时的"
                     f"{x['ratios'][0]}/{x['ratios'][1]}/{x['ratios'][2]}倍）"
                     for x in shared]
            texts.append("三站共通点：" + "；".join(parts)
                         + "，即三个高星站短间隔再现前都倾向出现这些站。")
        else:
            texts.append("三站共通点：未发现在三个高星站的短间隔前置窗口中"
                         "都一致偏多的普通站，三站的短间隔再现各有随机性。")
        if s_star_avg and l_star_avg:
            if abs(s_star_avg - l_star_avg) / l_star_avg >= 0.08:
                trend = "更低" if s_star_avg < l_star_avg else "更高"
                texts.append(f"短间隔再现前10轮平均星级{s_star_avg}，"
                             f"比长间隔再现前{l_star_avg}{trend}，"
                             "提示短间隔再现前的站点星级结构有差异。")
            else:
                texts.append(f"短间隔与长间隔再现前的平均星级接近"
                             f"（{s_star_avg} 对 {l_star_avg}），星级无区分度。")
        if abs(s_rep_avg - l_rep_avg) >= 0.3:
            trend = "更多" if s_rep_avg > l_rep_avg else "更少"
            texts.append(f"短间隔再现前10轮中“连续两轮同站”平均{s_rep_avg}次，"
                         f"比长间隔再现前（{l_rep_avg}次）{trend}。")
        # 随机对照：任意10轮窗口内出现“其他高星站”的概率
        p_other = {name: sum(baseline_cnt.get(o, 0) for o in HIGH
                             if o != name) / total if total else 0
                   for name in HIGH}
        cl_parts = []
        clustered = 0
        for name in HIGH:
            exp_rate = (1 - (1 - p_other[name]) ** 10) * 100
            obs = cluster[name]["rate"]
            cl_parts.append(f"{name}{obs}%（随机约{round(exp_rate, 1)}%）")
            if cluster[name]["n"] >= 10 and obs >= 1.3 * exp_rate:
                clustered += 1
        verdict = ("明显高于随机水平，高星站确实倾向成簇出现——一个高星站出现后，"
                   "短期内其他高星站也更容易出现。" if clustered >= 2
                   else "与随机水平接近，未见明显成簇现象。")
        texts.append("高星站聚集现象：短间隔再现前10轮内出现其他高星站的比例为 "
                     + "、".join(cl_parts) + "，" + verdict)
    return {"texts": texts, "short_n": short_n, "long_n": long_n,
            "cluster": cluster}


def _binom_sf(k, n, p):
    """P(X >= k), X~Binomial(n,p)。n 较小(≤几十)时直接精确求和。"""
    if k <= 0:
        return 1.0
    if p <= 0:
        return 0.0
    if p >= 1:
        return 1.0 if k <= n else 0.0
    total = 0.0
    log_p, log_q = math.log(p), math.log(1 - p)
    for i in range(k, n + 1):
        log_c = (math.lgamma(n + 1) - math.lgamma(i + 1)
                 - math.lgamma(n - i + 1))
        total += math.exp(log_c + i * log_p + (n - i) * log_q)
    return min(1.0, total)


def stat6(rounds):
    """每天固定时刻分析：按分钟(0-1439)与小时聚合，找高星站显著偏多的时刻。

    每轮 session_id 即北京时间的 YYYYMMDDHHMM。对每个高星站统计其
    出现在各分钟/各小时的次数，用精确二项检验+多重比较校正判定显著。
    同时给出小时分布表供网页展示。
    """
    total = len(rounds)
    cnt_min = {n: Counter() for n in HIGH}
    cnt_hour = {n: Counter() for n in HIGH}
    minute_total = Counter()
    hour_total = Counter()
    wd_total = Counter()          # 星期几(0=周一)的总轮数
    cnt_wd = {n: Counter() for n in HIGH}
    wd_hour_total = Counter()     # (星期几,小时) 总轮数
    cnt_wd_hour = {n: Counter() for n in HIGH}
    days_seen = set()
    for r in rounds:
        sid = r["sid"]
        hh, mm = int(sid[8:10]), int(sid[10:12])
        minute = hh * 60 + mm
        minute_total[minute] += 1
        hour_total[hh] += 1
        days_seen.add(r["date"])
        try:
            wd = datetime.strptime(sid[:8], "%Y%m%d").weekday()
        except ValueError:
            wd = -1
        if wd >= 0:
            wd_total[wd] += 1
            wd_hour_total[(wd, hh)] += 1
        if r["name"] in HIGH_SET:
            cnt_min[r["name"]][minute] += 1
            cnt_hour[r["name"]][hh] += 1
            if wd >= 0:
                cnt_wd[r["name"]][wd] += 1
                cnt_wd_hour[r["name"]][(wd, hh)] += 1
    n_days = len(days_seen)
    WD_NAMES = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

    hour_rows = []
    for hh in range(24):
        row = {"hour": f"{hh:02d}:00-{hh:02d}:59",
               "rounds": hour_total.get(hh, 0)}
        for n in HIGH:
            row[n] = cnt_hour[n].get(hh, 0)
        hour_rows.append(row)

    findings = []
    near = []   # 未通过校正的候选（z值排序，仅供观察）

    def add_finding(scope, label, n, obs_n, hit, p, pval, min_mult):
        rate = hit / obs_n
        if rate >= min_mult * p and pval < 0.05 / 4320:
            findings.append({
                "scope": scope, "time": label, "station": n,
                "n": obs_n, "hit": hit,
                "rate": round(rate * 100, 1),
                "base": round(p * 100, 2),
                "lift": round(rate / p, 1),
            })

    for n in HIGH:
        base = sum(cnt_hour[n].values()) / total if total else 0
        if base <= 0:
            continue
        # —— 分钟级：该分钟每天一轮，样本=覆盖天数 ——
        # 共检验约 1440分钟×3站=4320 次比较，精确二项尾概率 +
        # Bonferroni 校正（p值须 < 0.05/4320）。
        for minute, hit in cnt_min[n].items():
            obs_n = minute_total.get(minute, 0)
            if obs_n < 15 or hit < 4:
                continue
            pval = _binom_sf(hit, obs_n, base)
            hh, mm = divmod(minute, 60)
            add_finding("minute", f"{hh:02d}:{mm:02d}", n,
                        obs_n, hit, base, pval, 2.5)
            mean = obs_n * base
            std = math.sqrt(obs_n * base * (1 - base))
            z = (hit - mean) / std if std > 0 else 0
            if hit >= 3:
                near.append((z, f"{hh:02d}:{mm:02d} {n} {hit}/{obs_n}天"))
        # —— 10分钟窗口级：以每个分钟为起点的10分钟段 ——
        # 样本≈10×天数，检验力更高；相邻窗口重叠，候选按簇去重。
        win_hits = []
        for start in range(1440):
            obs_n = hit = 0
            for off in range(10):
                m = (start + off) % 1440
                obs_n += minute_total.get(m, 0)
                hit += cnt_min[n].get(m, 0)
            if obs_n < 100 or hit < 8:
                continue
            rate = hit / obs_n
            if rate < 2.0 * base:
                continue
            pval = _binom_sf(hit, obs_n, base)
            h1, m1 = divmod(start, 60)
            h2, m2 = divmod((start + 9) % 1440, 60)
            label = f"{h1:02d}:{m1:02d}-{h2:02d}:{m2:02d}"
            win_hits.append((pval, start, label, obs_n, hit))
        win_hits.sort()
        used = []
        for pval, start, label, obs_n, hit in win_hits:
            # 与已选窗口起点相距<10分钟视为同一簇，跳过
            if any(min(abs(start - u), 1440 - abs(start - u)) < 10
                   for u in used):
                continue
            if pval < 0.05 / 4320:
                add_finding("win10", label, n, obs_n, hit, base, pval, 2.0)
                used.append(start)
            elif len(used) < 3:
                rate = hit / obs_n
                near.append((math.log(1 / max(pval, 1e-300)),
                             f"{label} {n} {hit}/{obs_n}轮"
                             f"（{round(rate*100,1)}%，平时{round(base*100,2)}%）"))
                used.append(start)
        # —— 小时级 ——
        for hh, hit in cnt_hour[n].items():
            obs_n = hour_total.get(hh, 0)
            if obs_n < 300 or hit < 10:
                continue
            rate = hit / obs_n
            pval = _binom_sf(hit, obs_n, base)
            add_finding("hour", f"{hh:02d}:00-{hh:02d}:59", n,
                        obs_n, hit, base, pval, 1.8)
        # —— 星期几级（整天） ——
        for wd, hit in cnt_wd[n].items():
            obs_n = wd_total.get(wd, 0)
            if obs_n < 2000 or hit < 10:
                continue
            pval = _binom_sf(hit, obs_n, base)
            add_finding("weekday", WD_NAMES[wd], n,
                        obs_n, hit, base, pval, 1.5)
        # —— 星期几×小时段 ——
        # 168个时段×3站=504次比较，同样用 0.05/4320 保守阈值
        for (wd, hh), hit in cnt_wd_hour[n].items():
            obs_n = wd_hour_total.get((wd, hh), 0)
            if obs_n < 120 or hit < 6:
                continue
            rate = hit / obs_n
            if rate < 2.0 * base:
                continue
            pval = _binom_sf(hit, obs_n, base)
            label = f"{WD_NAMES[wd]} {hh:02d}:00-{hh:02d}:59"
            add_finding("wd_hour", label, n, obs_n, hit, base, pval, 2.0)
            if pval >= 0.05 / 4320 and hit >= 6:
                near.append((math.log(1 / max(pval, 1e-300)),
                             f"{label} {n} {hit}/{obs_n}轮"
                             f"（{round(rate*100,1)}%，平时{round(base*100,2)}%）"))
    findings.sort(key=lambda x: -x["lift"])
    # 候选去重排序
    near.sort(reverse=True)
    seen_labels = set()
    near_top = []
    for z, label in near:
        if label not in seen_labels:
            seen_labels.add(label)
            near_top.append(label)
        if len(near_top) >= 5:
            break

    # 星期分布表
    wd_rows = []
    for wd in range(7):
        row = {"weekday": WD_NAMES[wd], "rounds": wd_total.get(wd, 0)}
        for n in HIGH:
            row[n] = cnt_wd[n].get(wd, 0)
        wd_rows.append(row)

    texts = []
    texts.append(f"把每天1440轮按北京时间对齐，从五个维度检验{'/'.join(HIGH)}"
                 f"是否在固定时间偏多：精确分钟、以该时刻为起点的10分钟窗口、"
                 f"小时段、星期几（整天）、星期几×小时段。"
                 f"共{total}轮（覆盖{n_days}天），全部用精确二项检验+多重比较校正"
                 f"排除偶然。")
    if findings:
        for f in findings[:12]:
            unit = {"minute": "每天该分钟", "win10": "每天该10分钟段",
                    "hour": "该小时段", "weekday": "该星期几全天",
                    "wd_hour": "每周该时段"}[f["scope"]]
            texts.append(f"发现：{f['time']}（{unit}）{f['station']}出现"
                         f"{f['hit']}/{f['n']}次（{f['rate']}%，"
                         f"平时{f['base']}%，约{f['lift']}倍）。")
        texts.append("注意：样本仍有限，结论会随数据积累每天自动复核。")
    else:
        texts.append("五个维度均未发现通过显著性检验的固定时间：三个高星站在"
                     "精确分钟、10分钟窗口、小时段、星期几、星期几×小时段上"
                     "的出现频率都与随机均匀水平一致。当前数据不支持"
                     "“固定时间（含结合星期几）更容易出高星站”的规律。")
        if near_top:
            texts.append("最接近的候选（未达显著标准，仅供观察，可能是巧合）："
                         + "；".join(near_top)
                         + "。由于同时检验了数千个时间组合，必须用严格门槛"
                         "排除偶然，这些候选暂不能当作规律；若后续数据持续"
                         "支持，会自动升级为正式发现。")
    texts.append("星期分布与小时分布见下表，可直观核对是否均匀。")
    return {"texts": texts, "findings": findings,
            "hour_rows": hour_rows, "weekday_rows": wd_rows,
            "days": n_days}


def daily_high(rounds):
    """每天海岛/天空/银河出现次数，按 ISO 周分组供柱状图筛选。"""
    per_date = defaultdict(Counter)
    for r in rounds:
        if r["name"] in HIGH_SET:
            per_date[r["date"]][r["name"]] += 1
    weeks = defaultdict(list)
    for date in sorted(per_date):
        try:
            iso = datetime.strptime(date, "%Y-%m-%d").isocalendar()
            wk = f"{iso[0]}-W{iso[1]:02d}"
        except ValueError:
            continue
        weeks[wk].append({
            "date": date,
            **{n: per_date[date].get(n, 0) for n in HIGH},
        })
    # 补上没有高星站记录但有数据的日期（理论上极少）
    all_dates = sorted({r["date"] for r in rounds})
    covered = {d["date"] for days in weeks.values() for d in days}
    for date in all_dates:
        if date in covered:
            continue
        try:
            iso = datetime.strptime(date, "%Y-%m-%d").isocalendar()
            wk = f"{iso[0]}-W{iso[1]:02d}"
        except ValueError:
            continue
        weeks[wk].append({"date": date, **{n: 0 for n in HIGH}})
    out = []
    for wk in sorted(weeks):
        days = sorted(weeks[wk], key=lambda x: x["date"])
        out.append({"week": wk, "days": days})
    return out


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


def analyze_game(game):
    configure(game)
    cfg = GAME_CFG[game]
    rounds = load_rounds()
    if not rounds:
        print(f"[{game}] 没有数据，跳过（请先运行 collector.py）")
        return False
    idx = occurrence_indexes(rounds)
    payload = {
        "game": game,
        "title": cfg["title"],
        "generated_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "latest_round": rounds[-1]["time"],
        "range": {"from": rounds[0]["time"], "to": rounds[-1]["time"]},
        "stations": STATIONS, "high": HIGH,
        "completeness": completeness(rounds),
        "stat1": stat1(rounds, idx),
        "daily_high": daily_high(rounds),
        "stat2": stat2(rounds, idx),
        "stat3": stat3(rounds, idx),
        "stat3b": stat3b(rounds, idx),
        "stat3c": stat3c(rounds, idx),
        "stat3d": stat3d(rounds, idx),
        "stat7": stat7(rounds, idx),
        "stat4": stat4(rounds, idx),
        "stat6": stat6(rounds),
    }
    os.makedirs(SITE_DIR, exist_ok=True)
    path = os.path.join(SITE_DIR, cfg["out"])
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    print(f"[{game}] 分析完成: {len(rounds)} 轮 -> {path} "
          f"({os.path.getsize(path)/1024:.0f} KB)")
    return True


if __name__ == "__main__":
    only = None
    if "--game" in sys.argv:
        only = sys.argv[sys.argv.index("--game") + 1]
    games = [only] if only else list(GAME_CFG)
    ok = False
    for g in games:
        if analyze_game(g):
            ok = True
    if not ok:
        raise SystemExit("没有数据，请先运行 collector.py")
