# -*- coding: utf-8 -*-
"""scripts/setup_check.py 单元测试（v1.6.0 回归）

覆盖：
- 四项凭证检测的 ok/missing 分支（monkeypatch 环境变量）
- check_py_deps 含 reportlab（v1.6 修复）
- 能力矩阵六阶段组合（仅缺 reportlab 时 Phase 4 走 PDF 降级文案）
- --json 输出结构合法
"""
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import setup_check as sc  # noqa: E402

WECOM_KEYS = ["WECOM_CORP_ID", "WECOM_AGENT_ID", "WECOM_SECRET"]
TENCENT_KEYS = ["TENCENTCLOUD_SECRETID", "TENCENTCLOUD_SECRETKEY"]
EMAIL_KEYS = ["EMAIL_IMAP_HOST", "EMAIL_SMTP_HOST", "EMAIL_USER", "EMAIL_PASSWORD"]


def _ok_status(kind):
    return {"status": kind, "missing": []}


def _py(deps_ready=True, missing=None):
    return {
        "status": "PY_DEPS_READY" if deps_ready else "PY_DEPS_MISSING",
        "missing": missing or [],
        "install_cmd": None if deps_ready else "pip install x",
    }


class TestEnvChecks(unittest.TestCase):
    def test_wecom_ok_when_all_keys_set(self):
        env = {k: "v" for k in WECOM_KEYS}
        with mock.patch.dict("os.environ", env, clear=False):
            self.assertEqual(sc.check_wecom()["status"], "WECOM_AUTH_OK")

    def test_wecom_missing_lists_absent_keys(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            r = sc.check_wecom()
            self.assertEqual(r["status"], "WECOM_AUTH_NEEDED")
            self.assertEqual(r["missing"], WECOM_KEYS)
            self.assertIn("work.weixin.qq.com", r["guide"])

    def test_tencent_ok_and_appid_flag(self):
        env = {k: "v" for k in TENCENT_KEYS + ["TENCENT_ASR_APPID"]}
        with mock.patch.dict("os.environ", env, clear=False):
            r = sc.check_tencent_cloud()
            self.assertEqual(r["status"], "TENCENT_AUTH_OK")
            self.assertTrue(r["asr_appid"])

    def test_tencent_missing(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            r = sc.check_tencent_cloud()
            self.assertEqual(r["status"], "TENCENT_AUTH_NEEDED")
            self.assertEqual(r["missing"], TENCENT_KEYS)
            self.assertFalse(r["asr_appid"])

    def test_email_ok_and_missing(self):
        with mock.patch.dict("os.environ", {k: "v" for k in EMAIL_KEYS}, clear=True):
            self.assertEqual(sc.check_email()["status"], "EMAIL_AUTH_OK")
        with mock.patch.dict("os.environ", {}, clear=True):
            r = sc.check_email()
            self.assertEqual(r["status"], "EMAIL_AUTH_NEEDED")
            self.assertIn("授权码", r["guide"])

    def test_py_deps_reports_missing_packages(self):
        """check_py_deps 的 missing 列表应为 pip 包名且含安装命令"""
        r = sc.check_py_deps()
        self.assertIn(r["status"], ("PY_DEPS_READY", "PY_DEPS_MISSING"))
        if r["missing"]:
            self.assertIn("pip install", r["install_cmd"])

    def test_py_deps_watchlist_includes_reportlab(self):
        """v1.6 修复：检测清单必须覆盖 PDF 导出依赖 reportlab"""
        # 用真实检测结果的 missing 全集反推：无论缺失与否，
        # 只要某包在清单内，缺失时 install_cmd 应能列出它
        with mock.patch("builtins.__import__", side_effect=ImportError):
            r = sc.check_py_deps()
        self.assertIn("reportlab", r["missing"])
        self.assertIn("reportlab", r["install_cmd"])


class TestCapabilityMatrix(unittest.TestCase):
    def _matrix(self, py, wecom_ok=True, tencent_ok=True, email_ok=True, asr_appid=True):
        wecom = _ok_status("WECOM_AUTH_OK") if wecom_ok else {
            "status": "WECOM_AUTH_NEEDED", "missing": WECOM_KEYS}
        tencent = {"status": "TENCENT_AUTH_OK" if tencent_ok else "TENCENT_AUTH_NEEDED",
                   "missing": [] if tencent_ok else TENCENT_KEYS, "asr_appid": asr_appid}
        email = _ok_status("EMAIL_AUTH_OK") if email_ok else {
            "status": "EMAIL_AUTH_NEEDED", "missing": EMAIL_KEYS}
        return dict((n, p) for n, _, p in sc.build_capability_matrix(py, wecom, tencent, email))

    def test_all_ready_main_paths(self):
        m = self._matrix(_py())
        for name, path in m.items():
            self.assertIn("主路径", path, f"{name} 应走主路径: {path}")

    def test_phase4_reportlab_only_missing_degrades_pdf(self):
        """v1.6 修复：仅缺 reportlab 时 Phase 4 文案提示 PDF 不可用"""
        m = self._matrix(_py(deps_ready=False, missing=["reportlab"]))
        self.assertIn("PDF", m["Phase 4 会后纪要"])
        self.assertIn("reportlab", m["Phase 4 会后纪要"])
        # Word/PPT/Excel 仍正常
        self.assertIn("Word/PPT/Excel", m["Phase 4 会后纪要"])

    def test_phase4_all_export_libs_missing_text_only(self):
        """v1.7：四类导出库全缺才判'仅纯文本'"""
        m = self._matrix(_py(deps_ready=False, missing=[
            "python-docx", "python-pptx", "openpyxl", "reportlab"]))
        self.assertIn("仅纯文本", m["Phase 4 会后纪要"])

    def test_phase4_partial_missing_keeps_other_formats(self):
        """v1.7：缺 python-docx+reportlab 时 Word/PDF 不可用，但 PPT/Excel 仍走主路径，
        不再被全量依赖门控误报为'仅纯文本'"""
        m = self._matrix(_py(deps_ready=False, missing=["python-docx", "reportlab"]))
        path = m["Phase 4 会后纪要"]
        self.assertIn("主路径", path)
        self.assertIn("PPT/Excel", path)
        self.assertIn("不可用", path)
        self.assertNotIn("仅纯文本", path)

    def test_phase3_not_gated_by_python_deps(self):
        """v1.7：Phase 3 只看腾讯云凭证，缺无关依赖包（如 openpyxl）不误报降级"""
        m = self._matrix(_py(deps_ready=False, missing=["openpyxl"]),
                         tencent_ok=True)
        self.assertIn("主路径", m["Phase 3 实时转录"])

    def test_no_channel_phase12_degrade(self):
        m = self._matrix(_py(), wecom_ok=False, email_ok=False)
        self.assertIn("降级", m["Phase 1 会前采集"])
        self.assertIn("降级", m["Phase 2 会议通知"])

    def test_no_tencent_phase3_post_mode_only(self):
        m = self._matrix(_py(), tencent_ok=False)
        self.assertIn("手动上传 transcript", m["Phase 3 实时转录"])

    def test_tencent_without_appid_post_mode(self):
        m = self._matrix(_py(), asr_appid=False)
        self.assertIn("仅事后模式", m["Phase 3 实时转录"])

    def test_phase5_needs_icalendar(self):
        m = self._matrix(_py(deps_ready=False, missing=["icalendar"]))
        self.assertIn("降级", m["Phase 5 跟进日历"])


class TestOutputs(unittest.TestCase):
    def test_json_output_structure(self):
        py = _py()
        wecom = _ok_status("WECOM_AUTH_OK")
        tencent = {"status": "TENCENT_AUTH_OK", "missing": [], "asr_appid": True}
        email = _ok_status("EMAIL_AUTH_OK")
        buf = io.StringIO()
        with redirect_stdout(buf):
            sc.print_json(py, wecom, tencent, email)
        data = json.loads(buf.getvalue())
        for key in ("python_deps", "wecom", "tencent_cloud", "email", "phases", "summary"):
            self.assertIn(key, data)
        self.assertEqual(len(data["phases"]), 6)
        self.assertIn("6/6", data["summary"])

    def test_human_output_lists_reportlab(self):
        """v1.6 修复：就绪清单包含 reportlab"""
        py = _py()
        wecom = _ok_status("WECOM_AUTH_OK")
        tencent = {"status": "TENCENT_AUTH_OK", "missing": [], "asr_appid": True}
        email = _ok_status("EMAIL_AUTH_OK")
        buf = io.StringIO()
        with redirect_stdout(buf):
            sc.print_human(py, wecom, tencent, email)
        out = buf.getvalue()
        self.assertIn("reportlab", out)
        self.assertIn("6/6", out)

    def test_human_output_missing_guide(self):
        py = {"status": "PY_DEPS_MISSING", "missing": ["reportlab"],
              "install_cmd": "pip install reportlab"}
        wecom = {"status": "WECOM_AUTH_NEEDED", "missing": WECOM_KEYS,
                 "guide": "前往 work.weixin.qq.com"}
        tencent = {"status": "TENCENT_AUTH_NEEDED", "missing": TENCENT_KEYS,
                   "asr_appid": False, "guide": "console.cloud.tencent.com"}
        email = {"status": "EMAIL_AUTH_NEEDED", "missing": EMAIL_KEYS, "guide": "设置环境变量"}
        buf = io.StringIO()
        with redirect_stdout(buf):
            sc.print_human(py, wecom, tencent, email)
        out = buf.getvalue()
        self.assertIn("缺失", out)
        self.assertIn("pip install reportlab", out)


if __name__ == "__main__":
    unittest.main()
