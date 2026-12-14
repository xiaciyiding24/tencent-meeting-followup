# -*- coding: utf-8 -*-
"""v1.7.0 修复与加固回归测试（对应全面审查清单）"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import check_reminders
import export_reports
import market_monitor
import project_dashboard
import transcribe_helper
import wecom_callback


# ---------------------------------------------------------------- 高严重度

class TestPptActionItemsNeverBlank:
    """修复#1：行动项详情页 run.text 从未赋值导致 PPT 该页永远空白"""

    def test_action_items_text_present_in_pptx(self, tmp_path):
        from pptx import Presentation
        data = {
            "action_items": [
                {"id": 1, "content": "确认UI设计稿", "owner": "张三", "due": "2026-07-25"},
                {"id": 2, "content": "申请商户号", "owner": "李四", "due": "2026-07-23"},
            ],
            "reminders": [],
            "meeting": {"subject": "评审会"},
            "minutes": "# 纪要\n内容",
        }
        out = tmp_path / "m.pptx"
        r = export_reports.export_minutes_to_ppt(data, str(out), "测试项目")
        assert "file" in r, r
        texts = []
        for slide in Presentation(str(out)).slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    texts.append(shape.text_frame.text)
        joined = "\n".join(texts)
        assert "确认UI设计稿" in joined
        assert "张三" in joined


class TestMissingStatusStillFires:
    """修复#2：缺 status 字段的待办按 open 处理，不再静默跳过"""

    def _run(self, tmp_path, reminder, dry_run=True):
        proj = tmp_path / "p1"
        proj.mkdir()
        rfile = proj / "reminders.json"
        rfile.write_text(json.dumps({"reminders": [reminder]}, ensure_ascii=False),
                         encoding="utf-8")
        events = []
        now = datetime(2026, 7, 25, 9, 0, 0)
        fired = check_reminders.check_project(rfile, now, dry_run, lambda m: None, events)
        return fired, events, json.loads(rfile.read_text(encoding="utf-8"))

    def test_no_status_due_passed_marks_overdue(self, tmp_path):
        fired, events, data = self._run(
            tmp_path,
            {"content": "交付方案", "owner": "张三",
             "due": "2026-07-24T09:00:00", "remind_at": []},
            dry_run=False)
        assert events and events[0]["type"] == "overdue"
        assert data["reminders"][0]["status"] == "overdue"

    def test_no_status_remind_at_fires_dry_run(self, tmp_path):
        fired, events, _ = self._run(tmp_path, {
            "content": "交付稿", "owner": "李四",
            "due": "2026-07-26T09:00:00", "remind_at": ["2026-07-25T09:00:00"],
        })
        assert fired == 1
        assert events[0]["type"] == "unreachable"  # 无联系方式仍触发扫描

    def test_done_status_still_skipped(self, tmp_path):
        fired, events, _ = self._run(tmp_path, {
            "content": "已完成项", "owner": "王五", "status": "done",
            "due": "2026-07-24T09:00:00", "remind_at": ["2026-07-25T09:00:00"],
        })
        assert fired == 0 and events == []


class TestFormatReportNoneChangePct:
    """修复#3：change_pct/price 为 None（停牌）不再 TypeError 崩溃"""

    def _result(self, **over):
        quote = {"code": "600000", "name": "浦发银行", "price": 8.1,
                 "change_pct": 1.2, "volume_ratio": 3.5, "turnover": 5.0,
                 "amount": 1e8}
        quote.update(over)
        return market_monitor.evaluate(quote)

    def test_none_change_pct_ok(self):
        text = market_monitor.format_report_text(
            [self._result(change_pct=None, price=None)])
        assert "—" in text and "浦发银行" in text

    def test_normal_still_shows_percent(self):
        text = market_monitor.format_report_text([self._result()])
        assert "+1.20%" in text


# ---------------------------------------------------------------- 中严重度

class TestFollowupPdfIndependent:
    """修复#4：跟进看板 PDF 独立渲染（已由 test_export_reports 断言标题，
    这里补提醒触发进度列）"""

    def test_fired_progress_in_pdf(self, tmp_path):
        data = {"reminders": [{"content": "交付A", "owner": "张三",
                               "due": "2026-07-25T09:00:00", "status": "open",
                               "remind_at": ["t1", "t2"], "fired": ["t1"]}],
                "action_items": []}
        out = tmp_path / "f.pdf"
        r = export_reports.export_followup_to_pdf(data, str(out), "P")
        if "error" in r:
            pytest.skip("reportlab/pdfplumber 环境缺失")
        import pdfplumber
        with pdfplumber.open(r["file"]) as pdf:
            text = "\n".join(p.extract_text() or "" for p in pdf.pages)
        assert "1/2" in text


