# -*- coding: utf-8 -*-
"""scripts/code_review_helper.py 单元测试（v1.6.0 回归）

覆盖：
- detect_language 扩展名统计与非目录返回空
- run_tool 各分支：JSON 输出/空输出/非 JSON/超时/未安装/条件工具跳过
- _run_subprocess UTF-8 编码（v1.6 修复：win32 gbk 改 utf-8）
- semgrep 超时配置 300s（v1.6 修复）

fake subprocess 注入，不依赖真实 lint 工具安装。
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import code_review_helper as crh  # noqa: E402


class TestDetectLanguage(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_py_dominant(self):
        for name in ("a.py", "b.py", "c.js"):
            (self.root / name).write_text("pass", encoding="utf-8")
        langs = crh.detect_language(self.root)
        self.assertEqual(langs[0], "py")
        self.assertIn("js", langs)

    def test_empty_dir(self):
        self.assertEqual(crh.detect_language(self.root), [])

    def test_nonexistent_dir(self):
        self.assertEqual(crh.detect_language(str(self.root / "nope")), [])

    def test_unknown_extensions_ignored(self):
        (self.root / "a.txt").write_text("x", encoding="utf-8")
        (self.root / "b.md").write_text("x", encoding="utf-8")
        self.assertEqual(crh.detect_language(self.root), [])


class TestRunTool(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cfg = {"run_cmd": ["fake", "{target}"], "langs": ["py"]}

    def tearDown(self):
        self._tmp.cleanup()

    def _patch(self, result=None, exc=None):
        def fake_run(cmd, timeout=10):
            if exc:
                raise exc
            return result
        return mock.patch.object(crh, "_run_subprocess", side_effect=fake_run)

    def test_json_output_parsed(self):
        issues = [{"code": "E501", "filename": "a.py"}]
        ns = SimpleNamespace(returncode=1, stdout=json.dumps(issues))
        with self._patch(result=ns):
            result, err = crh.run_tool("ruff", self.cfg, self.root)
        self.assertIsNone(err)
        self.assertEqual(result, issues)

    def test_clean_empty_stdout(self):
        ns = SimpleNamespace(returncode=0, stdout="")
        with self._patch(result=ns):
            result, err = crh.run_tool("ruff", self.cfg, self.root)
        # v1.7 契约：干净通过 = ([], None)，"无问题"不再占用 error 槽
        self.assertIsNone(err)
        self.assertEqual(result, [])

    def test_non_json_stdout_kept_as_text(self):
        ns = SimpleNamespace(returncode=0, stdout="line1\nline2")
        with self._patch(result=ns):
            result, err = crh.run_tool("pip_audit", self.cfg, self.root)
        self.assertIsNone(err)
        self.assertEqual(result, "line1\nline2")

    def test_timeout(self):
        with self._patch(exc=subprocess.TimeoutExpired(cmd="fake", timeout=120)):
            result, err = crh.run_tool("ruff", self.cfg, self.root)
        self.assertIsNone(result)
        self.assertIn("超时", err)

    def test_tool_not_installed(self):
        with self._patch(exc=FileNotFoundError("fake")):
            result, err = crh.run_tool("ruff", self.cfg, self.root)
        self.assertIsNone(result)
        self.assertIn("未安装", err)

    def test_conditional_tool_skipped_without_requirements(self):
        cfg = dict(self.cfg, conditional=True)
        result, err = crh.run_tool("pip_audit", cfg, self.root)
        self.assertIsNone(result)
        self.assertIn("requirements.txt", err)

    def test_conditional_tool_runs_with_requirements(self):
        (self.root / "requirements.txt").write_text("requests", encoding="utf-8")
        cfg = dict(self.cfg, conditional=True)
        ns = SimpleNamespace(returncode=0, stdout="")
        with self._patch(result=ns):
            result, err = crh.run_tool("pip_audit", cfg, self.root)
        self.assertIsNone(err)
        self.assertEqual(result, [])

    def test_semgrep_timeout_config_300(self):
        """v1.6 修复：semgrep 首次拉规则集，超时从 120s 提到 300s"""
        self.assertEqual(crh.TOOLS["semgrep"]["timeout"], 300)

    def test_timeout_uses_config_value(self):
        captured = {}

        def fake_run(cmd, timeout=10):
            captured["timeout"] = timeout
            return SimpleNamespace(returncode=0, stdout="")
        cfg = dict(self.cfg, timeout=300)
        with mock.patch.object(crh, "_run_subprocess", side_effect=fake_run):
            crh.run_tool("semgrep", cfg, self.root)
        self.assertEqual(captured["timeout"], 300)


class TestCheckTool(unittest.TestCase):
    def test_available(self):
        ns = SimpleNamespace(returncode=0, stdout="ruff 0.5.0")
        with mock.patch.object(crh, "_run_subprocess", return_value=ns):
            self.assertTrue(crh.check_tool("ruff", crh.TOOLS["ruff"]))

    def test_unavailable_nonzero(self):
        ns = SimpleNamespace(returncode=1, stdout="")
        with mock.patch.object(crh, "_run_subprocess", return_value=ns):
            self.assertFalse(crh.check_tool("ruff", crh.TOOLS["ruff"]))

    def test_unavailable_not_found(self):
        with mock.patch.object(crh, "_run_subprocess", side_effect=FileNotFoundError):
            self.assertFalse(crh.check_tool("ruff", crh.TOOLS["ruff"]))

    def test_unavailable_timeout(self):
        with mock.patch.object(crh, "_run_subprocess",
                               side_effect=subprocess.TimeoutExpired(cmd="x", timeout=10)):
            self.assertFalse(crh.check_tool("ruff", crh.TOOLS["ruff"]))


class TestRunSubprocess(unittest.TestCase):
    def test_utf8_output(self):
        """v1.6 修复：统一 UTF-8，中文输出不乱码"""
        result = crh._run_subprocess(
            [sys.executable, "-c", "print('中文输出 ok')"], timeout=30)
        self.assertEqual(result.returncode, 0)
        self.assertIn("中文输出 ok", result.stdout)


if __name__ == "__main__":
    unittest.main()
