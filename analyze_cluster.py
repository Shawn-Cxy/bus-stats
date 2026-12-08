# -*- coding: utf-8 -*-
"""临时分析：高星站长间隔（低概率期）之后是否集中出现。
条件：某次出现之前的间隔 >= T 轮（可选连续 k 次长间隔）。
观察：该次出现后 W 轮内的再次出现次数，与无条件基线对比。
只统计完整观察窗（事件后剩余轮数 >= W），避免截尾偏差。
"""
import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
import analyze

analyze.configure("bus")
rounds = analyze.load_rounds()
idx = analyze.occurrence_indexes(rounds)
N = len(rounds)
print(f"总轮数 {N}，范围 {rounds[0]['time']} ~ {rounds[-1]['time']}")

WS = [10, 20, 30, 50, 100]
TS = [30, 50, 80, 100, 150, 200, 250, 300]


def binom_ge(k, n, p):
    """P(X>=k), X~Bin(n,p) 近似（把 W 轮看作独立伯努利，仅作显著性参考）"""
    if n <= 0:
        return 1.0
    from math import comb
    s = 0.0
    for i in range(0, min(k, n)):
        s += comb(n, i) * p ** i * (1 - p) ** (n - i)
    return max(0.0, 1 - s)


for name in analyze.HIGH:
    pos = idx.get(name, [])
    p = len(pos) / N
    gaps = [(pos[i], pos[i] - pos[i - 1]) for i in range(1, len(pos))]
    print(f"\n===== {name}：出现 {len(pos)} 次，总体出现率 {p*100:.2f}% =====")

    # 无条件基线：任一次出现后 W 轮内再现次数（完整窗口）
    base = {}
    for W in WS:
        cnts = []
        for j, b in enumerate(pos):
            if b + W > N - 1:
                continue
            c = 0
            for cpos in pos[j + 1:]:
                if cpos - b <= W:
                    c += 1
                else:
                    break
            cnts.append(c)
        n = len(cnts)
        base[W] = {
            "n": n,
            "mean": sum(cnts) / n,
            "ge1": sum(1 for c in cnts if c >= 1) / n,
            "ge2": sum(1 for c in cnts if c >= 2) / n,
            "ge3": sum(1 for c in cnts if c >= 3) / n,
        }
    print("基线(任一次出现后W轮内): " + " | ".join(
        f"W={W}: 均值{base[W]['mean']:.2f} ≥1:{base[W]['ge1']*100:.1f}% "
        f"≥2:{base[W]['ge2']*100:.1f}% ≥3:{base[W]['ge3']*100:.1f}%"
        for W in WS))

    for k in (1, 2):
        for T in TS:
            events = []  # (b_index_in_pos, b_pos)
            for j in range(k, len(pos)):
                b = pos[j]
                prev_gaps = [pos[i] - pos[i - 1] for i in range(j - k + 1, j + 1)]
                if all(g >= T for g in prev_gaps):
                    events.append((j, b))
            if not events:
                continue
            line = []
            for W in WS:
                cnts = []
                for j, b in events:
                    if b + W > N - 1:
                        continue
                    c = 0
                    for cpos in pos[j + 1:]:
                        if cpos - b <= W:
                            c += 1
                        else:
                            break
                    cnts.append(c)
                n = len(cnts)
                if n < 5:
                    line.append(f"W={W}: n={n}(样本不足)")
                    continue
                mean = sum(cnts) / n
                ge1 = sum(1 for c in cnts if c >= 1) / n
                ge2 = sum(1 for c in cnts if c >= 2) / n
                ge3 = sum(1 for c in cnts if c >= 3) / n
                # 显著性：≥2 的比例 vs 二项近似（W轮独立、率p）
                p2 = binom_ge(2, W, p)
                pv = binom_ge(round(ge2 * n), n, p2) if p2 > 0 else 1.0
                flag = "*" if (pv < 0.01 and ge2 > base[W]["ge2"]) else ""
                line.append(
                    f"W={W}: n={n} 均值{mean:.2f}(基线{base[W]['mean']:.2f}) "
                    f"≥1:{ge1*100:.0f}% ≥2:{ge2*100:.0f}%(基线{base[W]['ge2']*100:.0f}%){flag} "
                    f"≥3:{ge3*100:.0f}%")
            kk = "连续2次长间隔" if k == 2 else "单次长间隔"
            print(f"[{kk} ≥{T}] " + " | ".join(line))
print("\n注：* 表示≥2次比例显著高于独立随机模型(p<0.01)，但事件间可能相关，仅供参考。")
