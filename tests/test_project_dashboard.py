# -*- coding: utf-8 -*-
"""scripts/project_dashboard.py 单元测试（v1.6.0 新功能回归）

覆盖：
- 单项目聚合：阶段进度 / 逾期 / 7 天内到期 / 行动项完成率 / 审核次数
- 健康度分级 red/yellow/green
- 损坏 JSON 隔离不崩
- --json / --markdown / --output 输出（显式指定临时路径，不污染真实目录）
- 空 meetings 目录
"""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import project_dashboard as pd  # noqa: E402

NOW = datetime.fromisoformat("2026-08-19T10:00:00")

STATE = {
    "project_id": "demo",
    "project_name": "演示项目",
    "current_phase": "phase-5",
    "phases": {
        "phase-1": {"status": "done"},
        "phase-2": {"status": "done"},
        "phase-3": {"status": "done"},
        "phase-4": {"status": "done"},
        "phase-5": {"status": "in_progress"},
        "phase-6": {"status": "pending"},
    },
}

REMINDERS = {
    "reminders": [
        {"content": "交付设计稿", "owner": "张三", "due": "2026-08-10T09:00:00",
         "status": "open"},                                    # 已逾期
        {"content": "提交测试报告", "owner": "李四", "due": "2026-08-22T09:00:00",
         "status": "open"},                                    # 3 天内到期
        {"content": "完成需求确认", "owner": "王五", "due": "2026-08-01T09:00:00",
         "status": "done"},                                    # 已完成
        {"content": "历史遗留项", "owner": "赵六", "due": "2026-09-01T09:00:00",
         "status": "overdue"},                                 # 显式 overdue
    ],
}

ACTION_ITEMS = {
    "action_items": [
        {"id": 1, "content": "设计稿", "owner": "张三", "due": "2026-08-10"},
        {"id": 2, "content": "测试报告", "owner": "李四", "due": "2026-08-22"},
        {"id": 3, "content": "需求确认", "owner": "王五", "due": "2026-08-01"},
    ],
}

REVIEW_LOG = "# 审核日志\n\n## 2026-07-22 文稿审核\n结论：通过\n\n## 2026-08-01 代码审核\n结论：需修改\n"


def _make_project(root: Path, pid="demo", state=STATE, reminders=REMINDERS,
                  actions=ACTION_ITEMS, review_log=REVIEW_LOG):
    pdir = root / pid
    pdir.mkdir(parents=True, exist_ok=True)
    if state is not None:
        (pdir / "project-state.json").write_text(
            json.dumps(state, ensure_ascii=False), encoding="utf-8")
    if reminders is not None:
        (pdir / "reminders.json").write_text(
            json.dumps(reminders, ensure_ascii=False), encoding="utf-8")
    if actions is not None:
        (pdir / "action-items.json").write_text(
            json.dumps(actions, ensure_ascii=False), encoding="utf-8")
    if review_log is not None:
        (pdir / "review-log.md").write_text(review_log, encoding="utf-8")
    return pdir


