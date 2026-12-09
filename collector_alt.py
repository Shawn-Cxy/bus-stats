# -*- coding: utf-8 -*-
"""星穹备用采集源：tool.100if.com/douyuStarRoute（第三方公益整理站）。

主源 zykck.top 仅保留最近500轮（约8.3小时）；备用站保留最近480分钟
（8小时）逐分钟结果。两源时间窗略有错位，本机+云端双通道接力采集时，
备用源可补回主源错过的少量轮次（如调度延迟造成的缺口）。

可靠性保障：每次运行先用重叠轮次校验编号映射（要求100%一致，
样本>=50），校验通过才允许补缺；只新增本地缺失的轮次，绝不覆盖
主源已有记录。补入记录 corrected=2 标记来源，星级/赔率字段留空。

用法: python collector_alt.py（由 run_update.py 与云端流水线自动调用）
"""
import json
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta

import collector as base

URL = "https://tool.100if.com/douyuStarRoute/api/v1/report/weekly"
TZ = base.TZ
GAME = "xingqiong"
DATA_DIR = base.GAMES[GAME]["dir"]
LOG_FILE = base.LOG_FILE
MIN_VERIFY = 50  # 映射校验最少重叠样本


def log(msg):
    base.log("[alt] " + msg)


def fetch_minutes():
    req = urllib.request.Request(URL, headers=base.UA)
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    data = payload.get("data") or []
    if not data:
        raise RuntimeError("备用源返回空 data")
    return data[0].get("report_minute") or []


def to_sessions(report_minute, now):
    """HH:MM（无日期）→ session_id。数据均为最近8小时，跨零点回退一天。"""
    out = {}
    for item in report_minute:
        for hm, code in item.items():
            try:
                h, m = map(int, hm.split(":"))
                t = now.replace(hour=h, minute=m, second=0, microsecond=0)
                if t > now:
                    t -= timedelta(days=1)
                out[t.strftime("%Y%m%d%H%M")] = int(code)
            except (ValueError, TypeError):
                continue
    return out


def main():
    now = datetime.now(TZ)
    store = base.load_existing(DATA_DIR)
    local = {sid: row for rows in store.values() for sid, row in rows.items()}
    if not local:
        log("本地无主源数据，跳过（先运行 collector.py）")
        return
    try:
        alt = to_sessions(fetch_minutes(), now)
    except Exception as e:  # noqa: BLE001
        log(f"备用源拉取失败: {e}")
        return

    # —— 映射校验：重叠轮次必须100%一致 ——
    ct = defaultdict(Counter)
    for sid, code in alt.items():
        if sid in local:
            ct[code][local[sid]["station_name"]] += 1
    overlap = sum(sum(c.values()) for c in ct.values())
    if overlap < MIN_VERIFY:
        log(f"重叠样本不足({overlap}<{MIN_VERIFY})，本次不补缺")
        return
    mapping = {}
    for code, cnt in ct.items():
        name, hit = cnt.most_common(1)[0]
        if hit != sum(cnt.values()) or name in mapping.values():
            log(f"编号映射校验未通过(code={code}: {dict(cnt)})，本次不补缺")
            return
        mapping[code] = name

    # —— 只补缺失轮次，不覆盖主源记录 ——
    added = defaultdict(int)
    for sid, code in sorted(alt.items()):
        if sid in local or code not in mapping:
            continue
        name = mapping[code]
        dt = base.session_to_dt(sid)
        date = dt.strftime("%Y-%m-%d")
        row = {
            "session_id": sid,
            "hit_station": "",
            "station_name": name,
            "star": "",
            "official_prob": "",
            "result_time": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "corrected": "2",  # 2 = 备用源补入
        }
        store.setdefault(date, {})[sid] = row
        added[date] += 1
    if not added:
        log(f"校验通过(重叠{overlap}轮全一致)，无缺口需补")
        return
    for date in sorted(added):
        base.save_day(DATA_DIR, date, store[date])
    log(f"校验通过(重叠{overlap}轮全一致)，补入 {sum(added.values())} 轮: "
        + ", ".join(f"{d}+{n}" for d, n in sorted(added.items())))


if __name__ == "__main__":
    main()
