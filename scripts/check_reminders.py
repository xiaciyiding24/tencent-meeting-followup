#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
check_reminders.py — 腾讯会议跟进提醒轮询脚本（Phase 5 配套）

扫描 meetings 目录下所有项目的 reminders.json，对到期提醒通过 邮件/企业微信 发送，
并回写 fired / status 状态。配合操作系统定时任务定期运行（cron / Task Scheduler）。

用法：
    python3 check_reminders.py --meetings-dir ./meetings
    python3 check_reminders.py --meetings-dir ./meetings --dry-run
    python3 check_reminders.py --meetings-dir ./meetings --now 2026-07-24T09:05:00
    python3 check_reminders.py --meetings-dir ./meetings --board   # 全局跟进看板(只读)

发送渠道（按环境变量自动降级；两者都缺时仅输出到控制台/日志，不丢状态）：
    邮件：EMAIL_SMTP_HOST / EMAIL_USER / EMAIL_PASSWORD（SMTP_SSL 465）
    企微：WECOM_CORP_ID / WECOM_AGENT_ID / WECOM_SECRET（需 requests 库）

触发语义：
    - 有联系方式但发送失败 -> 不记入 fired，下次运行自动重试
    - 无联系方式（unreachable）-> 重试永远不会成功，记入 fired 防止日志刷屏，
      该待办仍保持 open 并正常参与超期判定
    - due 已过且仍 open -> 标记 overdue 并提醒 escalate_to（如配置），
      超期通知只在状态翻转时发一次（写入 escalated_at），避免定时任务重复轰炸

