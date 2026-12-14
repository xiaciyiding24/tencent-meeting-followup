#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
project_dashboard.py — 项目健康看板（v1.6 新增）

只读扫描 meetings/ 下所有项目，聚合阶段进度、待办健康度、审核情况，
一屏掌握全部甲方项目状态。与 check_reminders.py --board 的分工：
    --board 侧重"提醒轮询视角"（逐条提醒的 fired/remind_at 进度）
    本脚本侧重"项目健康视角"（阶段进度 + 逾期/即将到期 + 完成率）

用法：
    python project_dashboard.py                     # 终端可读看板（默认 ./meetings）
    python project_dashboard.py --dir ./meetings    # 指定 meetings 目录
    python project_dashboard.py --json              # JSON 结构化输出（程序化接入）
    python project_dashboard.py --markdown          # Markdown 格式输出到 stdout
    python project_dashboard.py --markdown --output board.md   # Markdown 写入指定文件

设计原则：
    - 纯只读：不发送、不回写任何项目状态
    - 容错隔离：单个项目 JSON 损坏不影响其他项目（错误收集到 errors）
"""

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

try:  # Windows 控制台兼容
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

PHASE_NAMES = {
    "phase-1": "会前采集",
    "phase-2": "会议通知",
    "phase-3": "实时转录",
    "phase-4": "会后纪要",
    "phase-5": "跟进提醒",
    "phase-6": "项目审核",
}

STATUS_ICON = {
    "done": "✅",
    "in_progress": "🔄",
    "pending": "⬜",
    "skipped": "⏭️",
}

DUE_SOON_DAYS = 7


def parse_dt(s):
    return datetime.fromisoformat(s)


def try_parse_dt(s):
    """宽容解析：失败/非字符串返回 None，单条坏数据不影响整节统计（v1.7）。"""
    if not isinstance(s, str):
        return None
    s = s.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(s + "T00:00:00")
    except ValueError:
        return None


def _norm_pair(a, b):
    """朴素/带时区时间混比时统一换算到本地时区再剥掉 tzinfo（v1.7 修复）。"""
    if (a.tzinfo is None) != (b.tzinfo is None):
        if a.tzinfo is not None:
            a = a.astimezone().replace(tzinfo=None)
        else:
            b = b.astimezone().replace(tzinfo=None)
    return a, b


def load_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


# ---------------------------------------------------------------- 单项目扫描

def scan_reminders(path, now):
    """扫描 reminders.json：计数 + 逾期项 + 7 天内到期项。"""
    data = load_json(path)
    out = {"total": 0, "open": 0, "overdue": 0, "done": 0,
           "overdue_items": [], "due_soon_items": []}
    for r in data.get("reminders", []):
        if not isinstance(r, dict):
            continue
        out["total"] += 1
        st = r.get("status") or "open"
        due = r.get("due")
        due_dt = None
        if due:
            parsed = try_parse_dt(due)
            if parsed is not None:
                due_dt, now_n = _norm_pair(parsed, now)
        # 状态计数：status=overdue 或 (open 且 due 已过) 均计入 overdue
        is_overdue = st == "overdue" or (st == "open" and due_dt is not None and due_dt < now_n)
        if st == "done":
            out["done"] += 1
        elif is_overdue:
            out["overdue"] += 1
            out["overdue_items"].append(_brief(r, due))
        else:
            out["open"] += 1
            if due_dt is not None and now_n <= due_dt <= now_n + timedelta(days=DUE_SOON_DAYS):
                out["due_soon_items"].append(_brief(r, due))
    return out


def _brief(r, due):
    return {"owner": r.get("owner"), "content": r.get("content"), "due": due}


def scan_action_items(path, reminders):
    """扫描 action-items.json：总数 + 完成数。

    完成判定优先用 item 自带 status 字段；无 status 字段时回落到
    reminders.json 中 status=done 的条数（两者由 action_item_id 对应）。
    """
    data = load_json(path)
    items = [it for it in data.get("action_items", []) if isinstance(it, dict)]
    total = len(items)
    with_status = [it for it in items if it.get("status")]
    if with_status:
        done = sum(1 for it in with_status if it.get("status") in ("done", "completed"))
    else:
        done = reminders.get("done", 0) if reminders else 0
    # 兜底回落时 reminders.done 与 action_items 条数可能不对应，封顶防"完成率>100%"（v1.7）
    return {"total": total, "done": min(done, total) if total else done}


def scan_reviews(path):
    """review-log.md 存在时统计审核条目数（以 '## ' 开头的二级标题）。"""
    count = 0
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            if line.startswith("## "):
                count += 1
    return count


def scan_project(pdir, now):
    """扫描单个项目目录，返回健康信息 dict。损坏文件隔离到 errors。"""
    info = {
        "project_id": pdir.name,
        "project_name": None,
        "current_phase": None,
        "phases": {},
        "reminders": None,
        "action_items": None,
        "reviews": None,
        "errors": [],
    }

    state_file = pdir / "project-state.json"
    if state_file.is_file():
        try:
            state = load_json(state_file)
            info["project_name"] = state.get("project_name")
            info["current_phase"] = state.get("current_phase")
            info["phases"] = {
                k: v.get("status", "pending")
                for k, v in (state.get("phases") or {}).items()
            }
        except Exception as e:  # noqa: BLE001 —— 单文件损坏不阻塞看板
            info["errors"].append(f"project-state.json: {e}")

    rfile = pdir / "reminders.json"
    if rfile.is_file():
        try:
            info["reminders"] = scan_reminders(rfile, now)
        except Exception as e:  # noqa: BLE001
            info["errors"].append(f"reminders.json: {e}")

    afile = pdir / "action-items.json"
    if afile.is_file():
        try:
            info["action_items"] = scan_action_items(afile, info["reminders"])
        except Exception as e:  # noqa: BLE001
            info["errors"].append(f"action-items.json: {e}")

    rlog = pdir / "review-log.md"
    if rlog.is_file():
        try:
            info["reviews"] = scan_reviews(rlog)
        except Exception as e:  # noqa: BLE001
            info["errors"].append(f"review-log.md: {e}")

    return info


# ---------------------------------------------------------------- 渲染

def health_level(info):
    """项目健康度：逾期 >0 红；即将到期 >0 黄；否则绿。"""
    r = info.get("reminders") or {}
    if r.get("overdue", 0) > 0:
        return "red"
    if r.get("due_soon_items"):
        return "yellow"
    return "green"


def render_text(report):
    """终端人类可读输出。"""
    lines = []
    sep = "=" * 62
    lines.append(sep)
    lines.append(f"  项目健康看板  {report['now']}  （{len(report['projects'])} 个项目）")
    lines.append(sep)
    if not report["projects"]:
        lines.append(f"  未在 {report['meetings_dir']} 发现项目目录")
        return "\n".join(lines)
    icon_map = {"red": "🔴", "yellow": "🟡", "green": "🟢"}
    for p in report["projects"]:
        level = health_level(p)
        title = p["project_name"] or p["project_id"]
        lines.append("")
        lines.append(f"{icon_map[level]} {title}  ({p['project_id']})")
        # 阶段进度条
        if p["phases"]:
            bar = " ".join(
                f"{STATUS_ICON.get(p['phases'].get(k, 'pending'), '⬜')}{PHASE_NAMES[k]}"
                for k in PHASE_NAMES if k in p["phases"]
            )
            lines.append(f"   阶段: {bar}")
            if p["current_phase"]:
                lines.append(f"   当前: {PHASE_NAMES.get(p['current_phase'], p['current_phase'])}")
        # 待办健康度
        r = p.get("reminders")
        if r:
            lines.append(f"   待办: 共 {r['total']} | 进行 {r['open']} | "
                         f"逾期 {r['overdue']} | 完成 {r['done']}")
            for it in r["overdue_items"]:
                lines.append(f"     ⚠️  逾期: {it['content']}（{it['owner']}，截止 {it['due']}）")
            for it in r["due_soon_items"]:
                lines.append(f"     ⏰ 即将到期: {it['content']}（{it['owner']}，截止 {it['due']}）")
        # 行动项完成率
        a = p.get("action_items")
        if a and a["total"]:
            pct = a["done"] * 100 // a["total"]
            lines.append(f"   行动项: {a['done']}/{a['total']} 完成（{pct}%）")
        # 审核情况
        if p.get("reviews") is not None:
            lines.append(f"   审核记录: {p['reviews']} 次")
        for err in p["errors"]:
            lines.append(f"   ❗ 读取异常: {err}")
    lines.append("")
    lines.append(sep)
    n_red = sum(1 for p in report["projects"] if health_level(p) == "red")
    n_yellow = sum(1 for p in report["projects"] if health_level(p) == "yellow")
    lines.append(f"  汇总：🔴 {n_red} 个项目有逾期 | 🟡 {n_yellow} 个项目有即将到期项")
    lines.append(sep)
    return "\n".join(lines)


def render_markdown(report):
    """Markdown 输出（可 --output 落盘，也可 stdout）。"""
    lines = [f"# 项目健康看板", "", f"> 生成时间：{report['now']} | "
             f"项目数：{len(report['projects'])} | 目录：`{report['meetings_dir']}`", ""]
    if not report["projects"]:
        lines.append("未发现项目目录。")
        return "\n".join(lines)
    lines.append("| 项目 | 健康度 | 当前阶段 | 待办(进行/逾期/完成) | 行动项完成率 | 审核次数 |")
    lines.append("|---|---|---|---|---|---|")
    icon_map = {"red": "🔴", "yellow": "🟡", "green": "🟢"}
    for p in report["projects"]:
        level = health_level(p)
        title = p["project_name"] or p["project_id"]
        phase = PHASE_NAMES.get(p.get("current_phase") or "", p.get("current_phase") or "-")
        r = p.get("reminders") or {}
        a = p.get("action_items") or {}
        rate = f"{a['done']}/{a['total']}" if a.get("total") else "-"
        reviews = "-" if p.get("reviews") is None else str(p["reviews"])
        lines.append(f"| {title} | {icon_map[level]} | {phase} | "
                     f"{r.get('open', '-')}/{r.get('overdue', '-')}/{r.get('done', '-')} | "
                     f"{rate} | {reviews} |")
    # 风险明细
    risk = []
    for p in report["projects"]:
        r = p.get("reminders") or {}
        for it in r.get("overdue_items", []):
            risk.append(f"- 🔴 **{p['project_id']}** 逾期：{it['content']}"
                        f"（{it['owner']}，截止 {it['due']}）")
        for it in r.get("due_soon_items", []):
            risk.append(f"- 🟡 **{p['project_id']}** {DUE_SOON_DAYS} 天内到期：{it['content']}"
                        f"（{it['owner']}，截止 {it['due']}）")
    if risk:
        lines += ["", "## 风险明细", ""] + risk
    for p in report["projects"]:
        for err in p["errors"]:
            lines.append(f"- ❗ **{p['project_id']}** 读取异常：{err}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 入口

def build_report(meetings_dir, now):
    root = Path(meetings_dir)
    projects = []
    if root.is_dir():
        for pdir in sorted(p for p in root.iterdir() if p.is_dir()):
            projects.append(scan_project(pdir, now))
    return {
        "now": now.isoformat(timespec="seconds"),
        "meetings_dir": str(root),
        "due_soon_days": DUE_SOON_DAYS,
        "projects": projects,
    }


def main():
    ap = argparse.ArgumentParser(description="项目健康看板（只读，不发送不回写）")
    ap.add_argument("--dir", default="./meetings", help="meetings 根目录（默认 ./meetings）")
    ap.add_argument("--json", action="store_true", help="JSON 结构化输出")
    ap.add_argument("--markdown", action="store_true", help="Markdown 格式输出")
    ap.add_argument("--output", default=None,
                    help="输出文件路径（配合 --markdown/--json 落盘；缺省输出到 stdout）")
    ap.add_argument("--now", default=None, help="覆盖当前时间（ISO 格式，测试用）")
    ap.add_argument("--version", action="version", version="project_dashboard.py v1.7.0")
    args = ap.parse_args()

    if args.now:
        now = try_parse_dt(args.now)
        if now is None:  # v1.7：非法 --now 友好报错，不再裸 traceback
            print(f"--now 无法解析：{args.now!r}（需 ISO 格式，如 2026-07-25T09:00:00）",
                  file=sys.stderr)
            return 2
    else:
        now = datetime.now()
    report = build_report(args.dir, now)

    if args.json:
        text = json.dumps(report, ensure_ascii=False, indent=2)
    elif args.markdown:
        text = render_markdown(report)
    else:
        text = render_text(report)

    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            f.write(text if text.endswith("\n") else text + "\n")
        print(f"✅ 看板已写入 {out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
