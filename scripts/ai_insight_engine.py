#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ai_insight_engine.py — AI 纪要洞察引擎（v1.7 新增）

把本技能"由 agent 完成的智能提取/总结/审核"沉淀为可复用的提示词模板，
并可选调用 DeepSeek API 直接产出结果：

  minutes-extract       Phase 3/4  转录文本 → 结构化纪要（议题/讨论/决议/待办）
  action-items          Phase 4/5  纪要或转录 → 行动项 JSON（责任人/截止日/考核标准）
  requirements-extract  Phase 1    邮件/企微原始消息 → 甲方需求要点
  review-announcement   Phase 6a   公告文稿 → 错别字/敏感表述/合规问题审核意见
  followup-weekly       Phase 5    行动项+提醒状态 → 跟进周报文案

两种工作模式：
  默认（不 --run）：输出渲染好的 system+user 提示词，交给当前对话的 agent 使用；
  --run          ：调用 DeepSeek API 生成结果。凭证全部来自环境变量，
                  无 DEEPSEEK_API_KEY 或调用失败时静默降级为"输出提示词"模式，
                  不中断流程（降级信息写 stderr，stdout 仍是干净的 JSON/文本）。

环境变量：
  DEEPSEEK_API_KEY   （必填才启用 --run；缺失自动降级）
  DEEPSEEK_BASE_URL  （可选，默认 https://api.deepseek.com）
  DEEPSEEK_MODEL     （可选，默认 deepseek-chat）

用法：
  python ai_insight_engine.py --list-templates
  python ai_insight_engine.py --template minutes-extract --input transcript.txt
  python ai_insight_engine.py --template action-items --input transcript.txt --run --output actions.md
  python ai_insight_engine.py --template review-announcement --text "公告正文" --run --json

依赖：仅标准库（urllib）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

try:  # Windows 控制台兼容:避免中文输出 UnicodeEncodeError/乱码
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"
MAX_INPUT_CHARS = 48000  # 超长输入截断保护（DeepSeek 64k 上下文留余量）

_COMMON_RULES = (
    "你是'腾讯会议甲方沟通跟进'技能包中的专业助理。要求：\n"
    "- 只依据用户提供的材料作答，不得编造材料中不存在的事实、人名、日期或数字。\n"
    "- 材料中缺失但格式要求必填的字段，写'待确认'而不是猜测。\n"
    "- 输出使用简体中文、条理清晰，直接给出结果不要客套话。"
)

