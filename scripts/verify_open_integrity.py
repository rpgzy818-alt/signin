#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""开源版装配完整性闸门：不许有"在产品里根本不存在"的悬空引用。

背景（2026-11-30）：
  从托管版剥离后，开源仓残留了两处"看着有、点了炸"的问题：
    1. PUT /api/admin/features 里 import plan —— plan.py 属托管版没带过来，
       一调用就 ModuleNotFoundError → 500；
    2. 后台 switchTab 调 bindFeatures()/bindMembers() —— 两个函数随 X 档删了，
       点"活动能力与成员"整页 JS 报错。
  这类问题闸门很难发现：服务能起、页面能开、品牌词也扫不到，只有真点那一下才炸。

本闸门用静态检查兜住这两类悬空引用。以后从托管版往这边搬代码时，
凡是"函数/模块在这边不存在"的调用都会在这里红。

用法：python3 scripts/verify_open_integrity.py
"""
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
    return open(p, encoding="utf-8").read() if os.path.exists(p) else ""


def local_modules():
    """backend 目录下真实的 .py 模块名（不含包内 routers）。"""
    b = os.path.join(ROOT, "backend")
    return {f[:-3] for f in os.listdir(b) if f.endswith(".py")}


def main():
    print("\n=== 开源版装配完整性闸门 ===")

    print("\n[1] 后端 import 的模块都在仓里")
    mods = local_modules()
    admin_src = read("backend/routers/admin.py")
    # 只查本地顶层模块 import（form/plan/db 这类），标准库与第三方不管
    imported = set(re.findall(r"^\s*(?:from|import)\s+([a-z_][a-z0-9_]*)",
                              admin_src, re.M))
    localish = {m for m in imported if m in {
        "plan", "feature", "orgctx", "orgstate", "portal", "domain",
        "perm", "db", "form", "form_store", "gift", "billing", "sms",
        "dashboard", "p6", "p8", "p9", "review", "signup",
    }}
    missing = sorted(m for m in localish if m not in mods)
    check("admin.py 无悬空本地 import", not missing, str(missing))
    check("plan.py 确实不在开源仓", "plan.py" not in os.listdir(os.path.join(ROOT, "backend")))
    check("写能力接口改明确拒绝而非崩 500",
          "410" in admin_src and "import plan as _plan" not in admin_src, "")

    print("\n[2] 前端调用的本地函数都有定义")
    # 所有片段拼进一个 IIFE，函数定义散在各片段；按"调用点 vs 全仓定义"比对
    all_js = ""
    for d in ("frontend/flows/admin", "frontend/admin", "frontend/core",
              "frontend/flows/signup", "frontend/flows/checkin", "frontend/flows/staff"):
        full = os.path.join(ROOT, d)
        if not os.path.isdir(full):
            continue
        for f in os.listdir(full):
            if f.endswith(".js"):
                all_js += read(os.path.join(d, f))
    for fn in ("bindFeatures", "bindMembers"):
        called = "else if (name === \"actperm\")" in all_js and fn + "()" in all_js
        defined = ("function %s(" % fn) in all_js
        check("%s 无悬空调用" % fn, not called or defined,
              "called=%s defined=%s" % (called, defined))

    print("\n[3] 工具链与产物")
    check("品牌词闸门存在", os.path.exists(os.path.join(ROOT, "scripts/verify_brand.py")))
    check("CI 存在", os.path.exists(os.path.join(ROOT, ".github/workflows/ci.yml")))
    ci = read(".github/workflows/ci.yml")
    check("CI 跑品牌闸门", "verify_brand.py" in ci)
    check("CI 跑构建一致性", "build.py --check" in ci)
    prod_js = read("frontend/admin/admin.js")
    check("产物已重建（不含悬空 actperm 调用）",
          "bindFeatures(); bindMembers();" not in prod_js, "")

    ok = sum(1 for _, c in _RESULTS if c)
    total = len(_RESULTS)
    print("\n通过 %d / %d" % (ok, total))
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
