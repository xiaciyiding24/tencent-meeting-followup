# -*- coding: utf-8 -*-
"""scripts/transcribe_helper.py 单元测试（v1.6.0 回归）

覆盖：
- format：标准格式透传 / 通用格式 / 飞书妙记 / 讯飞听见 / MM:SS 补全 / 纯文本
- detect_format 探测链优先级
- validate：空文件 / 缺时间戳 / 缺说话人 / 时长估算 / 正常
- 全部用例写 tempfile 临时目录，不污染真实目录。
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import transcribe_helper as th  # noqa: E402


def _tmpfile(content):
    fd, path = tempfile.mkstemp(suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(content)
    return path


class TestNormTs(unittest.TestCase):
    def test_mmss_prefixed(self):
        self.assertEqual(th._norm_ts("1:23"), "00:01:23")

    def test_full_zero_padded(self):
        self.assertEqual(th._norm_ts("1:2:3"), "01:02:03")

    def test_already_standard(self):
        self.assertEqual(th._norm_ts("00:01:23"), "00:01:23")


class TestDetectFormat(unittest.TestCase):
    def test_standard(self):
        lines = ["[00:00:01] 张三(原文): 你好", "[00:00:02] 李四(原文): 你好"]
        self.assertEqual(th.detect_format(lines), "standard")

    def test_feishu(self):
        lines = ["张三 00:01:23", "我们下周交付初稿", "李四 00:02:00", "好的"]
        self.assertEqual(th.detect_format(lines), "feishu")

    def test_xunfei(self):
        lines = ["张三(00:01:23): 你好", "李四(00:02:00): 嗯"]
        self.assertEqual(th.detect_format(lines), "xunfei")

    def test_generic(self):
        lines = ["00:01:23 张三 讨论交付时间", "00:02:00 李四 同意"]
        self.assertEqual(th.detect_format(lines), "generic")

    def test_empty(self):
        self.assertEqual(th.detect_format([]), "generic")
        self.assertEqual(th.detect_format(["", "  "]), "generic")


class TestFormatTranscript(unittest.TestCase):
    def setUp(self):
        self._files = []

    def tearDown(self):
        for p in self._files:
            try:
                os.unlink(p)
            except OSError:
                pass

    def _fmt(self, content, output=False):
        src = _tmpfile(content)
        self._files.append(src)
        if output:
            dst = src + ".out"
            self._files.append(dst)
            th.format_transcript(src, dst)
            return Path(dst).read_text(encoding="utf-8")
        return th.format_transcript(src)

    def test_standard_passthrough(self):
        raw = "[00:00:01] 张三(原文): 你好\n[00:00:05] 李四(译文): hello"
        self.assertEqual(self._fmt(raw), raw)

    def test_generic_format(self):
        out = self._fmt("00:01:23 张三 讨论交付时间\n补充一点细节")
        lines = out.split("\n")
        self.assertEqual(lines[0], "[00:01:23] 张三(原文): 讨论交付时间")
        # 无时间戳行继承上一行时间戳
        self.assertEqual(lines[1], "[00:01:23] 发言者(原文): 补充一点细节")

    def test_generic_mmss_normalized(self):
        """MM:SS 时间戳补全为 HH:MM:SS（v1.6 死代码分支重构验证）"""
        out = self._fmt("1:23 张三 内容")
        self.assertTrue(out.startswith("[00:01:23] 张三(原文): 内容"))

    def test_feishu_format(self):
        raw = "会议记录\n张三 00:01:23\n我们下周交付初稿\n李四 00:02:00\n好的\n没问题"
        out = self._fmt(raw)
        lines = out.split("\n")
        # 无说话人上下文的首行按发言者处理
        self.assertEqual(lines[0], "[00:00:00] 发言者(原文): 会议记录")
        self.assertEqual(lines[1], "[00:01:23] 张三(原文): 我们下周交付初稿")
        self.assertEqual(lines[2], "[00:02:00] 李四(原文): 好的")
        # 后续行继承最近说话人与时间戳
        self.assertEqual(lines[3], "[00:02:00] 李四(原文): 没问题")

    def test_xunfei_format(self):
        raw = "张三(00:01:23): 你好\n李四(1:02:00): 嗯，同意"
        out = self._fmt(raw)
        lines = out.split("\n")
        self.assertEqual(lines[0], "[00:01:23] 张三(原文): 你好")
        self.assertEqual(lines[1], "[01:02:00] 李四(原文): 嗯，同意")

    def test_output_file_written(self):
        out = self._fmt("00:00:01 张三 内容", output=True)
        self.assertIn("[00:00:01] 张三(原文): 内容", out)

    def test_empty_input(self):
        self.assertEqual(self._fmt(""), "")


class TestValidateTranscript(unittest.TestCase):
    def setUp(self):
        self._files = []

    def tearDown(self):
        for p in self._files:
            try:
                os.unlink(p)
            except OSError:
                pass

    def _validate(self, content):
        src = _tmpfile(content)
        self._files.append(src)
        return th.validate_transcript(src)

    def test_empty_file(self):
        issues = self._validate("")
        self.assertTrue(any("为空" in i for i in issues))

    def test_valid_transcript(self):
        issues = self._validate("[00:00:01] 张三(原文): 你好\n[00:01:00] 李四(原文): 嗯")
        # 无警告/错误类问题，仅时长信息
        self.assertFalse(any("⚠️" in i or "❌" in i for i in issues))
        self.assertTrue(any("1 分" in i for i in issues))

    def test_missing_timestamps(self):
        content = "\n".join(["无时间戳的行"] * 10)
        issues = self._validate(content)
        self.assertTrue(any("时间戳" in i for i in issues))

    def test_missing_speakers(self):
        content = "\n".join(f"[00:00:{i:02d}] 无说话人标签" for i in range(10))
        issues = self._validate(content)
        self.assertTrue(any("说话人" in i for i in issues))

    def test_duration_estimate(self):
        issues = self._validate("[01:02:30] 张三(原文): 内容")
        self.assertTrue(any("62 分 30 秒" in i for i in issues))


class TestEnvCheck(unittest.TestCase):
    def test_check_env_structure(self):
        r = th.check_transcription_env()
        for key in ("tencent_cloud", "realtime_asr", "audio_capture",
                    "websockets", "summary"):
            self.assertIn(key, r)
        self.assertIn("can_realtime", r["summary"])
        self.assertIn("can_post", r["summary"])
        self.assertTrue(r["summary"]["recommendation"])


if __name__ == "__main__":
    unittest.main()
