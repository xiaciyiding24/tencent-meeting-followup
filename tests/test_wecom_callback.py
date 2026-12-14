# -*- coding: utf-8 -*-
"""scripts/wecom_callback.py 单元测试（v1.6.0 安全加固回归）

覆盖：
- 加解密回环：URL 验证 / XML 消息解密 / JSON 消息解密 / 未知格式兜底
- 签名校验失败拒绝、CorpID 不匹配拒绝
- 防重放：超旧 timestamp 拒绝、tolerance=0 关闭、非法 timestamp
- project_id 白名单消毒（路径穿越防护）
- MsgId 去重（内存 + jsonl 双层）
- Flask 回调端到端：落库 / 穿越被消毒 / 重复消息只写一次 / GET 验证

用真实 pycryptodome 构造加密载荷；Flask 测试用 test_client，不起真实服务。
"""
import base64
import hashlib
import json
import os
import struct
import sys
import tempfile
import time
import unittest
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import wecom_callback as wc  # noqa: E402

TOKEN = "test-token"
CORP_ID = "testcorp123"


def _make_key():
    """生成合法的 43 位 EncodingAESKey（32 字节随机密钥）"""
    key_bytes = os.urandom(32)
    encoding_key = base64.b64encode(key_bytes).decode()[:-1]  # 去掉尾部 '='
    return encoding_key, key_bytes


def _encrypt(key_bytes, plain: bytes, corp_id: str) -> bytes:
    """按企微协议加密明文：16字节随机串 + 4字节长度(网络序) + 明文 + CorpID + PKCS#7"""
    body = os.urandom(16) + struct.pack("!I", len(plain)) + plain + corp_id.encode("utf-8")
    pad = 32 - (len(body) % 32)
    body += bytes([pad]) * pad
    from Crypto.Cipher import AES
    cipher = AES.new(key_bytes, AES.MODE_CBC, iv=key_bytes[:16])
    return cipher.encrypt(body)


def _sign(token, timestamp, nonce, enc_msg):
    raw = sorted([token, timestamp, nonce, enc_msg])
    return hashlib.sha1("".join(raw).encode("utf-8")).hexdigest()


class TestCryptoRoundTrip(unittest.TestCase):
    def setUp(self):
        self.encoding_key, self.key_bytes = _make_key()
        self.crypto = wc.WeComCrypto(TOKEN, self.encoding_key, CORP_ID)
        self.ts = str(int(time.time()))

    def test_verify_url_roundtrip(self):
        echo_plain = b"random-echo-string"
        echostr = base64.b64encode(_encrypt(self.key_bytes, echo_plain, CORP_ID)).decode()
        sig = _sign(TOKEN, self.ts, "nonce1", echostr)
        result = self.crypto.verify_url(sig, self.ts, "nonce1", echostr)
        self.assertEqual(result, echo_plain)

    def test_verify_url_bad_signature(self):
        echostr = base64.b64encode(
            _encrypt(self.key_bytes, b"echo", CORP_ID)).decode()
        with self.assertRaises(ValueError):
            self.crypto.verify_url("bad-signature", self.ts, "nonce1", echostr)

    def test_corpid_mismatch_rejected(self):
        other = wc.WeComCrypto(TOKEN, self.encoding_key, "another-corp")
        echostr = base64.b64encode(
            _encrypt(self.key_bytes, b"echo", CORP_ID)).decode()
        sig = _sign(TOKEN, self.ts, "nonce1", echostr)
        with self.assertRaises(ValueError):
            other.verify_url(sig, self.ts, "nonce1", echostr)

    def test_decrypt_xml_message(self):
        plain = ("<xml><ToUserName><![CDATA[corp]]></ToUserName>"
                 "<FromUserName><![CDATA[zhangsan]]></FromUserName>"
                 "<CreateTime>1755000000</CreateTime>"
                 "<MsgType><![CDATA[text]]></MsgType>"
                 "<Content><![CDATA[下周开会]]></Content>"
                 "<MsgId>123456</MsgId><AgentID>1000002</AgentID></xml>")
        enc = base64.b64encode(_encrypt(self.key_bytes, plain.encode("utf-8"), CORP_ID)).decode()
        body = f"<xml><Encrypt><![CDATA[{enc}]]></Encrypt></xml>".encode("utf-8")
        sig = _sign(TOKEN, self.ts, "n2", enc)
        msg = self.crypto.decrypt_message(sig, self.ts, "n2", body)
        self.assertEqual(msg["content"], "下周开会")
        self.assertEqual(msg["fromusername"], "zhangsan")
        self.assertEqual(msg["msgid"], 123456)
        self.assertEqual(msg["createtime"], 1755000000)

    def test_decrypt_json_message(self):
        plain = json.dumps({"project_id": "proj-a", "text": "hi"}, ensure_ascii=False)
        enc = base64.b64encode(_encrypt(self.key_bytes, plain.encode("utf-8"), CORP_ID)).decode()
        body = json.dumps({"encrypt": enc}).encode("utf-8")
        sig = _sign(TOKEN, self.ts, "n3", enc)
        msg = self.crypto.decrypt_message(sig, self.ts, "n3", body)
        self.assertEqual(msg["project_id"], "proj-a")

    def test_decrypt_unknown_format_fallback_raw(self):
        enc = base64.b64encode(_encrypt(self.key_bytes, b"<<<not xml not json>>>", CORP_ID)).decode()
        body = f"<xml><Encrypt>{enc}</Encrypt></xml>".encode("utf-8")
        sig = _sign(TOKEN, self.ts, "n4", enc)
        msg = self.crypto.decrypt_message(sig, self.ts, "n4", body)
        self.assertIn("raw_msg", msg)

    def test_decrypt_bad_post_body(self):
        with self.assertRaises(ValueError):
            self.crypto.decrypt_message("sig", self.ts, "n5", b"\x00\x01not-xml")


