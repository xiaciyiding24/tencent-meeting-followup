#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
transcribe_helper.py — 腾讯会议转录辅助脚本

不直接调腾讯云 ASR（API 调用由 agent 按 references/tencent-asr-api.md 执行），
而是做转录前的准备工作：环境检测、参数引导、格式标准化。

用法：
    python transcribe_helper.py check                     # 检测转录环境就绪状态
    python transcribe_helper.py format <input.txt>         # 将其他工具的转录文本标准化
    python transcribe_helper.py validate <transcript.txt>  # 验证 transcript 格式
    python transcribe_helper.py --list-formats             # 查看支持的输入格式说明
"""

import os
import re
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def _read_text_smart(path):
    """读文本：utf-8-sig 优先（兼容 BOM 防止首行模式匹配失败），
    失败回落 gbk（Windows 记事本'另存为 ANSI'很常见），最终 replace 兜底。
    统一把 \r\n/\r 归一为 \n（复刻文本模式通用换行行为）。v1.7"""
    raw = Path(path).read_bytes()
    text = None
    for enc in ("utf-8-sig", "gbk"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", "replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def check_transcription_env():
    """检测转录环境"""
    results = {}

    # 1. 腾讯云凭证
    secret_id = os.environ.get("TENCENTCLOUD_SECRETID")
    secret_key = os.environ.get("TENCENTCLOUD_SECRETKEY")
    has_cloud = bool(secret_id and secret_key)
    results["tencent_cloud"] = {
        "ready": has_cloud,
        "detail": "凭证就绪" if has_cloud else "缺少 TENCENTCLOUD_SECRETID/KEY",
    }

    # 2. ASR AppID（实时模式需要）
    has_appid = bool(os.environ.get("TENCENT_ASR_APPID"))
    results["realtime_asr"] = {
        "ready": has_cloud and has_appid,
        "detail": (
            "支持实时转录（WebSocket）" if (has_cloud and has_appid)
            else "仅支持事后转录（FlashRecognition）" if has_cloud
            else "需要腾讯云凭证"
        ),
    }

    # 3. 音频库（实时采集需要）
    try:
        __import__("sounddevice")
        has_sd = True
    except ImportError:
        has_sd = False
    results["audio_capture"] = {
        "ready": has_sd,
        "detail": "sounddevice 就绪" if has_sd else "缺少 sounddevice（pip install sounddevice）；实时采集不可用，请用事后模式",
    }

    # 4. websockets（实时模式需要）
    try:
        __import__("websockets")
        has_ws = True
    except ImportError:
        has_ws = False
    results["websockets"] = {
        "ready": has_ws,
        "detail": "websockets 就绪" if has_ws else "缺少 websockets（pip install websockets）",
    }

    # 综合判断
    can_realtime = has_cloud and has_appid and has_sd and has_ws
    can_post = has_cloud
    results["summary"] = {
        "can_realtime": can_realtime,
        "can_post": can_post,
        "recommendation": (
            "推荐使用实时模式" if can_realtime
            else "推荐使用事后模式（上传录音文件或第三方转写文本）" if can_post
            else "推荐手动上传转录文本（腾讯会议自带转写 / 飞书妙记 / 讯飞听见导出）"
        ),
    }

    return results


# ------------------------------------------------------- 格式探测与解析器

_TS = r"\d{1,2}:\d{2}(?::\d{2})?"

# 格式1: [00:01:23] 张三(原文): xxx  （已是标准格式，直接透传）
# 小时位 \d{2,}：兼容超过 99 小时的长会议转录（v1.7）
STD_PATTERN = re.compile(r"^\[\d{2,}:\d{2}:\d{2}\]\s+\S+.*$")
# 格式2 通用: 00:01:23 张三 xxx
GENERIC_PATTERN = re.compile(rf"^({_TS})\s+(\S+)\s+(.+)$")
# 格式3 飞书妙记: 「说话人 时间戳」独立行，后续行为发言内容
FEISHU_HEADER = re.compile(rf"^(\S+)\s+({_TS})\s*$")
# 格式4 讯飞听见: 说话人(时间戳): 内容；冒号兼容全角 ：（国内转写工具常用，v1.7）
XUNFEI_PATTERN = re.compile(rf"^(\S+)\(({_TS})\)[\:\uff1a]\s*(.+)$")

SUPPORTED_FORMATS = """支持的输入格式（format 命令自动探测）：
  1. 标准格式    [00:01:23] 张三(原文): 内容        → 直接透传
  2. 飞书妙记    说话人+时间戳独立行，下一行为内容：
                    张三 00:01:23
                    我们下周交付初稿
  3. 讯飞听见    说话人(时间戳): 内容，如 张三(00:01:23): 内容
  4. 通用格式    时间戳 说话人 内容，如 00:01:23 张三 内容（兼容腾讯会议导出）
  5. 纯文本      无时间戳，按段落分行，时间戳继承上一行
