#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""并发核销实测（本地隔离库 + 真实 HTTP，结果落 JSON 证据）。

口径：**300 个不同 openid 同时 POST /checkin**，不是同一个人连点
（幂等重复已在 verify_p8 验过，那是另一个问题）。输出包含墙钟时间、
成功率、P50/P95/P99、最大延迟与服务端落库条数。

边界要写进证据：本地单 uvicorn worker + SQLite，不含 nginx、微信网关、
公网抖动。它是**下限参考**，不是生产承诺；对外口径只能按实测数字加边界讲。

用法：
    python3 scripts/bench_checkin.py --n 300
    python3 scripts/bench_checkin.py --n 300 --out evidence/checkin-300.json
"""
import argparse
import concurrent.futures
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_HERE)
BACKEND = os.path.join(ROOT, "backend")
# 用当前解释器起服务：开源版不强制建 venv，clone 后装好依赖直接跑即可
VENV_PY = sys.executable


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def wait_health(url, proc, log_path, timeout=25):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            print("服务提前退出：")
            with open(log_path, encoding="utf-8", errors="replace") as f:
                print("".join(f.readlines()[-15:]))
            return False
        try:
            with urllib.request.urlopen(url, timeout=1) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.25)
    return False


def post_checkin(api, openid):
    req = urllib.request.Request(
        api + "/checkin", data=json.dumps({"openid": openid}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read().decode()
            return r.status, (time.perf_counter() - t0) * 1000, body[:120]
    except urllib.error.HTTPError as e:
        return e.code, (time.perf_counter() - t0) * 1000, e.read().decode()[:120]
    except Exception as e:
        return -1, (time.perf_counter() - t0) * 1000, str(e)[:120]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--workers", type=int, default=0, help="默认等于 --n（全并发）")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    n = max(1, args.n)
    workers = args.workers or n

    tmp = tempfile.mkdtemp(prefix="bench-checkin-")
    dbpath = os.path.join(tmp, "data", "signin_staging.db")
    os.makedirs(os.path.dirname(dbpath), exist_ok=True)
    now = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    conn = sqlite3.connect(dbpath)
    conn.row_factory = sqlite3.Row
    sys.path.insert(0, BACKEND)
    os.environ.update({"DB_ENV": "staging", "DB_PATH": dbpath,
                       "ADMIN_TOKEN": "bench-token-123456", "ALLOW_WEAK_TOKEN": "1",
                       "CORS_ORIGINS": "*"})
    import db as _db
    conn = _db.get_conn()      # 首次取连接会建表、播种、补索引
    with _db.transaction() as c:
        for i in range(n):
            c.execute(
                "INSERT INTO registration (activity_id, openid, name, phone_code, phone,"
                " channel, env, created_at, status) VALUES (1,?,?,?,?,?,?,?,'active')",
                ("bench-%04d" % i, "压测%04d" % i, "86", "139%08d" % i,
                 "活动链接", "staging", now),
            )
    conn.close()

    port = free_port()
    log_path = os.path.join(tmp, "server.log")
    env = os.environ.copy()
    env.update({"CHECKIN_SWITCH": "true",
                "WINDOW_START": "2026-01-01 00:00:00+08:00",
                "WINDOW_END": "2027-12-31 23:59:59+08:00"})
    api = "http://127.0.0.1:%d/api" % port
    proc = subprocess.Popen(
        [VENV_PY, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=BACKEND, env=env, stdout=open(log_path, "w", encoding="utf-8"),
        stderr=subprocess.STDOUT,
    )
    try:
        if not wait_health(api + "/health", proc, log_path):
            return 1
        t0 = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(lambda i: post_checkin(api, "bench-%04d" % i), range(n)))
        wall = time.perf_counter() - t0
        ok = sum(1 for s, _, _ in results if 200 <= s < 300)
        err5 = sum(1 for s, _, _ in results if s >= 500 or s < 0)
        from collections import Counter
        errors = Counter("%s %s" % (s, b[:80]) for s, _, b in results if not (200 <= s < 300))
        samples = [{"count": c, "sample": k} for k, c in errors.most_common(5)]
        lat = sorted(x[1] for x in results)
        p = lambda q: round(lat[min(len(lat) - 1, int(len(lat) * q))], 1)
        rows = sqlite3.connect(dbpath).execute("SELECT COUNT(*) FROM checkin").fetchone()[0]
        if err5:
            with open(log_path, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
            print("\n=== 服务端日志尾部（有失败请求）===")
            print("".join(lines[-25:]))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)

    evidence = {
        "at": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
        "scenario": "%d 个不同 openid 核销 /checkin，%d 并发在途（非同一人连点）" % (n, workers),
        "requested": n, "workers": workers,
        "wall_seconds": round(wall, 2),
        "requests_per_second": round(n / wall, 1),
        "success_2xx": ok, "error_5xx_or_timeout": err5,
        "latency_ms": {"p50": p(0.5), "p95": p(0.95), "p99": p(0.99), "max": round(lat[-1], 1)},
        "checkin_rows": rows,
        "error_samples": samples,
        "boundary": "本地单 uvicorn worker + SQLite，未含 nginx / 微信网关 / 公网抖动；为下限参考，非生产承诺。并发在途数=300 时客户端会出现连接重置（握手层，非业务 5xx），现场扫码天然分散，不按同一毫秒群发建模",
    }
    text = json.dumps(evidence, ensure_ascii=False, indent=2)
    print("\n" + text)
    if args.out:
        out = args.out if os.path.isabs(args.out) else os.path.join(ROOT, args.out)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("\n证据已写入：" + out)
    return 0 if ok == n and rows == n and err5 == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
