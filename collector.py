# -*- coding: utf-8 -*-
"""梦想巴士数据采集器。

从 https://zykck.top/dream_bus/api/history 增量拉取逐轮开奖记录，
按北京日期分天存储到 data/rounds/YYYY-MM-DD.csv，自动去重、自动补漏。
服务器历史接口可回溯约 3 万轮（约 21 天），本机短暂离线不会丢数据。

用法:
    python collector.py            # 增量采集一次（定时任务用）
    python collector.py --backfill # 拉满服务器可提供的全部历史（首次初始化用）
"""
import csv
import io
import json
import os
import sys
import time
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone

BASE = "https://zykck.top/dream_bus"
ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data", "rounds")
LOG_FILE = os.path.join(ROOT, "data", "collector.log")
TZ = timezone(timedelta(hours=8))  # 北京时间
FIELDS = ["session_id", "hit_station", "station_name", "star",
          "official_prob", "result_time", "corrected"]
MAX_LIMIT = 30000
UA = {"User-Agent": "Mozilla/5.0 (bus-stats personal collector)"}


def log(msg):
    line = f"[{datetime.now(TZ).strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line)
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    # 日志只保留最近 2000 行
    try:
        with open(LOG_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()
        if len(lines) > 2200:
            with open(LOG_FILE, "w", encoding="utf-8") as f:
                f.writelines(lines[-2000:])
    except OSError:
        pass


def fetch_history(limit, retries=3):
    url = f"{BASE}/api/history?limit={limit}"
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=90) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            if not payload.get("ok"):
                raise RuntimeError("接口返回 ok=false")
            records = payload.get("records") or []
            if not isinstance(records, list):
                raise RuntimeError("records 字段异常")
            return records
        except Exception as e:  # noqa: BLE001
            last_err = e
            log(f"拉取失败(第{attempt}次): {e}")
            if attempt < retries:
                time.sleep(5 * attempt)
    raise RuntimeError(f"拉取历史失败: {last_err}")


def load_existing():
    """返回 {date: {session_id: row}}。"""
    store = {}
    if not os.path.isdir(DATA_DIR):
        return store
    for name in os.listdir(DATA_DIR):
        if not (name.endswith(".csv") and len(name) == 14):
            continue
        date = name[:-4]
        rows = {}
        with open(os.path.join(DATA_DIR, name), "r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                if row.get("session_id"):
                    rows[row["session_id"]] = {k: row.get(k, "") for k in FIELDS}
        store[date] = rows
    return store


def save_day(date, rows):
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, f"{date}.csv")
    ordered = sorted(rows.values(), key=lambda r: r["session_id"])
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDS)
    writer.writeheader()
    writer.writerows(ordered)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(buf.getvalue())
    os.replace(tmp, path)


def session_to_dt(session_id):
    return datetime.strptime(session_id, "%Y%m%d%H%M").replace(tzinfo=TZ)


def detect_missing_rounds(store):
    """检测相邻记录之间缺少的轮次（每分钟一轮）。返回缺口列表。"""
    all_sessions = sorted(s for rows in store.values() for s in rows)
    gaps = []
    for prev, cur in zip(all_sessions, all_sessions[1:]):
        try:
            delta = (session_to_dt(cur) - session_to_dt(prev)).total_seconds() / 60
        except ValueError:
            continue
        if delta > 1.5:  # 缺了至少一轮
            gaps.append((prev, cur, int(round(delta)) - 1))
    return gaps


def collect(backfill=False):
    store = load_existing()
    total_before = sum(len(v) for v in store.values())

    if backfill or total_before == 0:
        limit = MAX_LIMIT
    else:
        newest = max(s for rows in store.values() for s in rows)
        try:
            gap_min = (datetime.now(TZ) - session_to_dt(newest)).total_seconds() / 60
        except ValueError:
            gap_min = MAX_LIMIT
        limit = min(MAX_LIMIT, max(200, int(gap_min) + 120))

    records = fetch_history(limit)
    log(f"接口返回 {len(records)} 条 (limit={limit})")

    added = defaultdict(int)
    updated = 0
    for rec in records:
        sid = str(rec.get("session_id", ""))
        rt = str(rec.get("result_time", ""))
        if len(sid) != 12 or not sid.isdigit() or len(rt) < 10:
            continue
        date = rt[:10]
        row = {
            "session_id": sid,
            "hit_station": str(rec.get("hit_station", "")),
            "station_name": str(rec.get("station_name", "")),
            "star": str(rec.get("star", "")),
            "official_prob": str(rec.get("official_prob", "")),
            "result_time": rt,
            "corrected": "1" if rec.get("corrected") else "0",
        }
        day = store.setdefault(date, {})
        old = day.get(sid)
        if old is None:
            day[sid] = row
            added[date] += 1
        elif old != row:  # 官方修正过的记录，以最新为准
            day[sid] = row
            updated += 1

    for date in sorted(set(list(added.keys()))):
        save_day(date, store[date])
    # 修正可能落在未新增的日期
    if updated:
        for date in store:
            save_day(date, store[date])

    total_after = sum(len(v) for v in store.values())
    log(f"新增 {total_after - total_before} 轮, 修正 {updated} 轮, 本地累计 {total_after} 轮")
    if added:
        for date in sorted(added):
            log(f"  {date}: +{added[date]} (当天累计 {len(store[date])}/1440)")

    gaps = detect_missing_rounds(store)
    if gaps:
        recent_gaps = [g for g in gaps if g[1] >= (datetime.now(TZ) - timedelta(days=20)).strftime("%Y%m%d%H%M")]
        if recent_gaps:
            log(f"警告: 近20天内检测到 {len(recent_gaps)} 处轮次缺口: {recent_gaps[:5]}")
    return total_after - total_before


if __name__ == "__main__":
    backfill = "--backfill" in sys.argv
    try:
        collect(backfill=backfill)
    except Exception as e:  # noqa: BLE001
        log(f"采集失败: {e}")
        sys.exit(1)
