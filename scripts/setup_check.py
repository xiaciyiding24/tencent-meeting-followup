#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
setup_check.py — 腾讯会议跟进 Skill 一键环境检测

用法：
    python setup_check.py              # 检测全部四项
    python setup_check.py --json       # JSON 格式输出（供程序读取）

检测内容：
    1. Python 依赖 (docx, pptx, icalendar, requests, openpyxl)
    2. 企业微信凭证 (WECOM_CORP_ID, WECOM_AGENT_ID, WECOM_SECRET)
    3. 腾讯云凭证 (TENCENTCLOUD_SECRETID, TENCENTCLOUD_SECRETKEY)
    4. 邮件凭证 (EMAIL_*)

每项给出状态 + 缺失时的安装/配置命令。输出阶段可用性矩阵。
"""

import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def check_py_deps():
    """检查 Python 依赖（核心必装 + 可选分开，v1.6.1）

    flask/pycryptodome 仅 wecom_callback.py 回调服务需要，缺失不阻塞六阶段，
    不计入 missing（避免核心流程被误报为降级）。
    """
    deps = {
        "docx": "python-docx",
        "pptx": "python-pptx",
        "icalendar": "icalendar",
        "requests": "requests",
        "openpyxl": "openpyxl",
        "reportlab": "reportlab",
    }
    optional_deps = {
        "flask": "flask",
        "Crypto": "pycryptodome",
    }
    missing = []
    for mod, pkg in deps.items():
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    optional_missing = []
    for mod, pkg in optional_deps.items():
        try:
            __import__(mod)
        except ImportError:
            optional_missing.append(pkg)

    return {
        "status": "PY_DEPS_READY" if not missing else "PY_DEPS_MISSING",
        "missing": missing,
        "optional_missing": optional_missing,
        "install_cmd": f"pip install {' '.join(missing)}" if missing else None,
    }


def check_wecom():
    """检查企业微信凭证"""
    keys = ["WECOM_CORP_ID", "WECOM_AGENT_ID", "WECOM_SECRET"]
    missing = [k for k in keys if not os.environ.get(k)]
    return {
        "status": "WECOM_AUTH_OK" if not missing else "WECOM_AUTH_NEEDED",
        "missing": missing,
        "guide": (
            "前往 work.weixin.qq.com → 应用管理 → 自建应用 → 获取 CorpID/AgentID/Secret"
            if missing else None
        ),
    }


def check_tencent_cloud():
    """检查腾讯云凭证"""
    keys = ["TENCENTCLOUD_SECRETID", "TENCENTCLOUD_SECRETKEY"]
    missing = [k for k in keys if not os.environ.get(k)]
    has_appid = bool(os.environ.get("TENCENT_ASR_APPID"))
    return {
        "status": "TENCENT_AUTH_OK" if not missing else "TENCENT_AUTH_NEEDED",
        "missing": missing,
        "asr_appid": has_appid,
        "guide": (
            "前往 console.cloud.tencent.com/cam/capi 创建 API 密钥"
            if missing else None
        ),
    }


def check_email():
    """检查邮件凭证"""
    keys = ["EMAIL_IMAP_HOST", "EMAIL_SMTP_HOST", "EMAIL_USER", "EMAIL_PASSWORD"]
    missing = [k for k in keys if not os.environ.get(k)]
    return {
        "status": "EMAIL_AUTH_OK" if not missing else "EMAIL_AUTH_NEEDED",
        "missing": missing,
        "guide": (
            "设置环境变量 EMAIL_IMAP_HOST / EMAIL_SMTP_HOST / EMAIL_USER / EMAIL_PASSWORD\n"
            "QQ 邮箱需使用授权码（非登录密码），在 QQ 邮箱设置→账户→POP3/IMAP 中生成"
            if missing else None
        ),
    }


def build_capability_matrix(py, wecom, tencent, email):
    """生成阶段可用性矩阵"""
    phases = []

    # Phase 1: 邮件或企微满足其一即可
    p1_ok = email["status"] == "EMAIL_AUTH_OK" or wecom["status"] == "WECOM_AUTH_OK"
    p1_path = "主路径" if p1_ok else "降级：手动粘贴"
    phases.append(("Phase 1 会前采集", "✅" if p1_ok else "⚠️", p1_path))

    # Phase 2
    p2_ok = email["status"] == "EMAIL_AUTH_OK" or wecom["status"] == "WECOM_AUTH_OK"
    p2_path = "主路径" if p2_ok else "降级：仅生成通知文件"
    phases.append(("Phase 2 会议通知", "✅" if p2_ok else "⚠️", p2_path))

    # Phase 3: 转录只取决于腾讯云凭证（v1.7：此前被全部 Python 依赖门控，
    # 缺 openpyxl 之类与转录无关的包会误报降级）
    p3_ok = tencent["status"] == "TENCENT_AUTH_OK"
    if not p3_ok:
        p3_path = "降级：用户手动上传 transcript.txt"
    else:
        mode = "实时+事后" if tencent["asr_appid"] else "仅事后模式"
        p3_path = f"主路径（{mode}）"
    phases.append(("Phase 3 实时转录", "✅" if p3_ok else "⚠️", p3_path))

    # Phase 4: 按导出格式所需的库分别判级（v1.7：此前"全依赖齐备"才给主路径，
    # 缺任一可选库就误报"仅纯文本"）。注意 missing 里是 pip 包名（python-docx 等）
    missing = set(py.get("missing", []) or [])
    fmt_pairs = [("python-docx", "Word"), ("python-pptx", "PPT"),
                 ("openpyxl", "Excel"), ("reportlab", "PDF")]
    fmt_avail = [label for pkg, label in fmt_pairs if pkg not in missing]
    unavailable = [label for pkg, label in fmt_pairs if pkg in missing]
    p4_ok = bool(fmt_avail)
    if p4_ok and unavailable:
        p4_path = "主路径（%s）；不可用：%s（缺 %s）" % (
            "/".join(fmt_avail), "、".join(unavailable),
            "、".join(pkg for pkg, label in fmt_pairs if pkg in missing))
    elif p4_ok:
        p4_path = "主路径（Word/PPT/Excel/PDF）"
    else:
        p4_path = "降级：仅纯文本（缺 python-docx/pptx/openpyxl/reportlab）"
    phases.append(("Phase 4 会后纪要", "✅" if p4_ok else "⚠️", p4_path))

    # Phase 5
    p5_ok = "icalendar" not in py.get("missing", [])
    p5_path = "主路径（.ics + 轮询）" if p5_ok else "降级：仅 reminders.json + 文本清单"
    phases.append(("Phase 5 跟进日历", "✅" if p5_ok else "⚠️", p5_path))

    # Phase 6
    if tencent["status"] == "TENCENT_AUTH_OK" and py["status"] == "PY_DEPS_READY":
        p6_path = "主路径（文稿+媒体+代码全支持）"
        p6_ok = True
    elif py["status"] == "PY_DEPS_READY":
        p6_path = "降级：文稿+代码可用，媒体审核需人工"
        p6_ok = True
    else:
        p6_path = "降级：仅文稿审核（agent 人工）"
        p6_ok = True
    phases.append(("Phase 6 项目审核", "✅" if p6_ok else "⚠️", p6_path))

    return phases


def print_human(py, wecom, tencent, email):
    """人类可读输出"""
    print("=" * 60)
    print("  腾讯会议跟进 Skill — 环境检测")
    print("=" * 60)
    print()

    # 1. Python 依赖
    print(f"📦 Python 依赖:  {py['status']}")
    if py["missing"]:
        print(f"   缺失: {', '.join(py['missing'])}")
        print(f"   安装: {py['install_cmd']}")
    else:
        print("   ✅ 全部就绪 (docx, pptx, icalendar, requests, openpyxl, reportlab)")
    if py.get("optional_missing"):
        print(f"   ℹ️ 可选缺失（仅企微回调服务需要）: {', '.join(py['optional_missing'])}")
    print()

    # 2. 企业微信
    print(f"💬 企业微信:      {wecom['status']}")
    if wecom["missing"]:
        print(f"   缺失环境变量: {', '.join(wecom['missing'])}")
        print(f"   获取方式: {wecom['guide']}")
    else:
        print("   ✅ 凭证就绪")
    print()

    # 3. 腾讯云
    print(f"☁️  腾讯云:        {tencent['status']}")
    if tencent["missing"]:
        print(f"   缺失环境变量: {', '.join(tencent['missing'])}")
        print(f"   获取方式: {tencent['guide']}")
    else:
        asr_info = "有 ASR AppID（支持实时转录）" if tencent["asr_appid"] else "无 ASR AppID（仅事后模式）"
        print(f"   ✅ 凭证就绪 ({asr_info})")
    print()

    # 4. 邮件
    print(f"📧 邮件:          {email['status']}")
    if email["missing"]:
        print(f"   缺失环境变量: {', '.join(email['missing'])}")
        print(f"   配置方式: {email['guide']}")
    else:
        print("   ✅ 凭证就绪")
    print()

    # 阶段可用性矩阵
    print("-" * 60)
    print("  阶段可用性")
    print("-" * 60)
    phases = build_capability_matrix(py, wecom, tencent, email)
    for name, status, path in phases:
        print(f"  {status}  {name:<16} {path}")
    print()

    # 总结
    ok_count = sum(1 for _, s, _ in phases if "✅" in s)
    print(f"总结：{ok_count}/{len(phases)} 阶段可用主路径。")
    if ok_count < len(phases):
        print("⚠️ 部分阶段降级不影响使用，AI 会自动适配。")
        print("要想全部开启，按上面的提示补装依赖/配置凭证即可。")
    else:
        print("🎉 全部阶段就绪！直接对 AI 说你的需求即可。")

    print()
    print("详细参考见：references/detection.md")


def print_json(py, wecom, tencent, email):
    """JSON 输出"""
    import json
    phases = build_capability_matrix(py, wecom, tencent, email)
    result = {
        "python_deps": py,
        "wecom": wecom,
        "tencent_cloud": tencent,
        "email": email,
        "phases": [
            {"name": n, "status": s, "path": p} for n, s, p in phases
        ],
        "summary": f"{sum(1 for _,s,_ in phases if '✅' in s)}/{len(phases)} phases OK",
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    as_json = "--json" in sys.argv

    py = check_py_deps()
    wecom = check_wecom()
    tencent = check_tencent_cloud()
    email = check_email()

    if as_json:
        print_json(py, wecom, tencent, email)
    else:
        print_human(py, wecom, tencent, email)
