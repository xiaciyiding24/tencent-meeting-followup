# -*- coding: utf-8 -*-
"""scripts/check_reminders.py 单元测试（v1.5.1 优化回归）

覆盖：
- 到期提醒触发与 fired 回写（发送成功/失败重试/unreachable）
- 超期标记 + escalate_to 通知只发一次（escalated_at 去重）
- --json 程序化输出（合法 JSON + events 结构）
- --board 只读不回写
- 单个项目 JSON 损坏不阻塞其他项目
- 时区混比不抛 TypeError

全部用例写 tempfile 临时目录，不污染真实 meetings/。
"""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import check_reminders as cr  # noqa: E402


def _write_project(root: Path, proj: str, reminders: list, updated_at="2026-07-01T00:00:00"):
    pdir = root / proj
    pdir.mkdir(parents=True, exist_ok=True)
    data = {"reminders": reminders, "updated_at": updated_at}
    (pdir / "reminders.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return pdir / "reminders.json"


def _read(rfile: Path):
    return json.loads(rfile.read_text(encoding="utf-8"))


NOW = datetime.fromisoformat("2026-07-25T09:00:00")
LOGS = []


def log(msg):
    LOGS.append(msg)


class TestReminderFiring(unittest.TestCase):
    def setUp(self):
        LOGS.clear()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_due_reminder_sent_and_fired(self):
        """到期+发送成功 -> fired 回写，状态保持 open"""
        rf = _write_project(self.root, "p1", [{
            "content": "UI稿", "due": "2026-07-30T18:00:00", "owner": "李四",
            "email": "a@x.com", "remind_at": ["2026-07-24T09:00:00"],
            "fired": [], "status": "open"}])
        with mock.patch.object(cr, "send_email", return_value=(True, None)):
            n = cr.check_project(rf, NOW, False, log)
        self.assertEqual(n, 1)
        data = _read(rf)
        self.assertEqual(data["reminders"][0]["fired"], ["2026-07-24T09:00:00"])
        self.assertEqual(data["reminders"][0]["status"], "open")

    def test_send_fail_not_fired_for_retry(self):
        """有联系方式但发送失败 -> 不记 fired，下次自动重试"""
        rf = _write_project(self.root, "p1", [{
            "content": "UI稿", "due": "2026-07-30T18:00:00", "owner": "李四",
            "email": "a@x.com", "remind_at": ["2026-07-24T09:00:00"],
            "fired": [], "status": "open"}])
        with mock.patch.object(cr, "send_email", return_value=(False, "SMTP down")):
            n = cr.check_project(rf, NOW, False, log)
        self.assertEqual(n, 0)
        self.assertEqual(_read(rf)["reminders"][0]["fired"], [])

    def test_unreachable_fired_once_stays_open(self):
        """无联系方式 -> 记 fired 防刷屏，状态保持 open 参与超期判定"""
        rf = _write_project(self.root, "p1", [{
            "content": "UI稿", "due": "2026-07-30T18:00:00", "owner": "李四",
            "remind_at": ["2026-07-24T09:00:00"], "fired": [], "status": "open"}])
        n = cr.check_project(rf, NOW, False, log)
        self.assertEqual(n, 1)
        r = _read(rf)["reminders"][0]
        self.assertEqual(r["fired"], ["2026-07-24T09:00:00"])
        self.assertEqual(r["status"], "open")

    def test_future_remind_at_not_fired(self):
        """未到期 remind_at 不触发"""
        rf = _write_project(self.root, "p1", [{
            "content": "UI稿", "due": "2026-08-30T18:00:00", "owner": "李四",
            "email": "a@x.com", "remind_at": ["2026-08-01T09:00:00"],
            "fired": [], "status": "open"}])
        n = cr.check_project(rf, NOW, False, log)
        self.assertEqual(n, 0)

    def test_done_status_skipped(self):
        """非 open 状态不再扫描"""
        rf = _write_project(self.root, "p1", [{
            "content": "UI稿", "due": "2026-07-20T18:00:00", "owner": "李四",
            "email": "a@x.com", "remind_at": ["2026-07-19T09:00:00"],
            "fired": [], "status": "done"}])
        n = cr.check_project(rf, NOW, False, log)
        self.assertEqual(n, 0)


class TestOverdueEscalation(unittest.TestCase):
    def setUp(self):
        LOGS.clear()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _overdue_reminder(self, escalate=True):
        r = {"content": "后端API", "due": "2026-07-20T18:00:00", "owner": "张三",
             "remind_at": [], "fired": [], "status": "open"}
        if escalate:
            r["escalate_to"] = {"email": "boss@x.com"}
        return r

    def test_overdue_marked_and_escalated(self):
        """due 已过 -> overdue + 通知 escalate_to"""
        rf = _write_project(self.root, "p1", [self._overdue_reminder()])
        with mock.patch.object(cr, "send_email", return_value=(True, None)) as m:
            cr.check_project(rf, NOW, False, log)
        r = _read(rf)["reminders"][0]
        self.assertEqual(r["status"], "overdue")
        self.assertIn("escalated_at", r)
        m.assert_called_once()
        self.assertEqual(m.call_args[0][0], "boss@x.com")

    def test_overdue_escalate_only_once(self):
        """超期通知只发一次：第二次运行不再发送（v1.5.1 修复重复轰炸）"""
        rf = _write_project(self.root, "p1", [self._overdue_reminder()])
        with mock.patch.object(cr, "send_email", return_value=(True, None)) as m:
            cr.check_project(rf, NOW, False, log)
            cr.check_project(rf, NOW, False, log)
        self.assertEqual(m.call_count, 1)

    def test_overdue_without_escalate_only_marked(self):
        """无 escalate_to -> 仅标记 overdue，不发送"""
        rf = _write_project(self.root, "p1", [self._overdue_reminder(escalate=False)])
        with mock.patch.object(cr, "send_email") as m:
            cr.check_project(rf, NOW, False, log)
        self.assertEqual(_read(rf)["reminders"][0]["status"], "overdue")
        m.assert_not_called()

    def test_overdue_no_due_field_safe(self):
        """无 due 字段不触发超期分支（v1.5.1 修复变量引用隐患）"""
        rf = _write_project(self.root, "p1", [{
            "content": "待定事项", "owner": "王五",
            "remind_at": [], "fired": [], "status": "open"}])
        cr.check_project(rf, NOW, False, log)  # 不应抛 UnboundLocalError
        self.assertEqual(_read(rf)["reminders"][0]["status"], "open")


class TestCLIJsonOutput(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        _write_project(self.root, "p1", [{
            "content": "UI稿", "due": "2026-07-20T18:00:00", "owner": "李四",
            "email": "a@x.com", "remind_at": ["2026-07-19T09:00:00"],
            "fired": [], "status": "open"}])

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, extra):
        argv = ["check_reminders.py", "--meetings-dir", str(self.root),
                "--now", "2026-07-25T09:00:00"] + extra
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", argv), redirect_stdout(buf):
            rc = cr.main()
        return rc, buf.getvalue()

    def test_json_output_valid_and_events(self):
        """--json 输出合法 JSON 且 events 含 reminder+overdue（v1.5.1 死选项落地）"""
        with mock.patch.object(cr, "send_email", return_value=(True, None)):
            rc, out = self._run(["--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(payload["fired_total"], 1)
        types = {e["type"] for e in payload["events"]}
        self.assertIn("reminder", types)
        self.assertIn("overdue", types)
        self.assertEqual(payload["errors"], [])

    def test_json_mode_silent_log(self):
        """--json 模式下 stdout 只有 JSON（日志静默）"""
        with mock.patch.object(cr, "send_email", return_value=(True, None)):
            _, out = self._run(["--json"])
        self.assertTrue(out.lstrip().startswith("{"))

    def test_broken_project_json_isolated(self):
        """单个项目 reminders.json 损坏 -> 进 errors，不影响其他项目"""
        bad = self.root / "bad-proj"
        bad.mkdir()
        (bad / "reminders.json").write_text("{broken", encoding="utf-8")
        with mock.patch.object(cr, "send_email", return_value=(True, None)):
            rc, out = self._run(["--json"])
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(payload["fired_total"], 1)
        self.assertEqual(len(payload["errors"]), 1)
        self.assertEqual(payload["errors"][0]["project"], "bad-proj")

    def test_board_readonly_no_writeback(self):
        """--board 只读：不改 reminders.json"""
        rf = self.root / "p1" / "reminders.json"
        before = rf.read_text(encoding="utf-8")
        rc, _ = self._run(["--board"])
        self.assertEqual(rc, 0)
        self.assertEqual(rf.read_text(encoding="utf-8"), before)


class TestTimezoneAndDryRun(unittest.TestCase):
    def setUp(self):
        LOGS.clear()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_tz_mix_compare_no_error(self):
        """带时区 now 与朴素 remind_at 混比不抛 TypeError"""
        rf = _write_project(self.root, "p1", [{
            "content": "UI稿", "due": "2026-07-30T18:00:00", "owner": "李四",
            "email": "a@x.com", "remind_at": ["2026-07-24T09:00:00"],
            "fired": [], "status": "open"}])
        now_tz = datetime(2026, 7, 25, 9, 0, tzinfo=timezone.utc)
        with mock.patch.object(cr, "send_email", return_value=(True, None)):
            n = cr.check_project(rf, now_tz, False, log)
        self.assertEqual(n, 1)

    def test_dry_run_no_writeback(self):
        """dry-run 不写盘"""
        rf = _write_project(self.root, "p1", [{
            "content": "UI稿", "due": "2026-07-30T18:00:00", "owner": "李四",
            "email": "a@x.com", "remind_at": ["2026-07-24T09:00:00"],
            "fired": [], "status": "open"}])
        before = rf.read_text(encoding="utf-8")
        with mock.patch.object(cr, "send_email", return_value=(True, None)):
            cr.check_project(rf, NOW, True, log)
        self.assertEqual(rf.read_text(encoding="utf-8"), before)


if __name__ == "__main__":
    unittest.main()
