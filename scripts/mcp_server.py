#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mcp_server.py — 腾讯会议甲方跟进技能 MCP stdio 服务（v1.7 新增）

把技能包八大脚本能力封装为 MCP（Model Context Protocol）stdio 工具，
供任何 MCP 客户端（Qoder/Claude/其他 IDE）直接调用，无需记忆 CLI 参数。

协议：JSON-RPC 2.0 over stdio，Content-Length 帧（LSP 风格）。
启动：python mcp_server.py [--meetings-dir ./meetings]
     （由 MCP 客户端以 stdio 方式拉起；不建议手工运行）

工具清单（17 个）：
  环境     check_environment / check_transcription_env
  转录     detect_transcript_format / normalize_transcript / validate_transcript
  提醒     run_reminder_check（默认 dry-run）/ get_reminder_board
  看板     project_health_board
  导出     export_report
  行情     market_monitor / market_watchlist_load / market_watchlist_save
  代码审核 check_review_tools / run_code_review
  AI 洞察  ai_list_templates / ai_build_prompt / ai_generate（无 key 自动降级）

设计约束：
  - handler 一律在 _silent 上下文里执行：脚本内部 print/日志不会污染
    stdout 协议帧；响应只经 sys.stdout.buffer 单点写出。
  - 所有工具返回 JSON 文本（ensure_ascii=False），异常统一转 isError 结果。
  - 对外发送类动作（提醒真实发送）默认关闭，需显式 dry_run=false。