class TestGbkAndBomTolerance:
    """修复#5：ANSI(GBK) 与 UTF-8 BOM 文本读取不崩溃、BOM 不残留"""

    def test_transcribe_gbk(self, tmp_path):
        f = tmp_path / "gbk.txt"
        f.write_bytes("张三(00:01:23)：内容一二三".encode("gbk"))
        out = transcribe_helper.format_transcript(str(f))
        assert "内容一二三" in out

    def test_transcribe_bom_stripped(self, tmp_path):
        f = tmp_path / "bom.txt"
        f.write_bytes("\ufeff[00:00:01] 张三(原文): 你好".encode("utf-8"))
        out = transcribe_helper.format_transcript(str(f))
        assert "\ufeff" not in out
        assert out.startswith("[00:00:01]")

    def test_export_loader_gbk_txt(self, tmp_path):
        pdir = tmp_path / "proj"
        pdir.mkdir()
        (pdir / "minutes.txt").write_bytes("会议纪要：顺利".encode("gbk"))
        data = export_reports.load_project_data(pdir)
        assert "顺利" in data["minutes"]

    def test_load_json_bom(self, tmp_path):
        f = tmp_path / "r.json"
        f.write_bytes(json.dumps({"reminders": []}, ensure_ascii=False).encode("utf-8-sig"))
        assert check_reminders.load_json(f) == {"reminders": []}


class TestExportNoArgUsage:
    """修复#6：不带参数直接运行 export_reports 打印帮助返回 2，不再 TypeError"""

    def test_no_args_returns_2(self, monkeypatch, capsys):
        monkeypatch.setattr(sys, "argv", ["export_reports.py"])
        rc = export_reports.main()
        assert rc == 2
        assert "project_dir" in capsys.readouterr().err


class TestTimezoneNormalization:
    """修复#7：aware UTC 时间与 naive 本地时间混比先换算时区，不再当墙钟砍掉"""

    def test_norm_pair_converts_aware_to_local(self):
        now_local = datetime(2026, 7, 25, 9, 0, 0)  # 视为本地朴素时间
        utc_dt = datetime(2026, 7, 25, 1, 0, 0, tzinfo=timezone.utc)
        a, b = check_reminders._norm_pair(utc_dt, now_local)
        expected_local = utc_dt.astimezone().replace(tzinfo=None)
        assert a == expected_local and b == now_local

    def test_try_parse_dt_supports_z_suffix(self):
        dt = check_reminders.try_parse_dt("2026-07-25T01:00:00Z")
        assert dt is not None and dt.tzinfo is not None

    def test_dashboard_same_fix(self):
        utc_dt = datetime(2026, 7, 25, 1, 0, 0, tzinfo=timezone.utc)
        a, _ = project_dashboard._norm_pair(utc_dt, datetime(2026, 7, 25, 9, 0))
        assert a == utc_dt.astimezone().replace(tzinfo=None)


class TestDashboardBadDataIsolation:
    """修复#8：due 为非字符串（int）只跳过该条判定，不再毁掉整节统计"""

    def test_int_due_does_not_break_section(self, tmp_path):
        f = tmp_path / "reminders.json"
        f.write_text(json.dumps({"reminders": [
            {"content": "坏数据", "owner": "甲", "due": 20260725},
            {"content": "好数据", "owner": "乙", "due": "2026-07-24T09:00:00"},
        ]}, ensure_ascii=False), encoding="utf-8")
        out = project_dashboard.scan_reminders(f, datetime(2026, 7, 25, 9, 0))
        assert out["total"] == 2
        assert len(out["overdue_items"]) == 1  # 好数据仍被正确判逾期

    def test_bad_now_cli_friendly_exit(self, monkeypatch, capsys):
        monkeypatch.setattr(sys, "argv", ["project_dashboard.py", "--now", "not-a-date"])
        assert project_dashboard.main() == 2
        assert "无法解析" in capsys.readouterr().err


