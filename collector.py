# -*- coding: utf-8 -*-
"""梦想巴士 / 星穹航线 数据采集器。

巴士: https://zykck.top/dream_bus/api/history?limit=N
      可回溯约3万轮(约21天)，存 data/rounds/YYYY-MM-DD.csv
星穹: https://zykck.top/gongcheng/xingqiong/api/state?limit=500
      服务器仅保留最近500轮(约8.3小时)，存 data/xingqiong/YYYY-MM-DD.csv
      因此星穹依赖本机每10分钟+云端每小时采集接力，停机超8小时会缺轮。

用法:
    python collector.py                 # 两个游戏各增量采集一次
    python collector.py --backfill      # 拉满服务器可提供的全部历史
    python collector.py --game bus      # 只采集巴士
    python collector.py --game xingqiong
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

ROOT = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(ROOT, "data", "collector.log")
TZ = timezone(timedelta(hours=8))  # 北京时间
FIELDS = ["session_id", "hit_station", "station_name", "star",
          "official_prob", "result_time", "corrected"]
UA = {"User-Agent": "Mozilla/5.0 (bus-stats personal collector)"}

GAMES = {
    "bus": {
        "url": "https://zykck.top/dream_bus/api/history?limit={limit}",
        "dir": os.path.join(ROOT, "data", "rounds"),
        "max_limit": 30000,
        "records_key": "records",
    },
    "xingqiong": {
        "url": "https://zykck.top/gongcheng/xingqiong/api/state?limit={limit}",
        "dir": os.path.join(ROOT, "data", "xingqiong"),
        "max_limit": 800,   # 2026-12-14 实测 limit>500 返回800条(约13.3小时窗口)
        "records_key": "records",
    },
}


def log(msg):
    line = f"[{datetime.now(TZ).strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line)
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    try:
        with open(LOG_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()
        if len(lines) > 2200:
            with open(LOG_FILE, "w", encoding="utf-8") as f:
                f.writelines(lines[-2000:])
    except OSError:
        pass


def fetch_records(game, limit, retries=3):
    cfg = GAMES[game]
    url = cfg["url"].format(limit=limit)
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=90) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            if not payload.get("ok"):
                raise RuntimeError("接口返回 ok=false")
            records = payload.get(cfg["records_key"]) or []
            if not isinstance(records, list):
                raise RuntimeError("records 字段异常")
            return records
        except Exception as e:  # noqa: BLE001
            last_err = e
            log(f"[{game}] 拉取失败(第{attempt}次): {e}")
            if attempt < retries:
                time.sleep(5 * attempt)
    raise RuntimeError(f"[{game}] 拉取失败: {last_err}")


def normalize(game, rec):
    """统一两游戏的字段为 FIELDS 格式。"""
    sid = str(rec.get("session_id", ""))
    if len(sid) != 12 or not sid.isdigit():
        return None
    if game == "bus":
        rt = str(rec.get("result_time", ""))
        row = {
            "session_id": sid,
            "hit_station": str(rec.get("hit_station", "")),
            "station_name": str(rec.get("station_name", "")),
            "star": str(rec.get("star", "")),
            "official_prob": str(rec.get("official_prob", "")),
            "result_time": rt,
            "corrected": "1" if rec.get("corrected") else "0",
        }
    else:  # xingqiong: city/name/odds/probability/time
        rt = str(rec.get("time", ""))
        row = {
            "session_id": sid,
            "hit_station": str(rec.get("city", "")),
            "station_name": str(rec.get("name", "")),
            "star": str(rec.get("odds", "")),
            "official_prob": str(rec.get("probability", "")),
            "result_time": rt,
            "corrected": "0",
        }
    if len(row["result_time"]) < 10 or not row["station_name"]:
        return None
    return row


def load_existing(data_dir):
    store = {}
    if not os.path.isdir(data_dir):
        return store
    for name in os.listdir(data_dir):
        if not (name.endswith(".csv") and len(name) == 14):
            continue
        date = name[:-4]
        rows = {}
        with open(os.path.join(data_dir, name), "r", encoding="utf-8",
                  newline="") as f:
            for row in csv.DictReader(f):
                if row.get("session_id"):
                    rows[row["session_id"]] = {k: row.get(k, "")
                                               for k in FIELDS}
        store[date] = rows
    return store


def save_day(data_dir, date, rows):
    os.makedirs(data_dir, exist_ok=True)
    path = os.path.join(data_dir, f"{date}.csv")
    # 防缩水：与磁盘现有记录按 session_id 合并，已有轮次永不丢弃
    # （并发进程持旧快照回写时，磁盘上更新的行得以保留）
    if os.path.exists(path):
        merged = {}
        try:
            with open(path, "r", encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    if row.get("session_id"):
                        merged[row["session_id"]] = {k: row.get(k, "")
                                                     for k in FIELDS}
        except Exception:  # noqa: BLE001
            merged = {}
        merged.update(rows)
        rows = merged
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
    all_sessions = sorted(s for rows in store.values() for s in rows)
    gaps = []
    for prev, cur in zip(all_sessions, all_sessions[1:]):
        try:
            delta = (session_to_dt(cur) - session_to_dt(prev)).total_seconds() / 60
        except ValueError:
            continue
        if delta > 1.5:
            gaps.append((prev, cur, int(round(delta)) - 1))
    return gaps


def collect(game, backfill=False):
    cfg = GAMES[game]
    data_dir = cfg["dir"]
    store = load_existing(data_dir)
    total_before = sum(len(v) for v in store.values())

    if backfill or total_before == 0:
        limit = cfg["max_limit"]
    else:
        newest = max(s for rows in store.values() for s in rows)
        try:
            gap_min = (datetime.now(TZ)
                       - session_to_dt(newest)).total_seconds() / 60
        except ValueError:
            gap_min = cfg["max_limit"]
        limit = min(cfg["max_limit"], max(200, int(gap_min) + 120))

    records = fetch_records(game, limit)
    log(f"[{game}] 接口返回 {len(records)} 条 (limit={limit})")

    added = defaultdict(int)
    updated = 0
    for rec in records:
        row = normalize(game, rec)
        if row is None:
            continue
        date = row["result_time"][:10]
        day = store.setdefault(date, {})
        old = day.get(row["session_id"])
        if old is None:
            day[row["session_id"]] = row
            added[date] += 1
        elif old != row:
            day[row["session_id"]] = row
            updated += 1

    for date in sorted(added):
        save_day(data_dir, date, store[date])
    if updated:
        for date in store:
            save_day(data_dir, date, store[date])

    total_after = sum(len(v) for v in store.values())
    log(f"[{game}] 新增 {total_after - total_before} 轮, 修正 {updated} 轮, "
        f"本地累计 {total_after} 轮")
    for date in sorted(added):
        log(f"  {date}: +{added[date]} (当天累计 {len(store[date])}/1440)")

    gaps = detect_missing_rounds(store)
    if gaps:
        cutoff = (datetime.now(TZ) - timedelta(days=20)).strftime("%Y%m%d%H%M")
        recent = [g for g in gaps if g[1] >= cutoff]
        if recent:
            log(f"[{game}] 警告: 近20天 {len(recent)} 处缺口: {recent[:5]}")
    return total_after - total_before


if __name__ == "__main__":
    backfill = "--backfill" in sys.argv
    only = None
    if "--game" in sys.argv:
        only = sys.argv[sys.argv.index("--game") + 1]
    games = [only] if only else list(GAMES)
    failed = False
    for g in games:
        try:
            collect(g, backfill=backfill)
        except Exception as e:  # noqa: BLE001
            log(f"[{g}] 采集失败: {e}")
            failed = True
    if failed:
        sys.exit(1)
