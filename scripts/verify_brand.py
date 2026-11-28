#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""开源版品牌词闸门：公开仓里不许出现机构专属标识与内网域名。

为什么单独一个脚本：平台仓的 `verify_build.py` 已经管住了产物里的机构专属词，
但开源仓是**对外分发**的——源码里的注释、示例、.env.example 同样会被人读到、
被搜索引擎抓到。产物干净不等于仓库干净。

禁词分两组：
  · ORG_WORDS  机构/地域专属——出现即说明从平台仓搬过来时没清干净
  · INTERNAL_HOSTS 内网域名——自部署用户照抄会连不上，且暴露内部系统

**不禁 staging**：那是通用的部署环境概念（DB_ENV=staging/prod 是本项目的合法设计），
开源版自部署也可能真起一套 staging。禁它会误伤正常使用。

用法：python3 scripts/verify_brand.py
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ORG_WORDS = (
    # 机构专属组合词：出现即说明从平台仓搬过来时没清干净。
    "人才卡", "京运才享", "运河人才", "通发展人才",
    "通州", "运河", "副中心", "燃灯", "京运", "才享",
    # 历史场景词：通用活动系统不该带招聘专场的字段口径。
    # 注意「福利」「岗位」单字不进禁词——风控词表里的「加我领福利」是
    # 正常的违规示例，动态表单里用户填「岗位」也是合法内容，禁了会误伤。
    "招聘", "求职", "意向岗位",
)
INTERNAL_HOSTS = (
    "rc.bjjyvip.com", "bjjyvip.com", "rc-api", "100.116.19.81", "59.110.28.178",
)
# 只扫人会读到的文本文件；二进制图片/字体不扫。
SCAN_EXT = {".py", ".js", ".css", ".html", ".md", ".yml", ".yaml", ".json", ".sh", ".example", ".txt"}
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", "node_modules", "data", "uploads"}

# 这些文件里的词是「说明为什么删掉」的元信息，不是残留。
# 闸门自身与 CHANGELOG 要能写出禁词原文，否则以后没人知道在禁什么。
SELF_FILES = {"scripts/verify_brand.py"}


def iter_files():
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            rel = os.path.relpath(os.path.join(dirpath, name), ROOT)
            if rel in SELF_FILES:
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext not in SCAN_EXT and name not in (".env.example", "LICENSE"):
                continue
            yield rel, os.path.join(dirpath, name)


def main():
    hits = []
    files = 0
    for rel, path in iter_files():
        files += 1
        try:
            text = open(path, encoding="utf-8").read()
        except (UnicodeDecodeError, OSError):
            continue
        for word in ORG_WORDS + INTERNAL_HOSTS:
            if word in text:
                # 记录首个命中行，方便直接定位
                lineno = next((i for i, ln in enumerate(text.split("\n"), 1) if word in ln), 0)
                hits.append((rel, lineno, word))
    for rel, ln, word in hits:
        print("FAIL %s:%d  %s" % (rel, ln, word))
    print("\n扫描 %d 个文件，命中 %d 处" % (files, len(hits)))
    if hits:
        print("公开仓必须零命中。逐处删除或改写成中性表述后再提交。")
        return 1
    print("VERIFY_BRAND_PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
