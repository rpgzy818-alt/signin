#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线核销闸门（2026-12-03）。

守的是四个「实现了但不好用」的细节，每个都是真实缺陷，不是假想：

  1. 前后端批次上限不一致 —— 前端队列上限 200、后端单批上限 50，前端整批发、
     后端整批拒、前端静默吞掉。队列一旦超过 50 条就永远传不上去，且无人察觉。
  2. 预取凭证是异步的、按钮是同步可点的 —— 网慢时工作人员一点就被判
     「无法离线登记」。网络越差越容易撞，而网络差正是这个功能的全部理由。
  3. 补传失败静默吞掉 —— navigator.onLine 只代表有网卡，不代表能连服务器。
     连着 WiFi 没外网时请求失败、队列原样保留，用户以为全传完了。
  4. 没有待补传角标 —— 工作人员不知道本机压着几条，也就不知道该不该去找信号。

闸门验不出「现场手感」，只负责挡住「改回去」。断网核销的真机证据仍按 RD-06 采集。

用法：python3 scripts/verify_offline.py
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_RESULTS = []


def check(name, ok, detail=""):
    _RESULTS.append((name, bool(ok)))
    print("  %-4s %-42s %s" % ("PASS" if ok else "FAIL", name, detail))
    return bool(ok)


def read(rel):
    p = os.path.join(ROOT, rel)
    return open(p, encoding="utf-8").read() if os.path.exists(p) else ""


def main():
    print("\n=== 离线核销闸门 ===")

    js = read("frontend/public/staff.js")
    py = read("backend/routers/staff.py")
    html = read("frontend/flows/staff/verify.html")
    css = read("frontend/flows/staff/staff.css")
    prod = read("frontend/js/app.js")

    print("\n[1] 批次上限前后端一致（这条断了就是「永远传不上去」）")
    m_js = re.search(r"var OFFLINE_BATCH\s*=\s*(\d+)", js)
    m_py = re.search(r"len\(items\)\s*>\s*(\d+)", py)
    js_n = int(m_js.group(1)) if m_js else -1
    py_n = int(m_py.group(1)) if m_py else -2
    check("前端有 OFFLINE_BATCH 常量", js_n > 0, "= %s" % js_n)
    check("后端有单批上限", py_n > 0, "= %s" % py_n)
    check("两侧数字相等", js_n == py_n, "前端 %s / 后端 %s" % (js_n, py_n))

    print("\n[2] 补传必须分批，不能整批塞")
    check("存在分批函数", "function syncOfflineBatch(" in js)
    check("按 slice 提交（不是整个队列）", "items: slice" in js)
    check("不再整批提交", "items: q" not in js)
    check("下标基准是 slice（分片后按 q[i] 会取错条目）", "var it = slice[i]" in js)

    print("\n[3] 队列容量要盖住单场人数")
    m_max = re.search(r"var OFFLINE_MAX\s*=\s*(\d+)", js)
    max_n = int(m_max.group(1)) if m_max else -1
    # 产品定位是 50–300 人单场；队列上限低于 300 就意味着"整场断网时后段全部存不进去"
    check("上限 ≥ 300（单场人数上限）", max_n >= 300, "= %s" % max_n)
    check("offlinePush 返回状态而非布尔", 'return "full"' in js and 'return "ok"' in js)
    check("满队列有专门提示（不能说成网络异常）", 'pushRes === "full"' in js
          and "本机离线记录已满" in js)

    print("\n[4] 补传失败必须可见")
    check("有失败提示函数", "function notifyOfflineSyncFailed(" in js)
    check("提示有节流（30 秒）", "OFFLINE_TIP_AT" in js and "30000" in js)
    check("catch 不再静默吞掉", ".catch(function () { notifyOfflineSyncFailed(); })" in js)
    check("失败时角标转警示色", "markOfflineBadgeWarn" in js and "vf-offline-warn" in css)

    print("\n[5] 待补传角标")
    check("核销页有挂载点", 'id="vf-offline"' in html)
    check("有渲染函数且读 localStorage", "function refreshOfflineBadge(" in js
          and "offlineQueue().length" in js)
    check("入队后刷新", 'refreshOfflineBadge(); return "ok"' in js)
    check("换 hash 进核销页也刷新", 'indexOf("verify") >= 0) refreshOfflineBadge()' in js)

    print("\n[6] 预取竞态：按钮状态机")
    check("有「离线准备中」态", "离线准备中…" in js)
    check("预取期间禁用按钮", 'cf.disabled = true;\n        cf.textContent = "离线准备中…"' in js
          or ("cf.disabled = true" in js and "离线准备中…" in js))
    check("有 3 秒兜底", "3000" in js and "settleConfirm" in js)
    check("拿不到凭证时明示不可用", "确认签到（离线不可用）" in js)

    print("\n[7] 产物已重建")
    check("产物含分批补传", "syncOfflineBatch" in prod)
    check("产物含角标刷新", "refreshOfflineBadge" in prod)
    check("产物含角标挂载点", 'id="vf-offline"' in read("frontend/index.html"))

    ok = sum(1 for _, c in _RESULTS if c)
    total = len(_RESULTS)
    print("\n通过 %d / %d" % (ok, total))
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
