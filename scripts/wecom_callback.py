#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
wecom_callback.py — 企业微信回调接收服务（Phase 1 档位 B 配套）

用途：把用户在企微里转发/分享给自建应用的甲方沟通消息，落库到
    ./meetings/<project-id>/wecom-inbox.jsonl
供 Phase 1 会前需求采集读取。

部署前提：
    1. pip install flask pycryptodome
    2. 一台有公网地址的服务器；在企业微信管理后台 -> 自建应用 -> 接收消息，
       配置回调 URL、Token、EncodingAESKey
    3. 首次配置需通过企微的 URL 验证（GET 请求）

环境变量：
    WECOM_TOKEN          — 回调 Token（企微管理后台填写）
    WECOM_ENCODING_KEY   — EncodingAESKey（企微后台生成，43位）
    WECOM_CORP_ID        — 企业 ID
    MEETINGS_DIR         — meetings 目录（默认 ./meetings）
    PORT                 — 监听端口（默认 8080）
    WECOM_TIMESTAMP_TOLERANCE — 防重放时间容差秒数（默认 300，显式设 0 关闭以便本地调试；
                                空值/非法值回落 300）

安全加固（v1.6，v1.7 补强）：
    - project_id 白名单消毒，防路径穿越（非法字符替换，空值回落 default）
    - timestamp 防重放：与当前时间差超容差即拒绝
    - MsgId 去重：企微重推消息不会重复落库（内存 + jsonl 最近 200 条双层判断）
    - 请求体 128KB 上限：超大/空 body 在进入 XML 解析前即拒绝（DoS 面收敛）
    - 回调 URL 支持 ?project=<项目id> 查询参数，把 XML 消息按项目分目录落库

用法：
    python wecom_callback.py                    # 开发模式
    python wecom_callback.py --production       # 生产模式（关闭 Flask debug）
    python wecom_callback.py --test-verify      # 测试 URL 验证逻辑