reminders.json 由 Phase 5 生成，schema 见 references/phase-5-followup.md 5.4 节。
可选字段 escalate_to: {"email": ..., "wecom_userid": ...} 用于超期提醒我方负责人。
"""

import argparse
import json
import os
import smtplib
import sys
import tempfile
from datetime import datetime
from email.mime.text import MIMEText
from pathlib import Path

try:  # Windows 控制台兼容:避免中文输出 UnicodeEncodeError/乱码
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# ---------------------------------------------------------------- 发送渠道

def send_email(to_addr, subject, body):
    """通过 SMTP_SSL 发送纯文本邮件。返回 (ok, error_or_None)。"""
    host = os.environ.get("EMAIL_SMTP_HOST")
    user = os.environ.get("EMAIL_USER")
    pwd = os.environ.get("EMAIL_PASSWORD")
    if not (host and user and pwd):
        return False, "EMAIL_* 环境变量未配置"
    try:
        msg = MIMEText(body, "plain", "utf-8")
        msg["From"] = user
        msg["To"] = to_addr
        msg["Subject"] = subject
        with smtplib.SMTP_SSL(host, 465, timeout=15) as s:
            s.login(user, pwd)
            s.sendmail(user, [to_addr], msg.as_string())
        return True, None
    except Exception as e:  # noqa: BLE001 —— 轮询脚本需吞异常继续扫描其他项目
        return False, str(e)


def send_wecom(userid, title, body):
    """通过企业微信自建应用发送文本卡片消息。返回 (ok, error_or_None)。"""
    corp = os.environ.get("WECOM_CORP_ID")
    agent = os.environ.get("WECOM_AGENT_ID")
    secret = os.environ.get("WECOM_SECRET")
    if not (corp and agent and secret):
        return False, "WECOM_* 环境变量未配置"
    try:
        import requests  # 延迟导入：无企微凭证时不要求安装 requests
    except ImportError:
        return False, "requests 库未安装"
    try:
        tk = requests.get(
            "https://qyapi.weixin.qq.com/cgi-bin/gettoken",
            params={"corpid": corp, "corpsecret": secret}, timeout=10).json()
        if tk.get("errcode") != 0:
            return False, f"gettoken: {tk}"
        msg = {
            "touser": userid,
            "msgtype": "textcard",
            "agentid": int(agent),
            "textcard": {"title": title, "description": body, "btntxt": "详情"},
        }
        r = requests.post(
            "https://qyapi.weixin.qq.com/cgi-bin/message/send",
            params={"access_token": tk["access_token"]}, json=msg, timeout=10).json()
        return (r.get("errcode") == 0), (None if r.get("errcode") == 0 else str(r))
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def notify(reminder, subject, body, dry_run, log):
    """对一条提醒走全渠道发送（邮件 + 企微），返回是否至少一个渠道成功。"""
    sent = False
    email = reminder.get("email")
    userid = reminder.get("wecom_userid")
    if email:
        ok, err = (True, None) if dry_run else send_email(email, subject, body)
        log(f"    email -> {email}: {'OK' if ok else 'FAIL: ' + str(err)}")
        sent = sent or ok
    if userid:
        ok, err = (True, None) if dry_run else send_wecom(userid, subject, body)
        log(f"    wecom -> {userid}: {'OK' if ok else 'FAIL: ' + str(err)}")
        sent = sent or ok
    if not email and not userid:
        log(f"    [unreachable] {reminder.get('owner')} 无联系方式，仅记录")
    return sent


# ---------------------------------------------------------------- 数据读写

def parse_dt(s):
    return datetime.fromisoformat(s)


def try_parse_dt(s):
    """宽容解析时间字符串，失败返回 None（不中断整条扫描）。

    兼容纯日期（如 2026-07-25，按当天 00:00 处理）、Z 后缀与前后空白。
    """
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
    """朴素/带时区时间混比时统一换算到本地时区再剥掉 tzinfo。

    v1.7 修复：此前直接 replace(tzinfo=None) 把 UTC 时间当墙钟时间，
    带 +00:00/Z 的数据源会让提醒整体提前/延后一个时区偏移量。
    """
    if (a.tzinfo is None) != (b.tzinfo is None):
        if a.tzinfo is not None:
            a = a.astimezone().replace(tzinfo=None)
        else:
            b = b.astimezone().replace(tzinfo=None)
    return a, b


def load_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def save_json_atomic(path, data):
    """先写临时文件再替换，避免轮询中断写坏 reminders.json。"""
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def reminder_body(r):
    return (f"交付内容：{r.get('content')}\n"
            f"截止时间：{r.get('due')}\n"
            f"考核标准：{r.get('criteria') or '（未填写）'}\n"
            f"责任人：{r.get('owner')}")


# ---------------------------------------------------------------- 主逻辑

def check_project(rfile, now, dry_run, log, events=None):
    """扫描单个项目的 reminders.json。

    events（可选 list）：收集结构化事件 {project, type, owner, content, due, channel}
    供 --json 程序化输出；type 为 reminder/overdue/unreachable/error。
    """
    proj = rfile.parent.name
    data = load_json(rfile)
    changed = False
    fired_count = 0
    for r in data.get("reminders", []):
        if not isinstance(r, dict):
            continue
        # overdue 也参与扫描：超期通知发送失败（无 escalated_at）时需要重试（v1.6.1）
        # 缺 status 字段按 open 处理（v1.7：此前 None 被跳过，漏写 status 的待办提醒静默失效，
        # 与 project_dashboard / export_reports 的"缺 status 视为 open"语义对齐）
        if (r.get("status") or "open") not in ("open", "overdue"):
            continue
        # 1) 到期提醒
        reachable = bool(r.get("email") or r.get("wecom_userid"))
        for t in r.get("remind_at", []):
            if t in r.get("fired", []):
                continue
            t_dt = try_parse_dt(t)
            if t_dt is None:
                log(f"  [跳过] {r.get('owner')} - {r.get('content')} 的 remind_at={t!r} 无法解析")
                continue
            t_dt, now_n = _norm_pair(t_dt, now)
            if t_dt <= now_n:
                log(f"  [提醒] {r.get('owner')} - {r.get('content')} (remind_at={t})")
                ok = notify(r, f"[交付提醒] {r.get('content')}", reminder_body(r), dry_run, log)
                # 发送成功 / dry-run / 无联系方式(重试也不会成功) -> 记入 fired;
                # 有联系方式但发送失败 -> 不记,下次运行自动重试
                if ok or dry_run or not reachable:
                    r.setdefault("fired", []).append(t)
                    changed = True
                    fired_count += 1
                    if events is not None:
                        events.append({"project": proj,
                                       "type": "reminder" if reachable else "unreachable",
                                       "owner": r.get("owner"),
                                       "content": r.get("content"),
                                       "due": r.get("due"), "channel": None})
        # 2) 超期检查：due 已过且仍 open -> overdue，提醒我方负责人
        due = r.get("due")
        if not due:
            continue
        due_dt = try_parse_dt(due)
        if due_dt is None:
            log(f"  [跳过] {r.get('content')} 的 due={due!r} 无法解析，不参与超期判定")
            continue
        due_dt, now_n2 = _norm_pair(due_dt, now)
        if due_dt >= now_n2:
            continue
        r["status"] = "overdue"
        changed = True
        esc = r.get("escalate_to") or {}
        if esc.get("email") or esc.get("wecom_userid"):
            if r.get("escalated_at"):
                log(f"  [超期] {r.get('content')} 已于 {r['escalated_at']} 通知过负责人，不重复发送")
            else:
                log(f"  [超期] {r.get('content')} 已过 {due}，通知我方负责人")
                esc_ok = notify(esc, f"[交付超期] {r.get('content')}",
                                reminder_body(r) + f"\n状态：已超期，请跟进 {r.get('owner')}",
                                dry_run, log)
                # 发送成功才记 escalated_at；失败不记，下次运行自动重试（v1.6.1 修复）
                if esc_ok or dry_run:
                    r["escalated_at"] = now.isoformat(timespec="seconds")
                else:
                    log(f"  [超期] 通知发送失败，下次运行将重试")
                if events is not None:
                    events.append({"project": proj, "type": "overdue",
                                   "owner": r.get("owner"),
                                   "content": r.get("content"),
                                   "due": due, "channel": None})
        else:
            log(f"  [超期] {r.get('content')} 已过 {due}（未配置 escalate_to，仅标记）")
            if events is not None:
                events.append({"project": proj, "type": "overdue",
                               "owner": r.get("owner"),
                               "content": r.get("content"),
                               "due": due, "channel": None})
    if changed and not dry_run:
        data["updated_at"] = now.isoformat(timespec="seconds")
        save_json_atomic(rfile, data)
    return fired_count


def show_board(files, log):
    """全局跟进看板：汇总所有项目待办状态（只读，不发送不回写）。"""
    total = {}
    for rfile in files:
        try:
            data = load_json(rfile)
        except Exception as e:  # noqa: BLE001
            log(f"项目：{rfile.parent.name} 读取失败：{e}")
            continue
        log(f"项目：{rfile.parent.name}")
        for r in data.get("reminders", []):
            st = r.get("status", "open")
            total[st] = total.get(st, 0) + 1
            n_fired = len(r.get("fired", []))
            n_plan = len(r.get("remind_at", []))
            due = r.get("due") or "未定"
            log(f"  [{st:^7}] {due:<19} {r.get('owner')}: {r.get('content')}"
                f"（提醒 {n_fired}/{n_plan}）")
    log("汇总：" + (" ".join(f"{k}={v}" for k, v in sorted(total.items())) or "无待办"))


def main():
    ap = argparse.ArgumentParser(description="扫描 meetings 目录，发送到期交付提醒")
    ap.add_argument("--meetings-dir", default="./meetings", help="meetings 根目录")
    ap.add_argument("--dry-run", action="store_true", help="只打印不发送、不回写")
    ap.add_argument("--now", default=None, help="覆盖当前时间（ISO 格式，测试用）")
    ap.add_argument("--board", action="store_true", help="全局跟进看板（只读，不发送）")
    ap.add_argument("--project", default=None,
                    help="仅扫描指定项目（项目目录名，可逗号分隔多个），默认全部")
    ap.add_argument("--json", action="store_true",
                    help="JSON 格式输出扫描结果（程序化调用，静默日志）")
    ap.add_argument("--version", action="version", version="check_reminders.py v1.7.0")
    args = ap.parse_args()

    now = try_parse_dt(args.now) if args.now else datetime.now()
    if now is None:
        if args.json:  # v1.7：--json 模式所有路径都必须输出合法 JSON
            print(json.dumps({"now": None, "meetings_dir": args.meetings_dir,
                              "dry_run": args.dry_run, "fired_total": 0, "events": [],
                              "errors": [{"project": None,
                                          "error": f"--now 无法解析：{args.now!r}"}]},
                             ensure_ascii=False, indent=2))
        else:
            print(f"--now 无法解析：{args.now!r}（需 ISO 格式，如 2026-07-25T09:00:00）")
        return 2
    root = Path(args.meetings_dir)
    if args.json:
        log = lambda msg: None  # noqa: E731 —— JSON 模式静默日志，结果走 stdout
    else:
        log = lambda msg: print(f"[{now:%Y-%m-%d %H:%M}] {msg}")  # noqa: E731

    if not root.is_dir():
        log(f"meetings 目录不存在：{root}")
        if args.json:  # v1.7：目录缺失也要给出可判别的 JSON（区别于 0 条提醒）
            print(json.dumps({"now": now.isoformat(timespec="seconds"),
                              "meetings_dir": str(root), "dry_run": args.dry_run,
                              "fired_total": 0, "events": [],
                              "errors": [{"project": None,
                                          "error": f"meetings 目录不存在：{root}"}]},
                             ensure_ascii=False, indent=2))
        return 0

    files = sorted(root.glob("*/reminders.json"))
    if args.project:
        wanted = {p.strip() for p in args.project.split(",") if p.strip()}
        files = [f for f in files if f.parent.name in wanted]
        if not files:
            log(f"未找到项目 {args.project} 的 reminders.json")
            if args.json:
                print(json.dumps({"now": now.isoformat(timespec="seconds"),
                                  "meetings_dir": str(root), "dry_run": args.dry_run,
                                  "fired_total": 0, "events": [],
                                  "errors": [{"project": args.project,
                                              "error": "项目不存在或无 reminders.json"}]},
                                 ensure_ascii=False, indent=2))
            return 0
    if args.board:
        if args.json:  # v1.7：--board --json 组合此前静默无输出
            lines = []
            show_board(files, lines.append)
            print(json.dumps({"now": now.isoformat(timespec="seconds"),
                              "meetings_dir": str(root), "projects": len(files),
                              "board": "\n".join(lines)},
                             ensure_ascii=False, indent=2))
        else:
            log(f"全局跟进看板（{len(files)} 个项目）")
            show_board(files, log)
        return 0
    log(f"扫描 {root}，发现 {len(files)} 个项目的 reminders.json"
        + ("（dry-run）" if args.dry_run else ""))
    total = 0
    events = []
    errors = []
    for rfile in files:
        log(f"项目：{rfile.parent.name}")
        try:
            total += check_project(rfile, now, args.dry_run, log,
                                   events if args.json else None)
        except Exception as e:  # noqa: BLE001 —— 单个项目损坏不影响其他项目
            log(f"  处理失败：{e}")
            errors.append({"project": rfile.parent.name, "error": str(e)})
    log(f"完成，本次触发提醒 {total} 条")
    if args.json:
        print(json.dumps({"now": now.isoformat(timespec="seconds"),
                          "meetings_dir": str(root),
                          "dry_run": args.dry_run,
                          "fired_total": total,
                          "events": events, "errors": errors},
                         ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