class TestReplayProtection(unittest.TestCase):
    def setUp(self):
        self.encoding_key, self.key_bytes = _make_key()
        self.crypto = wc.WeComCrypto(TOKEN, self.encoding_key, CORP_ID)

    def test_stale_timestamp_rejected(self):
        """超过容差（默认 300s）的 timestamp 拒绝"""
        stale = str(int(time.time()) - 10000)
        echostr = base64.b64encode(_encrypt(self.key_bytes, b"echo", CORP_ID)).decode()
        sig = _sign(TOKEN, stale, "n1", echostr)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WECOM_TIMESTAMP_TOLERANCE", None)
            with self.assertRaises(ValueError) as ctx:
                self.crypto.verify_url(sig, stale, "n1", echostr)
        self.assertIn("重放", str(ctx.exception))

    def test_tolerance_zero_disables_check(self):
        stale = str(int(time.time()) - 100000)
        wc._check_timestamp(stale, tolerance=0)  # 不抛异常

    def test_env_tolerance_override(self):
        with mock.patch.dict(os.environ, {"WECOM_TIMESTAMP_TOLERANCE": "0"}):
            wc._check_timestamp(str(int(time.time()) - 100000))

    def test_invalid_timestamp_rejected(self):
        with self.assertRaises(ValueError):
            wc._check_timestamp("not-a-number", tolerance=300)

    def test_fresh_timestamp_passes(self):
        wc._check_timestamp(str(int(time.time())), tolerance=300)

    def test_stale_post_message_rejected(self):
        stale = str(int(time.time()) - 10000)
        enc = base64.b64encode(_encrypt(self.key_bytes, b"{}", CORP_ID)).decode()
        body = f"<xml><Encrypt>{enc}</Encrypt></xml>".encode("utf-8")
        sig = _sign(TOKEN, stale, "n2", enc)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("WECOM_TIMESTAMP_TOLERANCE", None)
            with self.assertRaises(ValueError):
                self.crypto.decrypt_message(sig, stale, "n2", body)


class TestSafeProjectId(unittest.TestCase):
    def test_path_traversal_sanitized(self):
        self.assertEqual(wc._safe_project_id("../../etc/passwd"), "etc_passwd")

    def test_slash_sanitized(self):
        result = wc._safe_project_id("proj/../../x")
        self.assertNotIn("/", result)
        self.assertNotIn(".", result)

    def test_valid_id_unchanged(self):
        self.assertEqual(wc._safe_project_id("abc-tech_123"), "abc-tech_123")

    def test_empty_fallback_default(self):
        self.assertEqual(wc._safe_project_id(""), "default")
        self.assertEqual(wc._safe_project_id(None), "default")
        self.assertEqual(wc._safe_project_id("///"), "default")

    def test_non_ascii_sanitized(self):
        result = wc._safe_project_id("项目A")
        self.assertTrue(result.replace("_", "").isalnum() or result == "default")

    def test_length_capped(self):
        self.assertLessEqual(len(wc._safe_project_id("a" * 500)), 64)


class TestMsgIdDedup(unittest.TestCase):
    def setUp(self):
        wc._SEEN_MSG_IDS.clear()
        self._tmp = tempfile.TemporaryDirectory()
        self.inbox = Path(self._tmp.name) / "wecom-inbox.jsonl"

    def tearDown(self):
        wc._SEEN_MSG_IDS.clear()
        self._tmp.cleanup()

    def test_no_msgid_never_duplicate(self):
        self.assertFalse(wc._is_duplicate(None, self.inbox))
        self.assertFalse(wc._is_duplicate("", self.inbox))

    def test_file_level_dedup(self):
        self.inbox.write_text(
            json.dumps({"msg_id": "m-100", "content": "x"}, ensure_ascii=False) + "\n",
            encoding="utf-8")
        self.assertTrue(wc._is_duplicate("m-100", self.inbox))
        self.assertFalse(wc._is_duplicate("m-101", self.inbox))

    def test_memory_level_dedup(self):
        wc._remember_msg_id("m-200")
        self.assertTrue(wc._is_duplicate("m-200", self.inbox))

    def test_corrupt_lines_ignored(self):
        self.inbox.write_text("not-json\n" + json.dumps({"MsgId": "m-300"}) + "\n",
                              encoding="utf-8")
        self.assertTrue(wc._is_duplicate("m-300", self.inbox))

    def test_missing_file_not_duplicate(self):
        self.assertFalse(wc._is_duplicate("m-400", Path(self._tmp.name) / "nope.jsonl"))


