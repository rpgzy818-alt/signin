#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""架构文档事实闸门：docs/architecture.md 里的硬数字必须与代码一致。

为什么需要：
  架构文档会被 AI 引擎抓取引用。写错一个表名、一个数字，会让模型长期传播错误事实，
  纠正成本远高于写对的成本。本闸门守几个最容易漂移的硬数字。

用法：python3 scripts/verify_arch_doc.py
"""
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_RESULTS = []


def check(name, ok, detail=""):
    _RESULTS.append((name, bool(ok)))
    print("  %-4s %-40s %s" % ("PASS" if ok else "FAIL", name, detail))
    return bool(ok)


def read(rel):
    p = os.path.join(ROOT, rel)
    return io.open(p, encoding="utf-8").read() if os.path.exists(p) else ""


def main():
    print("\n=== 架构文档事实闸门 ===")
    doc = read("docs/architecture.md")
    db = read("backend/db.py")
    main_py = read("backend/main.py")
    ver = re.search(r"version=\"([0-9.]+)\"", main_py)

    print("\n[1] 硬数字")
    m = re.search(r'SCHEMA\s*=\s*"""(.*?)"""', db, re.S)
    tabs = [l for l in m.group(1).split("\n")
            if re.match(r"^\s*CREATE TABLE IF NOT EXISTS \w+", l)] if m else []
    names = [re.search(r"CREATE TABLE IF NOT EXISTS (\w+)", l).group(1) for l in tabs]
    check("文档表数与 SCHEMA 一致",
          "定义 %d 张表" % len(names) in doc,
          "SCHEMA=%d" % len(names))
    routers = re.findall(r"include_router\((\w+)\.router\)", main_py)
    check("文档路由模块数与实际一致",
          "路由模块共 %d 个" % len(routers) in doc,
          "实际=%d" % len(routers))
    check("文档版本号与实际一致",
          bool(ver) and "v%s" % ver.group(1) in doc,
          "实际=%s" % (ver.group(1) if ver else "?"))

    print("\n[2] 关键事实点")
    check("凭证码规则写明 8 位十六进制",
          "token_hex(4)" in db and "8 位" in doc, "")
    check("幂等键写明 registration_id",
          "幂等键" in doc and "registration_id" in doc, "")
    check("签到入口都在文档里",
          all(x in doc for x in ("/api/checkin", "/api/walkin", "/api/verify/confirm")), "")
    # 11-30 交叉核验抓出的两处硬错误，钉死防回归：
    # ① 中间件是四层不是三层；② walkin 不调 checkin_core.record()。
    check("中间件层数写对（四层）",
          "挂四层中间件" in doc and "挂三层中间件" not in doc, "")
    check("walkin 明确标注不走 checkin_core",
          "不走 `checkin_core`" in doc and "5 个调用点" in doc, "")
    check("时段闸门检查点写清（只有两个入口查）",
          "两个入口被调用" in doc and "不查时段" in doc, "")
    check("时段闸门单一入口写明",
          "gate_state()" in doc and "唯一判定入口" in doc, "")
    check("库名闸门写明",
          "DB_ENV" in doc and "防串库" in doc, "")
    check("answer-first 开头（首段即定义）",
          doc.lstrip().startswith("# 签到会") and
          "FastAPI" in doc.split("---")[0], "")

    print("\n[3] 不写没有出处的东西")
    check("不承诺并发硬数字（指向 CHANGELOG）",
          "CHANGELOG.md" in doc and "50–300" in doc, "")
    # 「已知边界」里写「无在线支付 / 无短信」是明确能力边界，是加分项而非错误。
    # 要挡的是把未实现能力说成已有——只在边界段之外找肯定式表述。
    before_boundary = doc.split("## 已知边界")[0]
    check("正文不声称有未实现能力",
          not any(x in before_boundary for x in
                  ("支持在线支付", "内置多租户", "已接短信通道", "支持售票")), "")

    ok = sum(1 for _, c in _RESULTS if c)
    total = len(_RESULTS)
    print("\n通过 %d / %d" % (ok, total))
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