TEMPLATES = {
    "minutes-extract": {
        "title": "会议纪要提取",
        "phase": "Phase 3/4",
        "description": "把标准格式转录文本整理为结构化会议纪要（议题/讨论要点/决议/待办）。",
        "input_hint": "transcript.txt（[HH:MM:SS] 说话人: 内容）",
        "system": _COMMON_RULES
            + "\n\n任务：把会议转录整理成纪要，输出 Markdown，固定四个小节：\n"
            "## 一、会议信息（时间/参会人/主题，材料未给出的写'待确认'）\n"
            "## 二、议题与讨论要点（每个议题下列要点，标注提出人）\n"
            "## 三、会议决议（编号列出，一条一事）\n"
            "## 四、待办事项（表格：事项 | 责任人 | 截止日 | 考核标准；材料中没有的写'待确认'）",
        "user": "项目背景：{context}\n\n以下是会议转录文本：\n{input}",
    },
    "action-items": {
        "title": "行动项识别",
        "phase": "Phase 4/5",
        "description": "从纪要或转录中识别可跟踪的行动项，输出可入库的结构化清单。",
        "input_hint": "minutes.txt / transcript.txt",
        "system": _COMMON_RULES
            + "\n\n任务：识别材料中所有'需要有人交付东西'的行动项（我方对甲方的交付、"
            "甲方对我方的承诺、内部事项都要）。只输出 JSON 数组，不要其他文字，每项字段：\n"
            '[\n  {"id": "AI-01", "task": "交付内容（动宾短语）", "owner": "责任人",'
            ' "due": "YYYY-MM-DD 或 null", "criteria": "考核标准或 null",'
            ' "source": "依据的原话摘录"}\n]\n'
            "date 只写材料中明确出现的时间；相对日期（如'下周五'）按材料中的会议日期折算，"
            "无法折算填 null 并在 criteria 里注明'日期待确认'。",
        "user": "项目背景：{context}\n\n会议材料：\n{input}",
    },
    "requirements-extract": {
        "title": "甲方需求采集",
        "phase": "Phase 1",
        "description": "从邮件/企微原始消息中提取甲方对会议与交付的要求要点。",
        "input_hint": "邮件正文与企微消息拼接文本",
        "system": _COMMON_RULES
            + "\n\n任务：从原始消息中提取甲方要求，输出 Markdown：\n"
            "## 会议安排类（期望时间/形式/参会人/议题）\n"
            "## 交付内容类（要什么、几号要、验收口径）\n"
            "## 风格与合规类（品牌/用语/审核要求）\n"
            "## 冲突与疑点（不同消息互相矛盾、含糊不清需回问的点）\n"
            "每条要求后注明来源消息片段（引号摘录）。同一要求多处出现只列一次并列出全部出处。",
        "user": "项目/甲方：{context}\n\n原始消息：\n{input}",
    },
    "review-announcement": {
        "title": "公告文稿审核",
        "phase": "Phase 6a",
        "description": "对甲方公告/宣传文稿做错别字、敏感表述、合规与事实一致性初审。",
        "input_hint": "公告文稿全文",
        "system": _COMMON_RULES
            + "\n\n任务：审核文稿，输出 Markdown 报告：\n"
            "## 审核结论（通过 / 修改后通过 / 建议重做，一句话理由）\n"
            "## 问题清单（表格：序号 | 原文摘录 | 问题类型[错别字|敏感表述|合规|事实|表述歧义] "
            "| severity[高|中|低] | 修改建议）\n"
            "## 总体建议（不超过 3 条）\n"
            "基金/金融产品文稿额外检查：业绩表述是否含风险提示、'稳赚/保本'类禁用词、"
            "数据是否注明截止时点。只报告有依据的问题，不确定是否违规的列入'建议人工复核'。",
        "user": "文稿用途/发布渠道：{context}\n\n文稿全文：\n{input}",
    },
    "followup-weekly": {
        "title": "跟进周报",
        "phase": "Phase 5",
        "description": "把行动项与提醒执行状态汇总成给甲方或内部的跟进周报文案。",
        "input_hint": "action-items.json + reminders.json 拼接内容",
        "system": _COMMON_RULES
            + "\n\n任务：写一份跟进周报，Markdown 输出：\n"
            "## 本周进展（已完成事项，一行一条）\n"
            "## 进行中与风险（逾期项、临近到期项要点名，给出影响说明）\n"
            "## 下周计划\n"
            "## 需要甲方配合事项（从待确认项/逾期且责任人为甲方的人员中提炼）\n"
            "语气正式、简洁，不夸大进度；数据以材料为准。",
        "user": "汇报对象：{context}\n\n行动项与提醒状态：\n{input}",
    },
}


def list_templates():
    """返回全部模板的摘要列表（供 --list-templates 与 MCP 工具使用）。"""
    return [
        {
            "id": tid,
            "title": t["title"],
            "phase": t["phase"],
            "description": t["description"],
            "input_hint": t["input_hint"],
        }
        for tid, t in TEMPLATES.items()
    ]


def build_prompt(template_id, input_text, context="无（未提供项目背景）"):
    """渲染提示词。返回 {template, title, system, user}；模板不存在抛 KeyError。"""
    if template_id not in TEMPLATES:
        raise KeyError(
            "未知模板: %s（可用: %s）" % (template_id, ", ".join(TEMPLATES))
        )
    t = TEMPLATES[template_id]
    text = (input_text or "").strip()
    if not text:
        raise ValueError("输入内容为空，无法渲染提示词")
    if len(text) > MAX_INPUT_CHARS:
        text = text[:MAX_INPUT_CHARS] + "\n……（内容超长，已截断至 %d 字符）" % MAX_INPUT_CHARS
    ctx = (context or "").strip() or "无（未提供项目背景）"
    return {
        "template": template_id,
        "title": t["title"],
        "system": t["system"],
        "user": t["user"].format(context=ctx, input=text),
    }


