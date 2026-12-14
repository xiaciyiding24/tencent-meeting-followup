# -*- coding: utf-8 -*-
"""mcp_server.py 测试：协议处理单元 + 子进程端到端帧收发（stdio server 必须
做子进程 E2E，仅进程内调 handle_request 测不出协议帧发不出去这类致命 bug）"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

import mcp_server

SCRIPTS = Path(mcp_server.__file__).resolve().parent
PROJECT_ROOT = SCRIPTS.parent


# ---------------------------------------------------------------- 协议单元

def test_initialize():
    r = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {}}})
    assert r["id"] == 1
    res = r["result"]
    assert res["protocolVersion"] == "2025-03-26"
    assert res["serverInfo"]["name"] == "tencent-meeting-followup"
    assert "tools" in res["capabilities"]


def test_initialize_unknown_version_falls_back():
    r = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 2, "method": "initialize",
        "params": {"protocolVersion": "1999-01-01"}})
    assert r["result"]["protocolVersion"] == mcp_server.PROTOCOL_FALLBACK


def test_notification_gets_no_response():
    assert mcp_server.handle_request(
        {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_ping_and_unknown_method():
    assert mcp_server.handle_request(
        {"jsonrpc": "2.0", "id": 3, "method": "ping"})["result"] == {}
    bad = mcp_server.handle_request(
        {"jsonrpc": "2.0", "id": 4, "method": "resources/list"})
    assert bad["error"]["code"] == -32601


def test_invalid_request():
    bad = mcp_server.handle_request({"garbage": True})
    assert bad["error"]["code"] == -32600


def test_tools_list_complete_and_schemas_valid():
    r = mcp_server.handle_request({"jsonrpc": "2.0", "id": 5, "method": "tools/list"})
    tools = r["result"]["tools"]
    assert len(tools) == len(mcp_server.HANDLERS)
    names = [t["name"] for t in tools]
    assert len(set(names)) == len(names)
    for t in tools:
        assert t["description"]
        assert t["inputSchema"]["type"] == "object"
        assert t["name"] in mcp_server.HANDLERS
    # 关键能力都有覆盖
    for expected in ("check_environment", "run_reminder_check",
                     "project_health_board", "export_report", "market_monitor",
                     "run_code_review", "ai_generate", "normalize_transcript"):
        assert expected in names


def test_unknown_tool_is_error_result():
    r = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 6, "method": "tools/call",
        "params": {"name": "nope", "arguments": {}}})
    assert r["result"]["isError"] is True


def test_handler_exception_becomes_error_not_crash():
    r = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 7, "method": "tools/call",
        "params": {"name": "detect_transcript_format",
                   "arguments": {"path": "Z:/no/such/file.txt"}}})
    assert r["result"]["isError"] is True
    assert "文件不存在" in r["result"]["content"][0]["text"]


def test_stdout_stays_clean_during_calls(capsys):
    """handler 内部 print 不得泄漏到 stdout（协议帧生命线）"""
    r = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 8, "method": "tools/call",
        "params": {"name": "get_reminder_board",
                   "arguments": {"meetings_dir": str(PROJECT_ROOT / "meetings")}}})
    assert "content" in r["result"]
    assert capsys.readouterr().out == ""


def test_ai_tools_work_in_process():
    r = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 9, "method": "tools/call",
        "params": {"name": "ai_list_templates", "arguments": {}}})
    templates = json.loads(r["result"]["content"][0]["text"])["templates"]
    ids = {t["id"] for t in templates}
    assert "minutes-extract" in ids

    r2 = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 10, "method": "tools/call",
        "params": {"name": "ai_build_prompt",
                   "arguments": {"template": "action-items",
                                 "input_text": "张三下周五前交付设计稿"}}})
    prompt = json.loads(r2["result"]["content"][0]["text"])
    assert "下周五" in prompt["user"]


def test_health_board_json_and_markdown(tmp_path):
    (tmp_path / "p1").mkdir()
    (tmp_path / "p1" / "reminders.json").write_text(json.dumps(
        {"reminders": [{"content": "A", "owner": "甲",
                        "due": "2020-01-01T00:00:00", "status": "open"}]},
        ensure_ascii=False), encoding="utf-8")
    r = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 11, "method": "tools/call",
        "params": {"name": "project_health_board",
                   "arguments": {"meetings_dir": str(tmp_path)}}})
    report = json.loads(r["result"]["content"][0]["text"])
    assert report["projects"][0]["project_id"] == "p1"

    r2 = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 12, "method": "tools/call",
        "params": {"name": "project_health_board",
                   "arguments": {"meetings_dir": str(tmp_path),
                                 "format": "markdown"}}})
    md = r2["result"]["content"][0]["text"]
    assert md[0] != "{"  # markdown 直出文本


def test_reminder_check_dry_run_default(tmp_path):
    proj = tmp_path / "p1"
    proj.mkdir()
    fired_at = []
    (proj / "reminders.json").write_text(json.dumps(
        {"reminders": [{"content": "交付", "owner": "甲", "email": "a@b.c",
                        "due": "2020-01-01T00:00:00", "remind_at": [],
                        "status": "open", "escalated_at": "x"}]},
        ensure_ascii=False), encoding="utf-8")
    original = (proj / "reminders.json").read_text(encoding="utf-8")
    r = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 13, "method": "tools/call",
        "params": {"name": "run_reminder_check",
                   "arguments": {"meetings_dir": str(tmp_path)}}})
    out = json.loads(r["result"]["content"][0]["text"])
    assert out["dry_run"] is True
    assert out["events"][0]["type"] == "overdue"
    # dry-run 不回写文件
    assert (proj / "reminders.json").read_text(encoding="utf-8") == original


def test_market_monitor_requires_codes():
    r = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 14, "method": "tools/call",
        "params": {"name": "market_monitor", "arguments": {"codes": []}}})
    assert r["result"]["isError"] is True


# ---------------------------------------------------------------- 子进程 E2E

def _frame(msg):
    body = json.dumps(msg, ensure_ascii=False).encode("utf-8")
    return b"Content-Length: %d\r\n\r\n" % len(body) + body


def _parse_frames(raw):
    msgs, i = [], 0
    while i < len(raw):
        j = raw.find(b"\r\n\r\n", i)
        if j < 0:
            break
        header = raw[i:j].decode("latin-1")
        length = int([p for p in header.splitlines()
                      if p.lower().startswith("content-length")][0].split(":")[1])
        start = j + 4
        msgs.append(json.loads(raw[start:start + length].decode("utf-8")))
        i = start + length
    return msgs


def test_subprocess_end_to_end():
    """真实 stdio 子进程：发 initialize/tools/list/tools/call，收帧验证。"""
    proc = subprocess.Popen(
        [sys.executable, str(SCRIPTS / "mcp_server.py")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, cwd=str(PROJECT_ROOT))
    payload = _frame({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                      "params": {"protocolVersion": "2024-11-05",
                                 "capabilities": {}}})
    payload += _frame({"jsonrpc": "2.0", "method": "notifications/initialized"})
    payload += _frame({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    payload += _frame({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                       "params": {"name": "ai_list_templates", "arguments": {}}})
    stdout, stderr = proc.communicate(input=payload, timeout=60)

    msgs = _parse_frames(stdout)
    ids = [m.get("id") for m in msgs]
    assert ids == [1, 2, 3], "三请求应恰好三回包（通知无回包）: %s" % stderr.decode("utf-8", "replace")[:400]
    assert msgs[0]["result"]["serverInfo"]["name"] == "tencent-meeting-followup"
    tools = msgs[1]["result"]["tools"]
    assert len(tools) >= 17
    content = msgs[2]["result"]["content"][0]["text"]
    assert "minutes-extract" in content


def test_check_flag_outputs_tool_names():
    r = subprocess.run([sys.executable, str(SCRIPTS / "mcp_server.py"), "--check"],
                       capture_output=True, timeout=60, cwd=str(PROJECT_ROOT))
    data = json.loads(r.stdout.decode("utf-8"))
    assert data["server"]["version"] == "1.7.0"
    assert "run_reminder_check" in data["tools"]
