# -*- coding: utf-8 -*-
"""v1.6.1 bug 修复与优化升级回归测试

覆盖：
1. check_reminders.py
   - 超期通知发送失败不写 escalated_at，下次运行自动重试（修复永不重试）
   - try_parse_dt 宽容解析：纯日期/非法格式/非字符串
   - 单条提醒坏时间格式隔离，不影响同项目其他提醒
   - --project 仅扫描指定项目
   - --now 非法格式退出码 2
2. wecom_callback.py
   - _extract_msg_id 兼容 msg_id/MsgId/msgid 三键名（修复 XML 去重失效）
   - XML 消息 MsgId 端到端去重（POST 重推只落库一次）
3. export_reports.py
   - _summary_stats 缺 status 字段按 open 计数（修复统计漏计）
   - 项目名含点号时输出路径不再被误截断
   - review PDF 独立渲染（修复审核内容丢失）
4. setup_check.py
   - flask/pycryptodome 归入可选依赖，不计入 missing
5. market_monitor.py
   - --save-watchlist 未配 --watchlist 时用默认路径保存

全部用例使用 tempfile / fake 注入，不依赖网络，不污染真实 meetings/。
"""
import base64
import hashlib
import io
import json
import os
import struct
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import check_reminders as cr  # noqa: E402
import wecom_callback as wc  # noqa: E402
import export_reports as er  # noqa: E402
import setup_check as sc  # noqa: E402
import market_monitor as mm  # noqa: E402


NOW = datetime.fromisoformat("2026-07-25T09:00:00")