输出统一为：[HH:MM:SS] 说话人(原文): 内容"""


def _norm_ts(ts):
    """统一时间戳为 HH:MM:SS（MM:SS 补 00，各段补零到两位）"""
    parts = [p.zfill(2) for p in ts.split(":")]
    if len(parts) == 2:
        parts = ["00"] + parts
    return ":".join(parts)


def detect_format(lines):
    """按命中率探测输入格式，返回 standard/feishu/xunfei/generic"""
    non_empty = [l.strip() for l in lines if l.strip()]
    if not non_empty:
        return "generic"
    std = sum(1 for l in non_empty if STD_PATTERN.match(l))
    if std > len(non_empty) * 0.5:
        return "standard"
    feishu = sum(1 for l in non_empty if FEISHU_HEADER.match(l))
    xunfei = sum(1 for l in non_empty if XUNFEI_PATTERN.match(l))
    generic = sum(1 for l in non_empty if GENERIC_PATTERN.match(l))
    if feishu > 0 and feishu >= xunfei and feishu >= generic:
        return "feishu"
    if xunfei > 0 and xunfei > generic:
        return "xunfei"
    return "generic"


def _parse_feishu(lines):
    """飞书妙记：说话人时间戳独立行，后续行继承该说话人与时间戳"""
    formatted = []
    ts, speaker = "00:00:00", None
    for line in lines:
        line = line.strip()
        if not line:
            continue
        m = FEISHU_HEADER.match(line)
        if m:
            speaker = m.group(1)
            ts = _norm_ts(m.group(2))
        elif speaker is not None:
            formatted.append(f"[{ts}] {speaker}(原文): {line}")
        else:
            formatted.append(f"[{ts}] 发言者(原文): {line}")
    return formatted


def _parse_xunfei(lines):
    """讯飞听见：说话人(时间戳): 内容；未命中行回落通用格式"""
    formatted = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        m = XUNFEI_PATTERN.match(line)
        if m:
            formatted.append(f"[{_norm_ts(m.group(2))}] {m.group(1)}(原文): {m.group(3)}")
        else:
            formatted.extend(_parse_generic([line]))
    return formatted


def _parse_generic(lines):
    """通用格式：时间戳 说话人 内容；无时间戳行继承上一行时间戳"""
    formatted = []
    last_ts = "00:00:00"
    for line in lines:
        line = line.strip()
        if not line:
            continue
        m = GENERIC_PATTERN.match(line)
        if m:
            last_ts = _norm_ts(m.group(1))
            formatted.append(f"[{last_ts}] {m.group(2)}(原文): {m.group(3)}")
        else:
            formatted.append(f"[{last_ts}] 发言者(原文): {line}")
    return formatted


def format_transcript(input_path, output_path=None):
    """
    将其他工具导出的转录文本标准化为 skill transcript 格式。

    支持的输入格式（自动探测）：
    - 标准格式（直接透传）
    - 腾讯会议转写导出（通用：时间戳 说话人 内容）
    - 飞书妙记导出（说话人+时间戳独立行，下一行为内容）
    - 讯飞听见导出（说话人(时间戳): 内容）
    - 无时间戳的纯文本（按段落分行，时间戳继承上一行）

    输出标准格式：
    [HH:MM:SS] 说话人(原文): 内容
    [HH:MM:SS] 说话人(译文): 内容  （翻译行）
    """
    raw = _read_text_smart(input_path)

    lines = raw.strip().split("\n")
    fmt = detect_format(lines)
    if fmt == "standard":
        result = raw
    elif fmt == "feishu":
        result = "\n".join(_parse_feishu(lines))
    elif fmt == "xunfei":
        result = "\n".join(_parse_xunfei(lines))
    else:
        result = "\n".join(_parse_generic(lines))

    if output_path:
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(result)

    return result


def validate_transcript(path):
    """验证 transcript 格式并报告问题"""
    content = _read_text_smart(path)

    lines = [l for l in content.strip().split("\n") if l.strip()]
    issues = []

    # 检查空文件
    if not lines:
        issues.append("❌ transcript 为空")
        return issues

    # 检查时间戳格式
    ts_pattern = re.compile(r"^\[\d{2,}:\d{2}:\d{2}\]")
    no_ts = [i + 1 for i, l in enumerate(lines) if not ts_pattern.match(l)]
    if no_ts:
        if len(no_ts) > len(lines) * 0.3:
            issues.append(f"⚠️ {len(no_ts)}/{len(lines)} 行缺少标准时间戳格式")
        else:
            issues.append(f"ℹ️ {len(no_ts)} 行缺少时间戳（已用上文时间戳补全）")

    # 检查说话人标签
    speaker_pattern = re.compile(r"\]\s*(\S+)\(")
    no_speaker = [i + 1 for i, l in enumerate(lines) if not speaker_pattern.search(l)]
    if no_speaker and len(no_speaker) > len(lines) * 0.5:
        issues.append(f"⚠️ {len(no_speaker)}/{len(lines)} 行缺少说话人标签")

    # 检查时长估算
    if ts_pattern.search(lines[-1]):
        last_ts_str = ts_pattern.search(lines[-1]).group()
        h, m, s = map(int, last_ts_str.strip("[]").split(":"))
        total_secs = h * 3600 + m * 60 + s
        if total_secs > 0:
            issues.append(f"ℹ️ 转录时长约 {total_secs // 60} 分 {total_secs % 60} 秒")

    if not issues:
        issues.append("✅ transcript 格式正常")

    return issues


def print_check():
    """打印转录环境检测结果"""
    results = check_transcription_env()
    print("=" * 50)
    print("  转录环境检测")
    print("=" * 50)
    for key, info in results.items():
        if key == "summary":
            continue
        status = "✅" if info["ready"] else "⚠️"
        print(f"  {status} {key}: {info['detail']}")
    print()
    print(f"  📋 建议: {results['summary']['recommendation']}")
    print()
    print("  转录模式说明：")
    print("    实时模式：会议进行中，通过 WebSocket 边录边转 → 需腾讯云+ASR AppID+音频库")
    print("    事后模式：会议结束后，上传录音文件批量转写 → 需腾讯云凭证")
    print("    手动模式：用腾讯会议/飞书妙记/讯飞听见转写后粘贴文本 → 零依赖")
    print()
    print("  如果不是技术用户，直接用手动模式最省心：")
    print("    1. 腾讯会议开启「云录制+自动转写」")
    print("    2. 会后导出转写文本")
    print("    3. 对 AI 说「把这段转录文本整理成纪要」")
    print("    4. AI 自动处理格式并生成纪要")


if __name__ == "__main__":
    if "--list-formats" in sys.argv:
        print(SUPPORTED_FORMATS)
        sys.exit(0)

    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"

    if cmd == "check":
        print_check()

    elif cmd == "format":
        if len(sys.argv) < 3:
            print("用法: python transcribe_helper.py format <input.txt> [output.txt]")
            sys.exit(1)
        inp = sys.argv[2]
        out = sys.argv[3] if len(sys.argv) > 3 else None
        result = format_transcript(inp, out)
        if out:
            print(f"✅ 已标准化为 {out}")
        else:
            print(result)

    elif cmd == "validate":
        if len(sys.argv) < 3:
            print("用法: python transcribe_helper.py validate <transcript.txt>")
            sys.exit(1)
        issues = validate_transcript(sys.argv[2])
        for issue in issues:
            print(issue)

    else:
        print(f"未知命令: {cmd}")
        print("用法: check | format <input> [output] | validate <transcript>")