class TestScanProject(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_full_aggregation(self):
        pdir = _make_project(self.root)
        info = pd.scan_project(pdir, NOW)
        self.assertEqual(info["project_id"], "demo")
        self.assertEqual(info["project_name"], "演示项目")
        self.assertEqual(info["current_phase"], "phase-5")
        self.assertEqual(info["phases"]["phase-1"], "done")
        self.assertEqual(info["phases"]["phase-6"], "pending")
        r = info["reminders"]
        self.assertEqual(r["total"], 4)
        self.assertEqual(r["overdue"], 2)     # 逾期 open + 显式 overdue
        self.assertEqual(r["done"], 1)
        self.assertEqual(r["open"], 1)
        overdue_contents = {i["content"] for i in r["overdue_items"]}
        self.assertEqual(overdue_contents, {"交付设计稿", "历史遗留项"})
        soon_contents = {i["content"] for i in r["due_soon_items"]}
        self.assertEqual(soon_contents, {"提交测试报告"})
        # 行动项完成率：无 status 字段时回落 reminders done 数
        self.assertEqual(info["action_items"], {"total": 3, "done": 1})
        self.assertEqual(info["reviews"], 2)
        self.assertEqual(info["errors"], [])

    def test_action_items_with_status_field(self):
        actions = {"action_items": [
            {"id": 1, "content": "a", "status": "done"},
            {"id": 2, "content": "b", "status": "open"},
        ]}
        _make_project(self.root, actions=actions, reminders=None)
        info = pd.scan_project(self.root / "demo", NOW)
        self.assertEqual(info["action_items"], {"total": 2, "done": 1})

    def test_corrupt_reminders_isolated(self):
        """损坏 JSON 不崩，错误收集到 errors，其他数据正常"""
        _make_project(self.root)
        (self.root / "demo" / "reminders.json").write_text("{broken", encoding="utf-8")
        info = pd.scan_project(self.root / "demo", NOW)
        self.assertIsNone(info["reminders"])
        self.assertTrue(any("reminders.json" in e for e in info["errors"]))
        # state 仍正常读取
        self.assertEqual(info["current_phase"], "phase-5")

    def test_corrupt_state_isolated(self):
        _make_project(self.root)
        (self.root / "demo" / "project-state.json").write_text("nope", encoding="utf-8")
        info = pd.scan_project(self.root / "demo", NOW)
        self.assertEqual(info["phases"], {})
        self.assertIsNotNone(info["reminders"])

    def test_empty_project_dir(self):
        pdir = self.root / "bare"
        pdir.mkdir()
        info = pd.scan_project(pdir, NOW)
        self.assertIsNone(info["reminders"])
        self.assertIsNone(info["action_items"])
        self.assertIsNone(info["reviews"])
        self.assertEqual(info["errors"], [])

    def test_tz_mixed_due_no_crash(self):
        """带时区 due 与朴素 now 混比不抛 TypeError"""
        reminders = {"reminders": [
            {"content": "x", "owner": "a", "due": "2026-08-10T09:00:00+08:00",
             "status": "open"}]}
        _make_project(self.root, reminders=reminders, state=None,
                      actions=None, review_log=None)
        info = pd.scan_project(self.root / "demo", NOW)
        self.assertEqual(info["reminders"]["overdue"], 1)

    def test_invalid_due_skipped(self):
        reminders = {"reminders": [
            {"content": "x", "owner": "a", "due": "not-a-date", "status": "open"}]}
        _make_project(self.root, reminders=reminders, state=None,
                      actions=None, review_log=None)
        info = pd.scan_project(self.root / "demo", NOW)
        self.assertEqual(info["reminders"]["open"], 1)
        self.assertEqual(info["reminders"]["overdue"], 0)


class TestHealthLevel(unittest.TestCase):
    def test_red_when_overdue(self):
        info = {"reminders": {"overdue": 1, "due_soon_items": []}}
        self.assertEqual(pd.health_level(info), "red")

    def test_yellow_when_due_soon(self):
        info = {"reminders": {"overdue": 0, "due_soon_items": [{"content": "x"}]}}
        self.assertEqual(pd.health_level(info), "yellow")

    def test_green_when_clean(self):
        self.assertEqual(pd.health_level({"reminders": None}), "green")
        self.assertEqual(pd.health_level({}), "green")


class TestRender(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _make_project(self.root)
        self.report = pd.build_report(self.root, NOW)

    def tearDown(self):
        self._tmp.cleanup()

    def test_text_render_contains_key_info(self):
        out = pd.render_text(self.report)
        self.assertIn("演示项目", out)
        self.assertIn("逾期", out)
        self.assertIn("交付设计稿", out)
        self.assertIn("即将到期", out)
        self.assertIn("1/3", out)          # 行动项完成率
        self.assertIn("审核记录: 2 次", out)

    def test_markdown_render_table_and_risk(self):
        out = pd.render_markdown(self.report)
        self.assertIn("| 项目 | 健康度 |", out)
        self.assertIn("演示项目", out)
        self.assertIn("## 风险明细", out)
        self.assertIn("逾期：交付设计稿", out)
        self.assertIn("7 天内到期：提交测试报告", out)

    def test_text_render_empty_dir(self):
        empty = self.root / "empty"
        empty.mkdir()
        report = pd.build_report(empty, NOW)
        out = pd.render_text(report)
        self.assertIn("发现项目目录", out)


class TestMain(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "meetings"
        self.root.mkdir()
        _make_project(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def _run_main(self, argv):
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", ["project_dashboard.py"] + argv):
            with redirect_stdout(buf):
                code = pd.main()
        return code, buf.getvalue()

    def test_json_output(self):
        code, out = self._run_main(["--dir", str(self.root), "--json",
                                    "--now", "2026-08-19T10:00:00"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(len(data["projects"]), 1)
        self.assertEqual(data["projects"][0]["reminders"]["overdue"], 2)

    def test_markdown_to_output_file(self):
        """--output 显式指定临时路径，不污染真实目录"""
        outfile = Path(self._tmp.name) / "board.md"
        code, out = self._run_main(["--dir", str(self.root), "--markdown",
                                    "--output", str(outfile)])
        self.assertEqual(code, 0)
        self.assertTrue(outfile.is_file())
        content = outfile.read_text(encoding="utf-8")
        self.assertIn("项目健康看板", content)
        self.assertIn("演示项目", content)
        self.assertIn(str(outfile), out)

    def test_json_to_output_file(self):
        outfile = Path(self._tmp.name) / "board.json"
        code, _ = self._run_main(["--dir", str(self.root), "--json",
                                  "--output", str(outfile)])
        self.assertEqual(code, 0)
        data = json.loads(outfile.read_text(encoding="utf-8"))
        self.assertIn("projects", data)

    def test_missing_dir_returns_empty_report(self):
        code, out = self._run_main(["--dir", str(self.root / "nope"), "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["projects"], [])

    def test_text_mode_default(self):
        code, out = self._run_main(["--dir", str(self.root),
                                    "--now", "2026-08-19T10:00:00"])
        self.assertEqual(code, 0)
        self.assertIn("项目健康看板", out)
        self.assertIn("🔴", out)


if __name__ == "__main__":
    unittest.main()