def _write_project(root: Path, proj: str, reminders: list):
    pdir = root / proj
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "reminders.json").write_text(
        json.dumps({"reminders": reminders, "updated_at": "2026-07-01T00:00:00"},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    return pdir / "reminders.json"


def _read(rfile: Path):
    return json.loads(rfile.read_text(encoding="utf-8"))


def _quiet(msg):
    pass


# ================================================================ 1. check_reminders

class TestOverdueEscalateRetry(unittest.TestCase):
    """修复：超期通知发送失败仍写 escalated_at，导致永远不会重试"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.rf = _write_project(self.root, "p1", [{
            "content": "后端API", "due": "2026-07-20T18:00:00", "owner": "张三",
            "remind_at": [], "fired": [], "status": "open",
            "escalate_to": {"email": "boss@x.com"}}])

    def tearDown(self):
        self._tmp.cleanup()

    def test_escalate_send_fail_not_recorded(self):
        """发送失败 -> 不写 escalated_at"""
        with mock.patch.object(cr, "send_email", return_value=(False, "SMTP down")):
            cr.check_project(self.rf, NOW, False, _quiet)
        r = _read(self.rf)["reminders"][0]
        self.assertEqual(r["status"], "overdue")  # 状态仍翻转
        self.assertNotIn("escalated_at", r)       # 但去重标记不写

    def test_escalate_retry_next_run(self):
        """失败后第二次运行成功 -> 重试发送并记录"""
        with mock.patch.object(cr, "send_email", return_value=(False, "SMTP down")) as m1:
            cr.check_project(self.rf, NOW, False, _quiet)
        with mock.patch.object(cr, "send_email", return_value=(True, None)) as m2:
            cr.check_project(self.rf, NOW, False, _quiet)
        self.assertEqual(m1.call_count, 1)
        self.assertEqual(m2.call_count, 1)  # 重试成功
        self.assertIn("escalated_at", _read(self.rf)["reminders"][0])

    def test_escalate_success_no_repeat(self):
        """成功后第三次运行不再发送（去重语义保持）"""
        with mock.patch.object(cr, "send_email", return_value=(True, None)) as m:
            cr.check_project(self.rf, NOW, False, _quiet)
            cr.check_project(self.rf, NOW, False, _quiet)
        self.assertEqual(m.call_count, 1)


class TestLenientTimeParsing(unittest.TestCase):
    """修复：坏时间格式使整个项目全部提醒被跳过"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_try_parse_dt_variants(self):
        self.assertEqual(cr.try_parse_dt("2026-07-25"),
                         datetime(2026, 7, 25, 0, 0, 0))
        self.assertEqual(cr.try_parse_dt(" 2026-07-25T10:00:00 "),
                         datetime(2026, 7, 25, 10, 0, 0))
        self.assertIsNone(cr.try_parse_dt("not-a-date"))
        self.assertIsNone(cr.try_parse_dt(None))
        self.assertIsNone(cr.try_parse_dt(20260725))

    def test_bad_remind_at_isolated(self):
        """坏 remind_at 只跳过该条，其余照常触发"""
        rf = _write_project(self.root, "p1", [{
            "content": "A", "due": "2026-08-30T18:00:00", "owner": "李四",
            "email": "a@x.com", "remind_at": ["garbage", "2026-07-24T09:00:00"],
            "fired": [], "status": "open"}])
        with mock.patch.object(cr, "send_email", return_value=(True, None)):
            n = cr.check_project(rf, NOW, False, _quiet)
        self.assertEqual(n, 1)  # 合法那条仍触发

    def test_bad_due_isolated_others_checked(self):
        """坏 due 提醒不参与超期判定，但同项目其他提醒照常"""
        rf = _write_project(self.root, "p1", [
            {"content": "坏日期", "due": "待定", "owner": "甲",
             "remind_at": [], "fired": [], "status": "open"},
            {"content": "正常超期", "due": "2026-07-20T18:00:00", "owner": "乙",
             "remind_at": [], "fired": [], "status": "open"}])
        cr.check_project(rf, NOW, False, _quiet)
        data = _read(rf)["reminders"]
        self.assertEqual(data[0]["status"], "open")      # 坏日期不误判
        self.assertEqual(data[1]["status"], "overdue")   # 正常判定不受影响

    def test_date_only_due_overdue(self):
        """纯日期 due（无时分秒）可正常参与超期判定"""
        rf = _write_project(self.root, "p1", [{
            "content": "纯日期", "due": "2026-07-20", "owner": "丙",
            "remind_at": [], "fired": [], "status": "open"}])
        cr.check_project(rf, NOW, False, _quiet)
        self.assertEqual(_read(rf)["reminders"][0]["status"], "overdue")


class TestProjectFilterAndBadNow(unittest.TestCase):
    """新增 --project 过滤；--now 非法格式退出码 2"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        for proj in ("p1", "p2"):
            _write_project(self.root, proj, [{
                "content": f"{proj}-任务", "due": "2026-08-30T18:00:00",
                "owner": "李四", "email": "a@x.com",
                "remind_at": ["2026-07-24T09:00:00"],
                "fired": [], "status": "open"}])

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, extra):
        argv = ["check_reminders.py", "--meetings-dir", str(self.root),
                "--now", "2026-07-25T09:00:00", "--json"] + extra
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", argv), redirect_stdout(buf):
            rc = cr.main()
        return rc, buf.getvalue()

    def test_project_filter_only_scans_named(self):
        with mock.patch.object(cr, "send_email", return_value=(True, None)):
            rc, out = self._run(["--project", "p1"])
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(payload["fired_total"], 1)
        self.assertEqual({e["project"] for e in payload["events"]}, {"p1"})

    def test_project_filter_multi(self):
        with mock.patch.object(cr, "send_email", return_value=(True, None)):
            rc, out = self._run(["--project", "p1,p2"])
        self.assertEqual(json.loads(out)["fired_total"], 2)

    def test_project_filter_nonexistent(self):
        rc, out = self._run(["--project", "no-such"])
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(payload["fired_total"], 0)
        self.assertEqual(len(payload["errors"]), 1)

    def test_bad_now_exits_2(self):
        argv = ["check_reminders.py", "--meetings-dir", str(self.root),
                "--now", "昨天上午"]
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", argv), redirect_stdout(buf):
            rc = cr.main()
        self.assertEqual(rc, 2)


# ================================================================ 2. wecom_callback

TOKEN = "test-token"
CORP_ID = "testcorp123"


def _make_key():
    key_bytes = os.urandom(32)
    return base64.b64encode(key_bytes).decode()[:-1], key_bytes


def _encrypt(key_bytes, plain: bytes, corp_id: str) -> bytes:
    body = os.urandom(16) + struct.pack("!I", len(plain)) + plain + corp_id.encode("utf-8")
    pad = 32 - (len(body) % 32)
    body += bytes([pad]) * pad
    from Crypto.Cipher import AES
    cipher = AES.new(key_bytes, AES.MODE_CBC, iv=key_bytes[:16])
    return cipher.encrypt(body)


def _sign(token, timestamp, nonce, enc_msg):
    raw = sorted([token, timestamp, nonce, enc_msg])
    return hashlib.sha1("".join(raw).encode("utf-8")).hexdigest()


class TestMsgIdExtraction(unittest.TestCase):
    """修复：XML 消息键为 msgid，去重只查 msg_id/MsgId 导致失效"""

    def test_three_key_variants(self):
        self.assertEqual(wc._extract_msg_id({"msg_id": "a"}), "a")
        self.assertEqual(wc._extract_msg_id({"MsgId": "b"}), "b")
        self.assertEqual(wc._extract_msg_id({"msgid": "c"}), "c")
        self.assertIsNone(wc._extract_msg_id({"content": "x"}))
        self.assertIsNone(wc._extract_msg_id(None))

    def test_jsonl_dedup_with_msgid_key(self):
        """已落库的 XML 消息（msgid 键）重推时能被识别"""
        with tempfile.TemporaryDirectory() as tmp:
            inbox = Path(tmp) / "wecom-inbox.jsonl"
            inbox.write_text(json.dumps({"msgid": 555, "content": "x"}) + "\n",
                             encoding="utf-8")
            self.assertTrue(wc._is_duplicate(555, inbox))
            self.assertTrue(wc._is_duplicate("555", inbox))
            self.assertFalse(wc._is_duplicate(556, inbox))


class TestXmlMsgIdDedupE2E(unittest.TestCase):
    """端到端：XML 消息重推只落库一次（修复前会写两次）"""

    def setUp(self):
        wc._SEEN_MSG_IDS.clear()
        self._tmp = tempfile.TemporaryDirectory()
        self.meetings = Path(self._tmp.name) / "meetings"
        self.encoding_key, self.key_bytes = _make_key()
        env = {
            "WECOM_TOKEN": TOKEN,
            "WECOM_ENCODING_KEY": self.encoding_key,
            "WECOM_CORP_ID": CORP_ID,
            "MEETINGS_DIR": str(self.meetings),
        }
        self._env_patch = mock.patch.dict(os.environ, env, clear=False)
        self._env_patch.start()
        self.client = wc.create_app().test_client()
        self.ts = str(int(time.time()))

    def tearDown(self):
        self._env_patch.stop()
        wc._SEEN_MSG_IDS.clear()
        self._tmp.cleanup()

    def _post_xml(self, xml_plain):
        enc = base64.b64encode(
            _encrypt(self.key_bytes, xml_plain.encode("utf-8"), CORP_ID)).decode()
        body = f"<xml><Encrypt><![CDATA[{enc}]]></Encrypt></xml>".encode("utf-8")
        sig = _sign(TOKEN, self.ts, "nn", enc)
        return self.client.post(
            f"/wecom/callback?msg_signature={sig}&timestamp={self.ts}&nonce=nn",
            data=body)

    def test_xml_duplicate_written_once(self):
        plain = ("<xml><Content><![CDATA[甲方消息]]></Content>"
                 "<MsgId>777</MsgId><MsgType><![CDATA[text]]></MsgType></xml>")
        self._post_xml(plain)
        self._post_xml(plain)
        inbox = self.meetings / "default" / "wecom-inbox.jsonl"
        lines = [l for l in inbox.read_text(encoding="utf-8").split("\n") if l.strip()]
        self.assertEqual(len(lines), 1)


class TestPkcs7PaddingGuard(unittest.TestCase):
    """新增：非法 PKCS#7 填充抛 ValueError 而非静默切片"""

    def test_illegal_padding_raises(self):
        encoding_key, key_bytes = _make_key()
        crypto = wc.WeComCrypto(TOKEN, encoding_key, CORP_ID)
        # 构造尾字节为 0 的密文（解密后最后一字节即填充字节，0 非法）
        from Crypto.Cipher import AES
        cipher = AES.new(key_bytes, AES.MODE_CBC, iv=key_bytes[:16])
        body = bytes(64)  # 全零 -> 解密后 pad=0
        with self.assertRaises(ValueError):
            crypto._decrypt(cipher.encrypt(body))


# ================================================================ 3. export_reports

class TestSummaryStatsMissingStatus(unittest.TestCase):
    """修复：缺 status 字段的 reminder 漏计，统计总数对不上"""

    def test_missing_status_counts_open(self):
        stats = er._summary_stats([
            {"content": "a"},                       # 缺 status -> open
            {"content": "b", "status": "done"},
            {"content": "c", "status": "overdue"},
        ])
        self.assertEqual(stats["项目数"], 3)
        self.assertEqual(stats["进行中"], 1)
        self.assertEqual(stats["已完成"], 1)
        self.assertEqual(stats["已逾期"], 1)

    def test_status_of_helper(self):
        self.assertEqual(er._status_of({}), "open")
        self.assertEqual(er._status_of({"status": None}), "open")
        self.assertEqual(er._status_of({"status": "done"}), "done")


class TestBasePathDotName(unittest.TestCase):
    """修复：项目名/路径含点号时输出前缀被误截断"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        # 项目目录名含点号（触发旧逻辑的 rsplit 误截断）
        self.pdir = Path(self._tmp.name) / "proj.v2"
        self.pdir.mkdir()
        (self.pdir / "action-items.json").write_text(json.dumps(
            {"action_items": [{"id": 1, "content": "任务A", "owner": "张三",
                               "due": "2026-07-25", "criteria": "完成"}]},
            ensure_ascii=False), encoding="utf-8")
        (self.pdir / "minutes.txt").write_text("# 纪要正文", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_dotted_project_name_not_truncated(self):
        argv = ["export_reports.py", str(self.pdir),
                "--type", "minutes", "--format", "docx"]
        with mock.patch.object(sys, "argv", argv):
            rc = er.main()
        self.assertEqual(rc, 0)
        out = self.pdir / "exports" / "proj.v2_报告_会议纪要.docx"
        self.assertTrue(out.is_file(),
                        f"期望文件 {out}，实际 exports 内容: "
                        f"{list((self.pdir / 'exports').glob('*')) if (self.pdir / 'exports').exists() else '无'}")

    def test_output_with_known_ext_stripped(self):
        """--output 带已知扩展名仍被剔除（保留旧行为）"""
        out_base = Path(self._tmp.name) / "custom" / "rep.docx"
        argv = ["export_reports.py", str(self.pdir),
                "--type", "minutes", "--format", "docx",
                "--output", str(out_base)]
        with mock.patch.object(sys, "argv", argv):
            rc = er.main()
        self.assertEqual(rc, 0)
        self.assertTrue((Path(self._tmp.name) / "custom" / "rep_会议纪要.docx").is_file())


class TestReviewPdfIndependent(unittest.TestCase):
    """修复：review PDF 此前复用纪要模板，审核内容完全丢失"""

    def test_review_pdf_contains_sections(self):
        try:
            import reportlab  # noqa: F401
        except ImportError:
            self.skipTest("reportlab 未安装")
        data = {
            "review": {
                "summary": "整体合格，两处需修改",
                "score": "B",
                "sections": [
                    {"title": "错别字检查", "score": 85,
                     "findings": ["第 3 段『的得地』误用"],
                     "suggestions": ["统一校对"]},
                ],
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "review.pdf"
            r = er.export_review_to_pdf(data, out, "proj-x")
            self.assertNotIn("error", r)
            self.assertEqual(r["type"], "review")
            self.assertTrue(Path(r["file"]).is_file())
            self.assertGreater(Path(r["file"]).stat().st_size, 500)

    def test_review_pdf_no_data(self):
        try:
            import reportlab  # noqa: F401
        except ImportError:
            self.skipTest("reportlab 未安装")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "empty.pdf"
            r = er.export_review_to_pdf({}, out, "proj-x")
            self.assertNotIn("error", r)
            self.assertTrue(Path(r["file"]).is_file())


# ================================================================ 4. setup_check

class TestOptionalDepsSeparation(unittest.TestCase):
    """修复：企微回调可选依赖误报为必装缺失"""

    def test_flask_pycryptodome_never_in_missing(self):
        result = sc.check_py_deps()
        self.assertNotIn("flask", result["missing"])
        self.assertNotIn("pycryptodome", result["missing"])
        self.assertIn("optional_missing", result)

    def test_core_missing_still_reported(self):
        """核心依赖缺失仍正常报告（mock __import__ 抛 ImportError）"""
        real_import = __builtins__["__import__"] if isinstance(__builtins__, dict) \
            else __builtins__.__import__

        def fake_import(name, *a, **kw):
            if name == "docx":
                raise ImportError("mocked")
            return real_import(name, *a, **kw)

        with mock.patch("builtins.__import__", side_effect=fake_import):
            result = sc.check_py_deps()
        self.assertEqual(result["status"], "PY_DEPS_MISSING")
        self.assertIn("python-docx", result["missing"])


# ================================================================ 5. market_monitor

class TestSaveWatchlistDefaultPath(unittest.TestCase):
    """优化：--save-watchlist 未配 --watchlist 时用默认路径"""

    def test_default_watchlist_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_cwd = os.getcwd()
            os.chdir(tmp)
            try:
                fake_quote = {"code": "600000", "name": "浦发银行", "price": 10.0,
                              "change_pct": 1.0, "volume_ratio": 1.2,
                              "turnover": 0.8, "amount": 1e8}
                with mock.patch.object(mm, "fetch_quote", return_value=fake_quote), \
                     mock.patch.object(mm, "fetch_capital_flow", return_value=None):
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        rc = mm.main(["--watch", "600000", "--save-watchlist"])
                self.assertEqual(rc, 0)
                wl = Path(tmp) / "market-monitor" / "watchlist.json"
                self.assertTrue(wl.is_file())
                data = json.loads(wl.read_text(encoding="utf-8"))
                self.assertEqual(data["codes"], ["600000"])
            finally:
                os.chdir(old_cwd)


if __name__ == "__main__":
    unittest.main()