"""
from __future__ import annotations

import io
import json
import os
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import check_reminders            # noqa: E402
import code_review_helper         # noqa: E402
import export_reports             # noqa: E402
import market_monitor             # noqa: E402
import project_dashboard          # noqa: E402
import setup_check                # noqa: E402
import transcribe_helper          # noqa: E402
import ai_insight_engine          # noqa: E402

try:
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

PROTOCOL_FALLBACK = "2024-11-05"
KNOWN_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18"}
SERVER_INFO = {"name": "tencent-meeting-followup", "version": "1.7.0"}

DEFAULT_MEETINGS_DIR = "./meetings"
_cli_meetings_dir = DEFAULT_MEETINGS_DIR  # main() 里按 --meetings-dir 覆盖


def _meetings_dir(args):
    d = args.get("meetings_dir") or _cli_meetings_dir
    return Path(d)


@contextmanager
def _silent():
    """吞掉 handler 内一切 stdout 输出，保护协议帧不被污染。"""
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        yield buf
    finally:
        sys.stdout = old


def _err(msg):
    return {"isError": True,
            "content": [{"type": "text", "text": str(msg)}]}


def _ok(payload):
    text = payload if isinstance(payload, str) \
        else json.dumps(payload, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": text}]}


def _read_text(path):
    p = Path(path)
    if not p.exists():
        raise ValueError("文件不存在: %s" % p)
    return p.read_text(encoding="utf-8", errors="replace")


# ============================================================ 工具 handlers

def h_check_environment(args):
    py = setup_check.check_py_deps()
    wecom = setup_check.check_wecom()
    tencent = setup_check.check_tencent_cloud()
    email = setup_check.check_email()
    matrix = [{"phase": name, "ok": mark == "✅", "path": path}
              for name, mark, path in
              setup_check.build_capability_matrix(py, wecom, tencent, email)]
    ai = {"ready": ai_insight_engine.api_available(),
          "detail": "DEEPSEEK_API_KEY 就绪" if ai_insight_engine.api_available()
          else "缺少 DEEPSEEK_API_KEY，AI 模板降级为提示词模式"}
    return {"python_deps": py, "wecom": wecom, "tencent_cloud": tencent,
            "email": email, "ai_insight": ai, "capability_matrix": matrix}


def h_check_transcription_env(args):
    return transcribe_helper.check_transcription_env()


def h_detect_transcript_format(args):
    lines = _read_text(args["path"]).strip().split("\n")
    return {"path": args["path"],
            "format": transcribe_helper.detect_format(lines),
            "options": ["standard", "feishu", "xunfei", "generic"]}


def h_normalize_transcript(args):
    text = transcribe_helper.format_transcript(
        args["input_path"], args.get("output_path"))
    return {"format": transcribe_helper.detect_format(
        _read_text(args["input_path"]).strip().split("\n")),
        "output_path": args.get("output_path"),
        "chars": len(text), "text": text}


def h_validate_transcript(args):
    return {"path": args["path"],
            "issues": transcribe_helper.validate_transcript(args["path"])}


def h_run_reminder_check(args):
    root = _meetings_dir(args)
    if not root.is_dir():
        return {"meetings_dir": str(root), "fired_total": 0, "events": [],
                "errors": [{"project": None, "error": "meetings 目录不存在"}]}
    files = sorted(root.glob("*/reminders.json"))
    project = args.get("project")
    if project:
        wanted = {p.strip() for p in project.split(",") if p.strip()}
        files = [f for f in files if f.parent.name in wanted]
    now = check_reminders.try_parse_dt(args.get("now")) or datetime.now()
    dry_run = args.get("dry_run", True)
    log = lambda msg: None  # noqa: E731
    events, errors, total = [], [], 0
    for rfile in files:
        try:
            total += check_reminders.check_project(rfile, now, dry_run, log, events)
        except Exception as e:
            errors.append({"project": rfile.parent.name, "error": str(e)})
    return {"now": now.isoformat(timespec="seconds"),
            "meetings_dir": str(root), "dry_run": dry_run,
            "fired_total": total, "events": events, "errors": errors}


def h_get_reminder_board(args):
    root = _meetings_dir(args)
    files = sorted(root.glob("*/reminders.json")) if root.is_dir() else []
    lines = []
    with _silent():
        check_reminders.show_board(files, lines.append)
    return {"meetings_dir": str(root), "projects": len(files),
            "board": "\n".join(lines)}


def h_project_health_board(args):
    fmt = args.get("format", "json")
    now = project_dashboard.try_parse_dt(args.get("now")) or datetime.now()
    report = project_dashboard.build_report(_meetings_dir(args), now)
    if fmt == "markdown":
        return _ok(project_dashboard.render_markdown(report))
    if fmt == "text":
        return _ok(project_dashboard.render_text(report))
    return report


def h_export_report(args):
    project_dir = args["project_dir"]
    data = export_reports.load_project_data(project_dir)
    if not data:
        return _err("项目目录不存在: %s" % project_dir)
    name = args.get("project_name")
    if not name:
        ps = data.get("project_state")
        name = ps.get("project_id", "") if isinstance(ps, dict) else ""
        name = name or Path(project_dir).name
    base = args.get("output_prefix") or str(
        Path(project_dir) / "exports" / ("%s_报告" % name))
    Path(base).parent.mkdir(parents=True, exist_ok=True)
    types = ["minutes", "followup", "review"] \
        if args.get("type", "all") == "all" else [args["type"]]
    formats = ["docx", "pdf", "xlsx", "pptx"] \
        if args.get("format", "all") == "all" else [args["format"]]
    fn_map = {
        ("minutes", "docx"): export_reports.export_minutes_to_word,
        ("minutes", "pdf"): export_reports.export_minutes_to_pdf,
        ("minutes", "pptx"): export_reports.export_minutes_to_ppt,
        ("followup", "docx"): export_reports.export_followup_to_word,
        ("followup", "pdf"): export_reports.export_followup_to_pdf,
        ("followup", "xlsx"): export_reports.export_followup_to_excel,
        ("review", "docx"): export_reports.export_review_to_word,
        ("review", "pdf"): export_reports.export_review_to_pdf,
    }
    suffix = {"minutes": "会议纪要", "followup": "跟进看板", "review": "审核报告"}
    results = []
    with _silent():
        for typ in types:
            for fmt in formats:
                fn = fn_map.get((typ, fmt))
                if not fn:
                    continue
                r = fn(data, "%s_%s.%s" % (base, suffix[typ], fmt), name)
                results.append({"type": typ, "format": fmt, **r})
    return {"project_name": name, "outputs": results}


def h_market_monitor(args):
    codes = args.get("codes")
    if isinstance(codes, str):
        codes = [c.strip() for c in codes.split(",") if c.strip()]
    if not codes:
        return _err("codes 不能为空（如 ['600000','000001'] 或 '600000,000001'）")
    results = market_monitor.monitor(codes, thresholds=args.get("thresholds"))
    out = {"results": results,
           "alerts": [r for r in results if r.get("is_alert")]}
    if args.get("alerts_path"):
        out["alerts_appended"] = market_monitor.append_alerts(
            args["alerts_path"], results)
    if args.get("text_report", True):
        out["text_report"] = market_monitor.format_report_text(results)
    return out


def h_market_watchlist_load(args):
    return {"watchlist_path": args["path"],
            **market_monitor.load_watchlist(args["path"])}


def h_market_watchlist_save(args):
    path = market_monitor.save_watchlist(
        args["path"], args["codes"],
        hist_turnout=args.get("hist_turnout"),
        thresholds=args.get("thresholds"))
    return {"saved": path, "codes": list(args["codes"])}


def h_check_review_tools(args):
    target = args.get("target", ".")
    langs = [args["lang"]] if args.get("lang") \
        else code_review_helper.detect_language(target)
    tools = []
    for name, config in code_review_helper.TOOLS.items():
        if langs and not set(config["langs"]) & set(langs):
            continue
        ok = code_review_helper.check_tool(name, config)
        tools.append({"name": name, "category": config["category"],
                      "available": ok, "install": None if ok else config["install"]})
    return {"target": target, "languages": langs, "tools": tools,
            "agent_review_notes": ["硬编码密钥检测", "注入类模式识别", "输入校验缺失",
                                   "权限控制", "需求一致性核对", "结构与命名规范"]}


def h_run_code_review(args):
    target = args["target"]
    if not Path(target).is_dir():
        return _err("目录不存在: %s" % target)
    langs = [args["lang"]] if args.get("lang") \
        else code_review_helper.detect_language(target)
    only = set(a.strip() for a in args["tools"].split(",")) \
        if args.get("tools") else None
    out, total = [], 0
    for name, config in code_review_helper.TOOLS.items():
        if langs and not set(config["langs"]) & set(langs):
            continue
        if only and name not in only:
            continue
        if not code_review_helper.check_tool(name, config):
            out.append({"tool": name, "skipped": "未安装（%s）" % config["install"]})
            continue
        result, error = code_review_helper.run_tool(name, config, target)
        if error:
            out.append({"tool": name, "error": error})
        elif isinstance(result, list):
            total += len(result)
            out.append({"tool": name, "category": config["category"],
                        "issue_count": len(result),
                        "issues": result[:80],
                        "truncated": len(result) > 80})
        else:
            text = str(result or "")
            total += max(text.count("\n"), 1 if text else 0)
            out.append({"tool": name, "category": config["category"],
                        "output": text[:8000], "truncated": len(text) > 8000})
    return {"target": target, "languages": langs,
            "total_issues": total, "results": out}


def h_ai_list_templates(args):
    return {"templates": ai_insight_engine.list_templates()}


def _ai_input(args):
    if args.get("input_path"):
        return _read_text(args["input_path"])
    if args.get("input_text"):
        return args["input_text"]
    raise ValueError("需提供 input_text 或 input_path 之一")


def h_ai_build_prompt(args):
    try:
        return ai_insight_engine.build_prompt(
            args["template"], _ai_input(args), args.get("context", ""))
    except KeyError as e:
        return _err(e)


def h_ai_generate(args):
    try:
        prompt = ai_insight_engine.build_prompt(
            args["template"], _ai_input(args), args.get("context", ""))
    except KeyError as e:
        return _err(e)
    resp = ai_insight_engine.call_deepseek(prompt)
    if resp["ok"]:
        return {"degraded": False, "content": resp["content"]}
    return {"degraded": True, "error": resp["error"], "prompt": prompt}


# ============================================================ 工具元数据

def _schema(props, required=None):
    s = {"type": "object", "properties": props}
    if required:
        s["required"] = required
    return s


_S = {"type": "string"}
_B = {"type": "boolean"}
_PATH = {"type": "string", "description": "本地路径（建议绝对路径）"}

TOOL_SPECS = [
    {"name": "check_environment", "description":
        "四类运行环境检测（Python 依赖/企微/腾讯云/邮件）+ AI 引擎状态 + 六阶段能力矩阵",
     "inputSchema": _schema({})},
    {"name": "check_transcription_env", "description":
        "转录环境检测（腾讯云凭证/实时 ASR/音频库/websockets）与模式推荐",
     "inputSchema": _schema({})},
    {"name": "detect_transcript_format", "description":
        "探测转录文本文件格式（standard/feishu/xunfei/generic）",
     "inputSchema": _schema({"path": _PATH}, ["path"])},
    {"name": "normalize_transcript", "description":
        "把第三方转录文本标准化为 [HH:MM:SS] 说话人: 内容 格式；可选写 output_path 落盘",
     "inputSchema": _schema({"input_path": _PATH, "output_path": _PATH},
                            ["input_path"])},
    {"name": "validate_transcript", "description":
        "验证 transcript 格式并列出问题（时间戳/说话人标签/时长估算）",
     "inputSchema": _schema({"path": _PATH}, ["path"])},
    {"name": "run_reminder_check", "description":
        "扫描 reminders.json 执行到期/超期提醒检查。默认 dry_run=true（不发送不回写）；"
        "确认要真实发送提醒时才传 dry_run=false",
     "inputSchema": _schema({
         "meetings_dir": _PATH, "dry_run": _B,
         "now": {"type": "string", "description": "ISO 时间覆盖（测试用）"},
         "project": {"type": "string", "description": "项目名过滤，逗号分隔"}})},
    {"name": "get_reminder_board", "description":
        "全局跟进看板文本（各项目待办状态/提醒触发进度，只读）",
     "inputSchema": _schema({"meetings_dir": _PATH})},
    {"name": "project_health_board", "description":
        "项目健康看板：全部项目阶段进度/逾期待办/行动项完成率/审核记录",
     "inputSchema": _schema({
         "meetings_dir": _PATH,
         "format": {"type": "string", "enum": ["json", "text", "markdown"]},
         "now": {"type": "string"}})},
    {"name": "export_report", "description":
        "从项目目录导出 Word/PDF/Excel/PPT 报告（minutes/followup/review）",
     "inputSchema": _schema({
         "project_dir": _PATH,
         "type": {"type": "string", "enum": ["minutes", "followup", "review", "all"]},
         "format": {"type": "string",
                    "enum": ["docx", "pdf", "xlsx", "pptx", "all"]},
         "output_prefix": _PATH, "project_name": _S})},
    {"name": "market_monitor", "description":
        "A 股行情异动监控（量比/换手率/主力资金三维评分，东财主源+腾讯备源降级）",
     "inputSchema": _schema({
         "codes": {"type": "array", "items": _S,
                   "description": "股票代码，如 ['600000','000001']，也接受逗号分隔字符串"},
         "thresholds": {"type": "object", "description": "覆盖默认阈值"},
         "alerts_path": _PATH, "text_report": _B})},
    {"name": "market_watchlist_load", "description": "读取行情监控 watchlist.json",
     "inputSchema": _schema({"path": _PATH}, ["path"])},
    {"name": "market_watchlist_save", "description": "保存行情监控 watchlist.json",
     "inputSchema": _schema({
         "path": _PATH,
         "codes": {"type": "array", "items": _S},
         "hist_turnout": {"type": "object"},
         "thresholds": {"type": "object"}}, ["path", "codes"])},
    {"name": "check_review_tools", "description":
        "代码审核工具可用性检测（ruff/bandit/pip-audit/semgrep/eslint）",
     "inputSchema": _schema({"target": _PATH, "lang": _S})},
    {"name": "run_code_review", "description":
        "对目标目录运行全部可用代码审核工具，返回结构化问题清单",
     "inputSchema": _schema({
         "target": _PATH,
         "tools": {"type": "string", "description": "仅运行指定工具，逗号分隔"},
         "lang": _S}, ["target"])},
    {"name": "ai_list_templates", "description":
        "列出 AI 纪要洞察引擎的全部提示词模板",
     "inputSchema": _schema({})},
    {"name": "ai_build_prompt", "description":
        "渲染指定模板的 system+user 提示词（不调用 API，交给 agent 自行使用）",
     "inputSchema": _schema({
         "template": {"type": "string", "enum": list(ai_insight_engine.TEMPLATES)},
         "input_text": _S, "input_path": _PATH, "context": _S}, ["template"])},
    {"name": "ai_generate", "description":
        "调用 DeepSeek 按模板生成结果（minutes-extract/action-items/requirements-extract/"
        "review-announcement/followup-weekly）；无 DEEPSEEK_API_KEY 自动降级返回提示词",
     "inputSchema": _schema({
         "template": {"type": "string", "enum": list(ai_insight_engine.TEMPLATES)},
         "input_text": _S, "input_path": _PATH, "context": _S}, ["template"])},
]

HANDLERS = {
    "check_environment": h_check_environment,
    "check_transcription_env": h_check_transcription_env,
    "detect_transcript_format": h_detect_transcript_format,
    "normalize_transcript": h_normalize_transcript,
    "validate_transcript": h_validate_transcript,
    "run_reminder_check": h_run_reminder_check,
    "get_reminder_board": h_get_reminder_board,
    "project_health_board": h_project_health_board,
    "export_report": h_export_report,
    "market_monitor": h_market_monitor,
    "market_watchlist_load": h_market_watchlist_load,
    "market_watchlist_save": h_market_watchlist_save,
    "check_review_tools": h_check_review_tools,
    "run_code_review": h_run_code_review,
    "ai_list_templates": h_ai_list_templates,
    "ai_build_prompt": h_ai_build_prompt,
    "ai_generate": h_ai_generate,
}


# ============================================================ JSON-RPC 帧处理

def handle_request(request, protocol_hint=None):
    """处理一条 JSON-RPC 消息；通知类返回 None（不应有回包）。"""
    if not isinstance(request, dict) or "method" not in request:
        return {"jsonrpc": "2.0", "id": request.get("id") if isinstance(request, dict) else None,
                "error": {"code": -32600, "message": "Invalid Request"}}
    method = request["method"]
    req_id = request.get("id")
    params = request.get("params") or {}

    if method == "initialize":
        ver = params.get("protocolVersion")
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "protocolVersion": ver if ver in KNOWN_PROTOCOLS else PROTOCOL_FALLBACK,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO}}
    if method in ("notifications/initialized", "initialized"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id,
                "result": {"tools": TOOL_SPECS}}
    if method == "tools/call":
        name = params.get("name")
        handler = HANDLERS.get(name)
        if not handler:
            return {"jsonrpc": "2.0", "id": req_id, "result": _err("未知工具: %s" % name)}
        try:
            with _silent():
                payload = handler(params.get("arguments") or {})
        except Exception as e:  # noqa: BLE001 —— 工具失败必须以结果返回，不能打断服务
            return {"jsonrpc": "2.0", "id": req_id, "result": _err(
                "%s: %s" % (type(e).__name__, e))}
        result = payload if (isinstance(payload, dict) and
                             ("isError" in payload or "content" in payload)) \
            else _ok(payload)
        return {"jsonrpc": "2.0", "id": req_id, "result": result}
    if req_id is None:  # 其他通知
        return None
    return {"jsonrpc": "2.0", "id": req_id,
            "error": {"code": -32601, "message": "Method not found: %s" % method}}


def _send(message):
    body = json.dumps(message, ensure_ascii=False).encode("utf-8")
    out = sys.stdout.buffer
    out.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
    out.flush()


def _read_message(stream):
    """读一条帧；返回 dict（解析后的消息）或 None（EOF/无法解析）。"""
    headers = {}
    while True:
        line = stream.readline()
        if not line:
            return None
        line = line.strip()
        if not line:
            break
        try:
            key, val = line.decode("latin-1").split(":", 1)
            headers[key.strip().lower()] = val.strip()
        except ValueError:
            continue
    length = headers.get("content-length")
    if not length:
        return {}
    try:
        n = int(length)
    except ValueError:
        return {}
    data = b""
    while len(data) < n:
        chunk = stream.read(n - len(data))
        if not chunk:
            return None
        data += chunk
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}


def serve_stdin():
    stdin = sys.stdin.buffer
    while True:
        msg = _read_message(stdin)
        if msg is None:
            break
        if not isinstance(msg, dict):
            continue
        resp = handle_request(msg)
        if resp is not None:
            _send(resp)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="MCP stdio 服务（由客户端拉起）")
    ap.add_argument("--meetings-dir", default=DEFAULT_MEETINGS_DIR,
                    help="meetings 根目录默认值（工具参数可覆盖）")
    ap.add_argument("--check", action="store_true",
                    help="自检：输出工具清单 JSON 后退出（供安装验证）")
    ap.add_argument("--version", action="version", version="mcp_server.py v1.7.0")
    args = ap.parse_args(argv)
    global _cli_meetings_dir
    _cli_meetings_dir = args.meetings_dir
    if args.check:
        print(json.dumps({"server": SERVER_INFO,
                          "tools": [t["name"] for t in TOOL_SPECS]},
                         ensure_ascii=False, indent=2))
        return 0
    print("tencent-meeting-followup MCP server (stdio) 就绪，工具 %d 个"
          % len(TOOL_SPECS), file=sys.stderr)
    serve_stdin()
    return 0


if __name__ == "__main__":
    sys.exit(main())