参考：企业微信开发文档「接收消息与事件」https://developer.work.weixin.qq.com/document/
"""

import base64
import hashlib
import json
import os
import re
import socket
import struct
import sys
import time
from collections import deque
from pathlib import Path

# flask 延迟到 create_app() 内导入:--test-verify 等纯加解密用法不要求安装 flask

# ------------------------------------------------------- 安全工具（v1.6）

_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")
_SEEN_MSG_IDS = deque(maxlen=200)  # 进程内最近 200 条 msg_id，配合文件判重
# 验签前需先解析外层 XML 取 Encrypt（企微协议如此），公网端口必须先限体积，
# 拒绝超大请求体，避免攻击者可控 XML 在进入解密链路前消耗内存/CPU（v1.7）
_MAX_CALLBACK_BYTES = 128 * 1024


def _safe_project_id(raw):
    """消毒 project_id：仅保留白名单字符，防止 ../ 路径穿越。"""
    if not isinstance(raw, str):
        return "default"
    cleaned = _SAFE_ID_RE.sub("_", raw.strip()).strip("_")[:64]
    return cleaned or "default"


def _check_timestamp(timestamp, tolerance=None):
    """防重放：timestamp 与当前时间差超过容差秒数即拒绝。tolerance<=0 关闭校验。

    v1.7 修复：环境变量为空字符串/非法值时回落默认 300，
    不再因 `int("" or 0)` 静默变成 0 而关闭校验（配置失误不应等于关闭防护）。
    """
    if tolerance is None:
        raw = os.environ.get("WECOM_TIMESTAMP_TOLERANCE")
        if raw is None or not raw.strip():
            tolerance = 300
        else:
            try:
                tolerance = int(raw)
            except ValueError:
                tolerance = 300
    if tolerance <= 0:
        return
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        raise ValueError(f"timestamp 非法: {timestamp!r}")
    if abs(time.time() - ts) > tolerance:
        raise ValueError(f"timestamp 超过容差 {tolerance}s，疑似重放攻击")


def _extract_msg_id(msg):
    """从消息 dict 提取 MsgId，兼容 msg_id/MsgId/msgid 三种键名。

    XML 回调解出键为小写 msgid（tag.lower()），若只查 msg_id/MsgId
    会导致企微 XML 消息去重完全失效（v1.6.1 修复）。
    """
    if not isinstance(msg, dict):
        return None
    return msg.get("msg_id") or msg.get("MsgId") or msg.get("msgid")


def _is_duplicate(msg_id, inbox_file):
    """MsgId 去重：先查内存缓存，再查 jsonl 最近 200 条。"""
    if not msg_id:
        return False
    if msg_id in _SEEN_MSG_IDS:
        return True
    if inbox_file.is_file():
        try:
            with open(inbox_file, "r", encoding="utf-8") as f:
                recent = f.readlines()[-200:]
            for line in recent:
                try:
                    entry = json.loads(line)
                except Exception:
                    continue
                seen = _extract_msg_id(entry)
                if seen is not None and str(seen) == str(msg_id):
                    _SEEN_MSG_IDS.append(msg_id)
                    return True
        except OSError:
            pass
    return False


def _remember_msg_id(msg_id):
    if msg_id:
        _SEEN_MSG_IDS.append(msg_id)


def _parse_xml(plain):
    """解析企微 XML 回调明文为 dict；无可识别字段时返回 None。"""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(plain)
    msg = {}
    for tag in ("ToUserName", "FromUserName", "MsgType", "Content"):
        el = root.find(tag)
        if el is not None and el.text:
            msg[tag.lower()] = el.text
    for tag in ("CreateTime", "MsgId", "AgentID"):
        el = root.find(tag)
        if el is not None and el.text:
            try:
                msg[tag.lower()] = int(el.text)
            except ValueError:
                msg[tag.lower()] = el.text
    return msg or None

# ------------------------------------------------------- 企微消息加解密

class WeComCrypto:
    """企业微信消息加解密。实现 URL 验证、消息解密、消息加密。
    参考: https://developer.work.weixin.qq.com/document/path/90968"""

    def __init__(self, token: str, encoding_aes_key: str, corp_id: str):
        self.token = token
        self.aes_key = base64.b64decode(encoding_aes_key + "=")
        self.corp_id = corp_id  # 保持 str：_decrypt 中与解码后的尾部 CorpID 做 str 比较

    # ---------------------------------------------------- 从 echostr 包内解密用于验证
    def verify_url(self, msg_signature: str, timestamp: str, nonce: str,
                   echostr: str) -> bytes:
        """验证 URL 有效性，返回解密后的 echostr（明文）"""
        self._check_signature(msg_signature, timestamp, nonce, echostr)
        _check_timestamp(timestamp)
        raw = base64.b64decode(echostr)
        decrypted = self._decrypt(raw)
        return decrypted

    # ---------------------------------------------------- 解密 POST 消息
    def decrypt_message(self, msg_signature: str, timestamp: str, nonce: str,
                        post_data: bytes) -> dict:
        """解密企业微信 POST 回调消息，返回消息 dict"""
        if not post_data or len(post_data) > _MAX_CALLBACK_BYTES:
            raise ValueError("请求体为空或超过 %dKB，已拒绝" % (_MAX_CALLBACK_BYTES // 1024))
        try:
            enc_xml = self._extract_encrypt(post_data)
        except Exception:
            try:
                enc_json = json.loads(post_data)
                enc_xml = enc_json.get("encrypt", enc_json.get("Encrypt", ""))
            except Exception:
                raise ValueError("无法解析 POST 消息体（非 XML 也非 JSON）")
        self._check_signature(msg_signature, timestamp, nonce, enc_xml)
        _check_timestamp(timestamp)
        raw_bytes = base64.b64decode(enc_xml)
        plain = self._decrypt(raw_bytes).decode("utf-8")
        # 企微回调可能是 XML 或 JSON（基于开放平台 vs 自建应用的回调格式差异）
        try:
            return json.loads(plain)
        except Exception:
            pass
        try:
            parsed = _parse_xml(plain)
            if parsed:
                return parsed
        except Exception:
            pass
        return {"raw_msg": plain}

    # ---------------------------------------------------- 内部私有方法
    def _check_signature(self, msg_signature: str, timestamp: str,
                         nonce: str, enc_msg: str):
        raw = sorted([self.token, timestamp, nonce, enc_msg])
        sha1 = hashlib.sha1("".join(raw).encode("utf-8")).hexdigest()
        if sha1 != msg_signature:
            raise ValueError(f"签名校验失败: expected={sha1[:16]}..., got={msg_signature[:16]}...")

    def _decrypt(self, raw: bytes) -> bytes:
        try:
            from Crypto.Cipher import AES
        except ImportError:
            raise ImportError("请安装 pycryptodome: pip install pycryptodome")
        cipher = AES.new(self.aes_key, AES.MODE_CBC, iv=self.aes_key[:16])
        decrypted = cipher.decrypt(raw)
        # PKCS#7 去除填充（校验合法性，防截断/篡改数据引发切片异常）
        pad = decrypted[-1]
        if not (1 <= pad <= 32):
            raise ValueError(f"PKCS#7 填充非法: pad={pad}")
        decrypted = decrypted[:-pad]
        # 前 16 字节是随机字符串，接着 4 字节是消息长度（网络字节序）
        content = decrypted[16:]
        content_len = socket.ntohl(struct.unpack("I", content[:4])[0])
        result = content[4:4 + content_len]
        # 末尾是 CorpID
        tail_corpid = content[4 + content_len:].decode("utf-8", errors="replace")
        if tail_corpid.rstrip("\x00") != self.corp_id:
            raise ValueError(f"CorpID 不匹配: expected={self.corp_id}, got={tail_corpid}")
        return result

    @staticmethod
    def _extract_encrypt(post_data: bytes) -> str:
        import xml.etree.ElementTree as ET
        root = ET.fromstring(post_data)
        ns = {"ns": "http://www.w3.org/2001/XMLSchema"}
        # 注意:Element 无子元素时布尔值为 False,不能用 `or` 级联,必须显式判 None
        enc = root.find("Encrypt")
        if enc is None:
            enc = root.find("ns:Encrypt", ns)
        if enc is not None and enc.text:
            return enc.text.strip()
        raise ValueError("XML 中未找到 Encrypt 字段")


# ------------------------------------------------------- Flask 服务

def create_app():
    try:
        from flask import Flask, request
    except ImportError:
        raise ImportError("请安装 flask: pip install flask")
    app = Flask(__name__)
    MEETINGS_DIR = os.environ.get("MEETINGS_DIR", "./meetings")
    crypto = _init_crypto()

    @app.route("/wecom/callback", methods=["GET"])
    def verify():
        """企业微信 URL 验证。需通过 msg_signature 校验后返回解密 echostr。"""
        args = request.args
        if not crypto:
            return ("WECOM_TOKEN/WECOM_ENCODING_KEY/WECOM_CORP_ID 未配置。"
                    "请设置环境变量后重启服务。"), 503
        try:
            echostr = crypto.verify_url(
                msg_signature=args.get("msg_signature", ""),
                timestamp=args.get("timestamp", ""),
                nonce=args.get("nonce", ""),
                echostr=args.get("echostr", ""),
            )
            return echostr.decode("utf-8")
        except Exception as e:
            return f"URL 验证失败: {e}", 403

    @app.route("/wecom/callback", methods=["POST"])
    def callback():
        """接收企业微信回调消息。验签+解密后写入 wecom-inbox.jsonl。"""
        args = request.args
        if not crypto:
            return "OK"  # 未配置则静默忽略（不暴露状态）
        try:
            msg = crypto.decrypt_message(
                msg_signature=args.get("msg_signature", ""),
                timestamp=args.get("timestamp", ""),
                nonce=args.get("nonce", ""),
                post_data=request.data,
            )
        except Exception as e:
            app.logger.error("消息解密失败: %s", e)
            return "OK"  # 企微要求返回 success，不重试

        # 项目归属（v1.7）：JSON 消息自带 project_id 优先；
        # 企微 XML 消息本身不带 project_id，可在回调 URL 加 ?project=<项目id> 查询参数
        # 指定归属项目，否则回落 default/ 由 Phase 1 二次分拣
        raw_pid = msg.get("project_id") if isinstance(msg, dict) else None
        raw_pid = raw_pid or args.get("project")
        project_id = _safe_project_id(raw_pid)
        inbox_dir = Path(MEETINGS_DIR, project_id)
        inbox_file = inbox_dir / "wecom-inbox.jsonl"
        msg_id = _extract_msg_id(msg)
        if _is_duplicate(msg_id, inbox_file):
            app.logger.info("重复消息已忽略 msg_id=%s", msg_id)
            return "OK"
        inbox_dir.mkdir(parents=True, exist_ok=True)
        with open(inbox_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(msg, ensure_ascii=False) + "\n")
        _remember_msg_id(msg_id)
        app.logger.info("消息已写入 %s", inbox_file)
        return "OK"

    @app.route("/health")
    def health():
        return {"status": "ok", "crypto_ready": crypto is not None}

    return app


def _init_crypto():
    """从环境变量初始化 WeComCrypto；缺失则返回 None。"""
    token = os.environ.get("WECOM_TOKEN")
    key = os.environ.get("WECOM_ENCODING_KEY")
    corp = os.environ.get("WECOM_CORP_ID")
    if not (token and key and corp):
        return None
    return WeComCrypto(token, key, corp)


# ------------------------------------------------------- 入口

def main():
    import argparse
    ap = argparse.ArgumentParser(description="企业微信回调接收服务")
    ap.add_argument("--production", action="store_true", help="生产模式（关闭 debug）")
    ap.add_argument("--test-verify", action="store_true", help="测试 URL 验证逻辑")
    ap.add_argument("--test-msg-signature", help="测试模式：给定 msg_signature")
    ap.add_argument("--test-timestamp", help="测试模式：给定 timestamp")
    ap.add_argument("--test-nonce", help="测试模式：给定 nonce")
    ap.add_argument("--test-echostr", help="测试模式：给定 echostr")
    args = ap.parse_args()

    if args.test_verify:
        crypto = _init_crypto()
        if not crypto:
            print("环境变量未配置，跳过测试")
            return 1
        try:
            result = crypto.verify_url(
                args.test_msg_signature or "",
                args.test_timestamp or "",
                args.test_nonce or "",
                args.test_echostr or "",
            )
            print(f"✅ URL 验证通过: {result.decode('utf-8')}")
            return 0
        except Exception as e:
            print(f"❌ URL 验证失败: {e}")
            return 1

    app = create_app()
    port = int(os.environ.get("PORT", "8080"))
    app.run(
        host="0.0.0.0",
        port=port,
        debug=not args.production,
    )


if __name__ == "__main__":
    sys.exit(main())