class TestMarketJsonStdoutPure:
    """修复#11：--json 时 watchlist/alerts 提示走 stderr，stdout 保持纯 JSON"""

    def test_stdout_is_pure_json(self, tmp_path, capsys):
        quote = {"code": "600000", "name": "N", "price": 8.0, "change_pct": 1.0,
                 "volume_ratio": 4.0, "turnover": 8.0, "amount": 1e8}
        alerts = tmp_path / "alerts.jsonl"
        orig_quote = market_monitor.fetch_quote
        orig_flow = market_monitor.fetch_capital_flow
        market_monitor.fetch_quote = lambda code, timeout=10: dict(quote, code=code)
        market_monitor.fetch_capital_flow = lambda code, timeout=10: None
        try:
            rc = market_monitor.main(["--watch", "600000", "--json",
                                      "--alerts", str(alerts),
                                      "--save-watchlist",
                                      "--watchlist", str(tmp_path / "wl.json")])
        finally:
            market_monitor.fetch_quote = orig_quote
            market_monitor.fetch_capital_flow = orig_flow
        assert rc in (0, 1)
        out = capsys.readouterr()
        parsed = json.loads(out.out)  # stdout 可直接解析（修复核心断言）
        assert parsed[0]["code"] == "600000"
        assert (rc == 1) == bool(parsed[0].get("is_alert"))
        assert "watchlist 已保存" in out.err

    def test_fetch_failure_does_not_mask_alert(self, capsys):
        """修复#21：某只股票行情失败不再短路，其余股票告警仍返回退出码 1"""
        alert_quote = {"code": "600000", "name": "N", "price": 8.0,
                       "change_pct": 5.0, "volume_ratio": 10.0,
                       "turnover": 20.0, "amount": 1e8}

        def fake_fetch(code, timeout=10):
            if code == "000001":
                raise RuntimeError("网络失败")
            return dict(alert_quote, code=code)

        orig_q, orig_f = market_monitor.fetch_quote, market_monitor.fetch_capital_flow
        market_monitor.fetch_quote = fake_fetch
        market_monitor.fetch_capital_flow = lambda code, timeout=10: None
        try:
            rc = market_monitor.main(["--watch", "000001,600000", "--json"])
        finally:
            market_monitor.fetch_quote = orig_q
            market_monitor.fetch_capital_flow = orig_f
        capsys.readouterr()
        assert rc == 1


class TestRunToolCleanContract:
    """修复#13：干净通过 = ([], None)；print_run 打印 ✅ 而非 ⚠️"""

    def test_print_run_shows_checkmark_for_clean(self, monkeypatch, capsys, tmp_path):
        import code_review_helper as crh
        (tmp_path / "a.py").write_text("x=1", encoding="utf-8")
        monkeypatch.setattr(crh, "check_tool", lambda n, c: True)
        monkeypatch.setattr(crh, "run_tool", lambda n, c, t: ([], None))
        crh.print_run(str(tmp_path), lang_filter="py")
        out = capsys.readouterr().out
        assert "✅ 无问题" in out
        assert "⚠️ 无问题发现" not in out


class TestWecomHardening:
    """修复#9/#19：超大请求体在解析前拒绝；空容差回落 300"""

    def test_oversized_body_rejected(self):
        crypto = wecom_callback.WeComCrypto("t", "k" * 43, "corp")
        with pytest.raises(ValueError, match="拒绝"):
            crypto.decrypt_message("sig", "ts", "n", b"<xml>" + b"x" * 130 * 1024)

    def test_empty_tolerance_env_defaults_300(self, monkeypatch):
        monkeypatch.setenv("WECOM_TIMESTAMP_TOLERANCE", "  ")
        now_ts = str(int(datetime.now(timezone.utc).timestamp()))
        wecom_callback._check_timestamp(now_ts)  # 不应抛错
        old_ts = str(int(datetime.now(timezone.utc).timestamp()) - 10 * 86400)
        with pytest.raises(ValueError, match="容差"):
            wecom_callback._check_timestamp(old_ts)

    def test_explicit_zero_still_disables(self, monkeypatch):
        monkeypatch.setenv("WECOM_TIMESTAMP_TOLERANCE", "0")
        wecom_callback._check_timestamp("123")  # 调试用途显式关闭


class TestTranscribePatterns:
    """修复#20：全角冒号讯飞格式、>=100 小时标准时间戳"""

    def test_xunfei_fullwidth_colon(self):
        assert transcribe_helper.XUNFEI_PATTERN.match("张三(00:01:23)：内容")

    def test_long_meeting_hours_standard(self):
        assert transcribe_helper.STD_PATTERN.match("[100:00:00] 张三(原文): 内容")


# ---------------------------------------------------------------- 其他回归

class TestCompletionRateCapped:
    """修复#22：reminders.done 多于 action_items 时完成率不超 100%"""

    def test_done_capped_at_total(self, tmp_path):
        items = tmp_path / "action-items.json"
        items.write_text(json.dumps({"action_items": [
            {"id": 1, "content": "A"}, {"id": 2, "content": "B"}]}),
            encoding="utf-8")
        out = project_dashboard.scan_action_items(items, {"done": 5, "total": 5})
        assert out == {"total": 2, "done": 2}


class TestDirtyListItems:
    """修复#15 附带：reminders/items 混入非 dict 脏元素不崩溃"""

    def test_get_items_filters_non_dict(self):
        data = {"action_items": [{"id": 1}, "垃圾", None, 42]}
        assert export_reports._get_items(data) == [{"id": 1}]
        assert export_reports._get_reminders({"reminders": [1, "x", {"a": 1}]}) == [{"a": 1}]

    def test_dashboard_scan_survives(self, tmp_path):
        f = tmp_path / "reminders.json"
        f.write_text(json.dumps({"reminders": ["脏数据", {"content": "ok", "owner": "甲"}]}),
                     encoding="utf-8")
        out = project_dashboard.scan_reminders(f, datetime.now())
        assert out["total"] == 1
