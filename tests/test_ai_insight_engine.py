# -*- coding: utf-8 -*-
"""ai_insight_engine.py 测试（v1.7 新增）"""
import io
import json

import pytest

import ai_insight_engine as eng


# ---------------------------------------------------------------- 模板元数据

def test_list_templates_summary():
    items = eng.list_templates()
    assert len(items) == len(eng.TEMPLATES)
    for t in items:
        assert t["id"] in eng.TEMPLATES
        for key in ("title", "phase", "description", "input_hint"):
            assert t[key]


def test_all_templates_have_placeholders():
    for tid, t in eng.TEMPLATES.items():
        assert "{input}" in t["user"], tid
        assert "{context}" in t["user"], tid


# ---------------------------------------------------------------- build_prompt

def test_build_prompt_renders_input_and_default_context():
    p = eng.build_prompt("minutes-extract", "[[00:00:01] 张三: 开场]")
    assert p["template"] == "minutes-extract"
    assert "[00:00:01] 张三: 开场" in p["user"]
    assert "无（未提供项目背景）" in p["user"]
    assert p["system"]


def test_build_prompt_custom_context():
    p = eng.build_prompt("action-items", "会议内容", context="泓德基金项目")
    assert "泓德基金项目" in p["user"]


def test_build_prompt_unknown_template():
    with pytest.raises(KeyError):
        eng.build_prompt("nope", "x")


def test_build_prompt_empty_input():
    with pytest.raises(ValueError):
        eng.build_prompt("minutes-extract", "   ")
    with pytest.raises(ValueError):
        eng.build_prompt("minutes-extract", None)


def test_build_prompt_truncates_long_input():
    long_text = "字" * (eng.MAX_INPUT_CHARS + 1000)
    p = eng.build_prompt("minutes-extract", long_text)
    assert "已截断" in p["user"]
    assert len(p["user"]) < eng.MAX_INPUT_CHARS + 5000


# ---------------------------------------------------------------- API 调用

def _fake_urlopen_factory(payload_bytes, captured=None):
    class FakeResp:
        def read(self):
            return payload_bytes

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        if captured is not None:
            captured["req"] = req
            captured["timeout"] = timeout
        return FakeResp()

    return fake_urlopen


def test_api_available(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-abc")
    assert eng.api_available() is True
    monkeypatch.setenv("DEEPSEEK_API_KEY", "  ")
    assert eng.api_available() is False
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert eng.api_available() is False


def test_call_deepseek_missing_key_degrades(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    r = eng.call_deepseek({"system": "s", "user": "u"})
    assert r["ok"] is False
    assert r["content"] is None
    assert "DEEPSEEK_API_KEY" in r["error"]


def test_call_deepseek_success(monkeypatch):
    captured = {}
    body = json.dumps({"choices": [{"message": {"content": "纪要正文"}}]}).encode()
    monkeypatch.setattr(eng.urllib.request, "urlopen",
                        _fake_urlopen_factory(body, captured))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    r = eng.call_deepseek({"system": "sys", "user": "usr"})
    assert r == {"ok": True, "content": "纪要正文", "error": None}
    req = captured["req"]
    assert req.get_header("Authorization") == "Bearer sk-test"
    payload = json.loads(req.data.decode("utf-8"))
    assert payload["messages"][0]["content"] == "sys"
    assert payload["messages"][1]["content"] == "usr"


def test_call_deepseek_custom_base_and_model(monkeypatch):
    captured = {}
    body = json.dumps({"choices": [{"message": {"content": "x"}}]}).encode()
    monkeypatch.setattr(eng.urllib.request, "urlopen",
                        _fake_urlopen_factory(body, captured))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://proxy.local/api/")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-reasoner")
    eng.call_deepseek({"system": "s", "user": "u"})
    assert captured["req"].full_url == "https://proxy.local/api/chat/completions"
    assert json.loads(captured["req"].data.decode())["model"] == "deepseek-reasoner"


def test_call_deepseek_http_error(monkeypatch):
    import urllib.error

    def raise_http(req, timeout=None):
        raise urllib.error.HTTPError(
            "https://x", 429, "Too Many Requests", {}, io.BytesIO(b"rate limited"))

    monkeypatch.setattr(eng.urllib.request, "urlopen", raise_http)
    r = eng.call_deepseek({"system": "s", "user": "u"}, api_key="sk")
    assert r["ok"] is False and "429" in r["error"]


def test_call_deepseek_network_error(monkeypatch):
    def raise_url(req, timeout=None):
        raise eng.urllib.error.URLError("connection refused")

    monkeypatch.setattr(eng.urllib.request, "urlopen", raise_url)
    r = eng.call_deepseek({"system": "s", "user": "u"}, api_key="sk")
    assert r["ok"] is False and "connection refused" in r["error"]


def test_call_deepseek_bad_payload(monkeypatch):
    body = json.dumps({"error": "boom"}).encode()
    monkeypatch.setattr(eng.urllib.request, "urlopen", _fake_urlopen_factory(body))
    r = eng.call_deepseek({"system": "s", "user": "u"}, api_key="sk")
    assert r["ok"] is False and "结构异常" in r["error"]


# ---------------------------------------------------------------- CLI

def test_cli_list_templates_human(capsys):
    assert eng.main(["--list-templates"]) == 0
    out = capsys.readouterr().out
    for tid in eng.TEMPLATES:
        assert tid in out


def test_cli_list_templates_json(capsys):
    assert eng.main(["--list-templates", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert {t["id"] for t in data} == set(eng.TEMPLATES)


def test_cli_no_template_prints_help(capsys):
    assert eng.main([]) == 2


def test_cli_unknown_template(capsys):
    assert eng.main(["--template", "ghost", "--text", "abc"]) == 2
    assert "未知模板" in capsys.readouterr().err


def test_cli_default_mode_outputs_prompt(capsys):
    rc = eng.main(["--template", "review-announcement", "--text", "基金稳赚不赔"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "SYSTEM 提示词" in out and "基金稳赚不赔" in out


def test_cli_run_without_key_degrades_silently_on_stdout(capsys, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    rc = eng.main(["--template", "action-items", "--text", "李四下周五交方案", "--run"])
    assert rc == 0
    cap = capsys.readouterr()
    assert "降级" in cap.err
    assert "USER 提示词" in cap.out  # stdout 仍是提示词，不含报错


def test_cli_run_with_json_flag(capsys, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    rc = eng.main(["--template", "minutes-extract", "--text", "内容",
                   "--run", "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["degraded"] is True and data["content"] is None


def test_cli_run_success_and_output(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    body = json.dumps({"choices": [{"message": {"content": "# 纪要\n完成"}}]}).encode()
    monkeypatch.setattr(eng.urllib.request, "urlopen", _fake_urlopen_factory(body))
    out_file = tmp_path / "minutes.md"
    rc = eng.main(["--template", "minutes-extract", "--text", "转录",
                   "--run", "--output", str(out_file)])
    assert rc == 0
    assert "# 纪要" in capsys.readouterr().out
    assert out_file.read_text(encoding="utf-8") == "# 纪要\n完成"


def test_cli_missing_input_file_exits(capsys):
    with pytest.raises(SystemExit):
        eng.main(["--template", "minutes-extract", "--input", "no_such.txt"])


def test_cli_input_file_utf8(tmp_path, capsys):
    f = tmp_path / "t.txt"
    f.write_text("[00:00:01] 甲方: 时间要提前", encoding="utf-8")
    rc = eng.main(["--template", "requirements-extract", "--input", str(f)])
    assert rc == 0
    assert "时间要提前" in capsys.readouterr().out