def api_available():
    return bool(os.environ.get("DEEPSEEK_API_KEY", "").strip())


def call_deepseek(prompt, api_key=None, timeout=90):
    """调用 DeepSeek chat 接口。

    返回 {"ok": bool, "content": str|None, "error": str|None}，不抛异常。
    """
    key = (api_key if api_key is not None
           else os.environ.get("DEEPSEEK_API_KEY", "")).strip()
    if not key:
        return {"ok": False, "content": None,
                "error": "缺少 DEEPSEEK_API_KEY 环境变量，已降级为提示词模式"}
    base = os.environ.get("DEEPSEEK_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    model = os.environ.get("DEEPSEEK_MODEL", DEFAULT_MODEL)
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": prompt["system"]},
            {"role": "user", "content": prompt["user"]},
        ],
        "stream": False,
    }).encode("utf-8")
    req = urllib.request.Request(
        base + "/chat/completions",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        return {"ok": False, "content": None,
                "error": "API HTTP %s %s" % (e.code, detail)}
    except Exception as e:  # URLError/超时/JSON 解析失败等，一律降级
        return {"ok": False, "content": None, "error": "API 调用失败: %s" % e}
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return {"ok": False, "content": None,
                "error": "API 返回结构异常: %s" % json.dumps(payload, ensure_ascii=False)[:300]}
    return {"ok": True, "content": content, "error": None}


def read_input(args):
    """按 --input 文件路径或 --text 内联文本读取输入。"""
    if args.input:
        p = Path(args.input)
        if not p.exists():
            raise SystemExit("输入文件不存在: %s" % p)
        return p.read_text(encoding="utf-8", errors="replace")
    if args.text:
        return args.text
    raise SystemExit("请用 --input <文件> 或 --text <内容> 提供输入")


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="AI 纪要洞察引擎：5 类提取/审核/汇总模板，可选 DeepSeek 生成")
    ap.add_argument("--template", help="模板 id（见 --list-templates）")
    ap.add_argument("--input", help="输入文件路径（utf-8 文本）")
    ap.add_argument("--text", help="直接内联输入内容（与 --input 二选一）")
    ap.add_argument("--context", default="", help="项目背景/汇报对象等补充信息")
    ap.add_argument("--run", action="store_true",
                    help="调用 DeepSeek API 生成结果（无 key 自动降级为提示词输出）")
    ap.add_argument("--list-templates", action="store_true", help="列出全部模板")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    ap.add_argument("--output", help="结果落盘路径（配合 --run 使用）")
    ap.add_argument("--version", action="version", version="ai_insight_engine.py v1.7.0")
    args = ap.parse_args(argv)

    if args.list_templates:
        data = list_templates()
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            for t in data:
                print("%-22s [%s] %s\n    %s\n    输入: %s"
                      % (t["id"], t["phase"], t["title"], t["description"], t["input_hint"]))
        return 0

    if not args.template:
        ap.print_help(sys.stderr)
        return 2

    try:
        prompt = build_prompt(args.template, read_input(args), args.context)
    except KeyError as e:
        print(str(e), file=sys.stderr)
        return 2

    result = {"template": args.template, "degraded": False,
              "content": None, "error": None, "prompt": prompt}
    if args.run:
        resp = call_deepseek(prompt)
        if resp["ok"]:
            result["content"] = resp["content"]
        else:
            result["degraded"] = True
            result["error"] = resp["error"]
            print("降级为提示词输出: %s" % resp["error"], file=sys.stderr)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result["content"] is not None:
        print(result["content"])
    else:
        print("=== SYSTEM 提示词 ===\n%s\n\n=== USER 提示词 ===\n%s"
              % (prompt["system"], prompt["user"]))

    if args.output and result["content"] is not None:
        Path(args.output).write_text(result["content"], encoding="utf-8")
        print("已写入: %s" % args.output, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