class TestParseXml(unittest.TestCase):
    def test_parse_text_message(self):
        xml = ("<xml><Content><![CDATA[你好]]></Content>"
               "<MsgId>999</MsgId><MsgType><![CDATA[text]]></MsgType></xml>")
        msg = wc._parse_xml(xml)
        self.assertEqual(msg["content"], "你好")
        self.assertEqual(msg["msgid"], 999)
        self.assertEqual(msg["msgtype"], "text")

    def test_parse_no_known_fields(self):
        self.assertIsNone(wc._parse_xml("<xml><Unknown>1</Unknown></xml>"))

    def test_parse_invalid_xml_raises(self):
        with self.assertRaises(ET.ParseError):
            wc._parse_xml("not xml at all")


class TestFlaskApp(unittest.TestCase):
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
        self.app = wc.create_app()
        self.client = self.app.test_client()
        self.ts = str(int(time.time()))

    def tearDown(self):
        self._env_patch.stop()
        wc._SEEN_MSG_IDS.clear()
        self._tmp.cleanup()

    def _post_message(self, plain: str, project_override=None, msg_id=None):
        """构造加密 POST 请求并发送，返回 response"""
        payload = json.loads(plain) if plain.startswith("{") else None
        enc = base64.b64encode(_encrypt(self.key_bytes, plain.encode("utf-8"), CORP_ID)).decode()
        body = f"<xml><Encrypt><![CDATA[{enc}]]></Encrypt></xml>".encode("utf-8")
        sig = _sign(TOKEN, self.ts, "nn", enc)
        return self.client.post(
            f"/wecom/callback?msg_signature={sig}&timestamp={self.ts}&nonce=nn",
            data=body)

    def test_get_verify(self):
        echo_plain = b"echo-123"
        echostr = base64.b64encode(_encrypt(self.key_bytes, echo_plain, CORP_ID)).decode()
        sig = _sign(TOKEN, self.ts, "nv", echostr)
        resp = self.client.get(
            "/wecom/callback?msg_signature=" + sig +
            "&timestamp=" + self.ts + "&nonce=nv" +
            "&echostr=" + urllib.parse.quote(echostr, safe=""))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_data(as_text=True), "echo-123")

    def test_post_json_message_written(self):
        plain = json.dumps({"project_id": "proj-a", "text": "hi"})
        resp = self._post_message(plain)
        self.assertEqual(resp.get_data(as_text=True), "OK")
        inbox = self.meetings / "proj-a" / "wecom-inbox.jsonl"
        self.assertTrue(inbox.is_file())
        entry = json.loads(inbox.read_text(encoding="utf-8").strip())
        self.assertEqual(entry["text"], "hi")

    def test_post_traversal_sanitized(self):
        """v1.6 安全：project_id 含 ../ 被消毒，不逃出 meetings 目录"""
        plain = json.dumps({"project_id": "../../evil", "text": "hack"})
        self._post_message(plain)
        evil_inbox = self.meetings / "evil" / "wecom-inbox.jsonl"
        self.assertTrue(evil_inbox.is_file())
        # 不允许出现在 meetings 目录之外
        self.assertFalse((self.meetings.parent / "evil").exists())
        self.assertFalse((Path(self._tmp.name) / "evil").exists())

    def test_post_duplicate_msgid_written_once(self):
        """v1.6 安全：相同 msg_id 重推只落库一次"""
        plain = json.dumps({"project_id": "proj-dup", "msg_id": "m-999", "text": "x"})
        self._post_message(plain)
        self._post_message(plain)
        inbox = self.meetings / "proj-dup" / "wecom-inbox.jsonl"
        lines = [l for l in inbox.read_text(encoding="utf-8").split("\n") if l.strip()]
        self.assertEqual(len(lines), 1)

    def test_post_xml_message_parsed_fields(self):
        """v1.6 新增：XML 消息解析出 content/msgid 字段并按项目落库"""
        plain = ("<xml><Content><![CDATA[甲方新需求]]></Content>"
                 "<MsgId>555</MsgId><MsgType><![CDATA[text]]></MsgType></xml>")
        self._post_message(plain)
        inbox = self.meetings / "default" / "wecom-inbox.jsonl"
        self.assertTrue(inbox.is_file())
        entry = json.loads(inbox.read_text(encoding="utf-8").strip())
        self.assertEqual(entry["content"], "甲方新需求")
        self.assertEqual(entry["msgid"], 555)

    def test_health(self):
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()["crypto_ready"])


class TestFlaskAppNoCredentials(unittest.TestCase):
    def test_crypto_none_when_env_missing(self):
        env_remove = {k: "" for k in ("WECOM_TOKEN", "WECOM_ENCODING_KEY", "WECOM_CORP_ID")}
        with mock.patch.dict(os.environ, env_remove, clear=False):
            for k in env_remove:
                os.environ.pop(k, None)
            self.assertIsNone(wc._init_crypto())


if __name__ == "__main__":
    unittest.main()
