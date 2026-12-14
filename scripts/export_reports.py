#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多格式报告导出（export_reports.py，tencent-meeting-followup skill，v1.4 新增）

把 action-items.json + reminders.json + meeting.json + transcript.txt 渲染为：
  - Word (.docx)  会议纪要 / 跟进看板 / 审核报告（双字体 + 真表格 + 斑马纹）
  - PDF  (.pdf)   reportlab + STSong-Light 中文字体
  - Excel (.xlsx) 跟进看板（按状态染色 + 冻结 + 团队排名）
  - PPT  (.pptx)  会议纪要 / 跟进总览（封面 + 行动项 + 状态分布 + 结束页）

设计要点：
- 中文字体双设置（ASCII + EastAsia），避免方块乱码
- 字体优先级：Microsoft YaHei（中文标题）+ 宋体（中文正文）
- 缺失依赖时返回 {"error": "..."}，不抛异常
- CLI：python export_reports.py <project-dir> [--type minutes|followup|review|all] [--format docx|pdf|xlsx|pptx|all]
"""

import argparse
import json
import os
import sys
from datetime import datetime as _dt
from pathlib import Path


try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


# 兼容旧代码中的 datetime.now()
datetime = _dt


# ── 字体常量 ──
CN_TITLE_FONT = "Microsoft YaHei"
CN_BODY_FONT = "宋体"
EN_FONT = "Arial"


# ============= 数据加载 =============

def _read_text_smart(path):
    """读文本文件：utf-8-sig 优先（兼容 BOM），失败回落 gbk
    （Windows 记事本'另存为 ANSI'的转写文本很常见），最终 replace 兜底不抛异常；
    统一 \r\n/\r → \n（复刻文本模式通用换行）。"""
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


def load_project_data(project_dir):
    """从项目目录加载所有数据"""
    if project_dir is None:
        return None
    project_dir = Path(project_dir)
    if not project_dir.exists():
        return None

    data = {"project_dir": str(project_dir)}

    # 加载各阶段产出
    for name in ("project-state", "requirements", "attendees", "meeting",
                 "notification", "transcript", "minutes", "action-items",
                 "followup", "reminders", "review"):
        path = project_dir / f"{name}.json"
        if path.exists():
            try:
                data[name.replace("-", "_")] = json.loads(_read_text_smart(path))
            except (OSError, ValueError):
                pass
        elif path.with_suffix(".txt").exists():
            try:
                data[name.replace("-", "_")] = _read_text_smart(
                    path.with_suffix(".txt"))
            except OSError:
                pass

    return data


def _get_items(data):
    """获取待办列表（兼容多种来源；剔除非 dict 脏元素防属性访问崩溃）"""
    items = []
    if "action_items" in data:
        ai = data["action_items"]
        if isinstance(ai, dict) and "action_items" in ai:
            items = ai["action_items"]
        elif isinstance(ai, list):
            items = ai
    return [it for it in items if isinstance(it, dict)]


def _get_reminders(data):
    """获取提醒列表（剔除非 dict 脏元素）"""
    rem = data.get("reminders", [])
    if isinstance(rem, dict) and "reminders" in rem:
        rem = rem["reminders"]
    if not isinstance(rem, list):
        return []
    return [r for r in rem if isinstance(r, dict)]


# ============= Word 导出 =============

def export_minutes_to_word(data, output_path, project_name="项目"):
    """把 minutes/transcript + action-items 渲染为 Word 会议纪要"""
    try:
        from docx import Document
        from docx.shared import Pt, RGBColor
        from docx.oxml.ns import qn
        from docx.oxml import OxmlElement
    except ImportError:
        return {"error": "需要安装 python-docx: pip install python-docx"}

    doc = Document()
    _set_doc_default_fonts(doc)

    # 标题
    p = doc.add_heading(f"会议纪要 - {project_name}", level=0)
    _add_para_spacing(p, before=0, after=8)

    # 元信息
    p = doc.add_paragraph()
    p.add_run(f"生成时间：{_dt.now().strftime('%Y-%m-%d %H:%M')}")
    _add_para_spacing(p, before=0, after=12)

    # 基本信息
    meeting = data.get("meeting", {})
    if meeting:
        doc.add_heading("会议基本信息", level=2)
        rows = []
        for k, label in [("subject", "主题"), ("start_time", "开始时间"),
                         ("duration", "时长"), ("meeting_code", "会议号"),
                         ("join_url", "腾讯会议入口")]:
            v = meeting.get(k)
            if v is not None:
                rows.append([label, str(v)])
        if rows:
            _add_word_table(doc, [["项目", "内容"]] + rows)

    # 参会人
    attendees = data.get("attendees", {})
    if attendees:
        people = attendees.get("attendees") or attendees.get("participants") or []
        if isinstance(people, list) and people:
            doc.add_heading("参会人", level=2)
            rows = [["姓名", "邮箱", "角色"]]
            for p in people:
                if isinstance(p, dict):
                    rows.append([
                        p.get("name", "—"),
                        p.get("email", "—"),
                        p.get("role", "—"),
                    ])
            _add_word_table(doc, rows)

    # 会议纪要
    minutes = data.get("minutes", "")
    if minutes and isinstance(minutes, str):
        doc.add_heading("会议纪要正文", level=2)
        for line in minutes.split("\n"):
            line = line.rstrip()
            if not line:
                continue
            if line.startswith("### "):
                doc.add_heading(line[4:].strip(), level=3)
            elif line.startswith("## "):
                doc.add_heading(line[3:].strip(), level=2)
            elif line.startswith("# "):
                doc.add_heading(line[2:].strip(), level=1)
            elif line.startswith("|") and "|" in line[1:]:
                continue  # 表格行单独处理
            elif line.startswith("- "):
                p = doc.add_paragraph(line[2:], style="List Bullet")
                _add_para_spacing(p, before=0, after=2)
            else:
                p = doc.add_paragraph(line)
                _add_para_spacing(p, before=0, after=2)
    elif "transcript" in data:
        doc.add_heading("会议转录", level=2)
        for line in str(data["transcript"]).split("\n"):
            line = line.rstrip()
            if line:
                p = doc.add_paragraph(line)
                _add_para_spacing(p, before=0, after=2)

    # 行动项
    items = _get_items(data)
    if items:
        doc.add_heading("行动项清单", level=2)
        rows = [["ID", "交付内容", "责任人", "交付日期", "考核标准"]]
        for it in items:
            rows.append([
                it.get("id", "—"),
                it.get("content", "—"),
                it.get("owner", "—"),
                it.get("due", "—"),
                it.get("criteria", "—"),
            ])
        _add_word_table(doc, rows)

    # 跟进提醒
    reminders = _get_reminders(data)
    if reminders:
        doc.add_heading("跟进提醒", level=2)
        rows = [["ID", "内容", "负责人", "到期", "状态", "提醒时间"]]
        for r in reminders:
            remind_at = ", ".join(r.get("remind_at", [])) or "—"
            rows.append([
                r.get("action_item_id", "—"),
                r.get("content", "—"),
                r.get("owner", "—"),
                r.get("due", "—"),
                r.get("status", "—"),
                remind_at,
            ])
        _add_word_table(doc, rows)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        doc.save(str(output_path))
    except OSError as e:
        return {"error": f"Word 保存失败（文件可能被占用）: {e}", "type": "minutes"}
    return {"file": str(output_path), "format": "docx", "type": "minutes"}


def export_followup_to_word(data, output_path, project_name="项目"):
    """把 action-items + reminders 渲染为 Word 跟进看板"""
    try:
        from docx import Document
        from docx.shared import Pt, RGBColor
        from docx.oxml.ns import qn
        from docx.oxml import OxmlElement
    except ImportError:
        return {"error": "需要安装 python-docx: pip install python-docx"}

    doc = Document()
    _set_doc_default_fonts(doc)

    p = doc.add_heading(f"跟进看板 - {project_name}", level=0)
    _add_para_spacing(p, before=0, after=8)
    p = doc.add_paragraph(f"生成时间：{_dt.now().strftime('%Y-%m-%d %H:%M')}")
    _add_para_spacing(p, before=0, after=12)

    items = _get_items(data)
    reminders = _get_reminders(data)

    # 汇总统计
    if reminders:
        stats = _summary_stats(reminders)
        doc.add_heading("跟进总览", level=2)
        rows = [["指标", "数值"]]
        for k, v in stats.items():
            rows.append([k, str(v)])
        _add_word_table(doc, rows)

    # 待办清单
    if items:
        doc.add_heading("待办清单", level=2)
        rows = [["ID", "内容", "责任人", "到期", "考核标准"]]
        for it in items:
            rows.append([
                it.get("id", "—"),
                it.get("content", "—"),
                it.get("owner", "—"),
                it.get("due", "—"),
                it.get("criteria", "—"),
            ])
        _add_word_table(doc, rows)

    # 提醒状态
    if reminders:
        doc.add_heading("提醒状态", level=2)
        rows = [["ID", "内容", "负责人", "到期", "状态", "已触发"]]
        for r in reminders:
            fired = len(r.get("fired", []))
            total = len(r.get("remind_at", []))
            rows.append([
                r.get("action_item_id", "—"),
                r.get("content", "—"),
                r.get("owner", "—"),
                r.get("due", "—"),
                r.get("status", "—"),
                f"{fired}/{total}",
            ])
        _add_word_table(doc, rows)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        doc.save(str(output_path))
    except OSError as e:
        return {"error": f"Word 保存失败（文件可能被占用）: {e}", "type": "followup"}
    return {"file": str(output_path), "format": "docx", "type": "followup"}


def export_review_to_word(data, output_path, project_name="项目"):
    """把 review.json 渲染为 Word 审核报告"""
    try:
        from docx import Document
        from docx.shared import Pt, RGBColor
        from docx.oxml.ns import qn
        from docx.oxml import OxmlElement
    except ImportError:
        return {"error": "需要安装 python-docx: pip install python-docx"}

    doc = Document()
    _set_doc_default_fonts(doc)

    p = doc.add_heading(f"项目审核报告 - {project_name}", level=0)
    _add_para_spacing(p, before=0, after=8)
    p = doc.add_paragraph(f"生成时间：{_dt.now().strftime('%Y-%m-%d %H:%M')}")
    _add_para_spacing(p, before=0, after=12)

    review = data.get("review", {})
    if not review:
        doc.add_paragraph("暂无审核数据。")
    else:
        # 整体结论
        if "summary" in review:
            doc.add_heading("整体结论", level=2)
            p = doc.add_paragraph(review["summary"])
            _add_para_spacing(p, before=0, after=8)
        if "score" in review:
            score = review["score"]
            p = doc.add_paragraph()
            run = p.add_run(f"综合评分：{score}")
            from docx.shared import RGBColor
            _set_run_font(run, bold=True, size_pt=14,
                          color=RGBColor(0, 51, 102), cn_font=CN_TITLE_FONT)

        # 分项审核
        for section in review.get("sections", []):
            doc.add_heading(section.get("title", "—"), level=2)
            if "score" in section:
                p = doc.add_paragraph()
                run = p.add_run(f"评分：{section['score']}")
                _set_run_font(run, bold=True)
            if "findings" in section:
                for f in section["findings"]:
                    p = doc.add_paragraph(f"• {f}", style="List Bullet")
                    _add_para_spacing(p, before=0, after=2)
            if "suggestions" in section:
                doc.add_heading("改进建议", level=3)
                for s in section["suggestions"]:
                    p = doc.add_paragraph(f"→ {s}", style="List Bullet")
                    _add_para_spacing(p, before=0, after=2)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        doc.save(str(output_path))
    except OSError as e:
        return {"error": f"Word 保存失败（文件可能被占用）: {e}", "type": "review"}
    return {"file": str(output_path), "format": "docx", "type": "review"}


# ============= PDF 导出 =============

def _register_pdf_fonts():
    """注册 PDF 中文字体，支持多字体回退"""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont

    # 尝试注册中文字体，按优先级顺序
    cn_fonts_to_try = [
        "STSong-Light",  # 华文宋体
        "STSongStd-Light",  # 华文宋体标准版
        "MSung-Light",  # 新细明体
        "MHei-Medium",  # 微米黑
    ]

    for font_name in cn_fonts_to_try:
        try:
            pdfmetrics.registerFont(UnicodeCIDFont(font_name))
            return font_name
        except Exception:
            continue

    # 如果所有 CID 字体都失败，尝试注册系统字体
    try:
        from reportlab.pdfbase.ttfonts import TTFont
        import os

        # Windows 系统字体路径
        font_paths = [
            ("Microsoft YaHei", r"C:\Windows\Fonts\msyh.ttc"),
            ("SimSun", r"C:\Windows\Fonts\simsun.ttc"),
            ("SimHei", r"C:\Windows\Fonts\simhei.ttf"),
        ]

        for font_name, font_path in font_paths:
            if os.path.exists(font_path):
                try:
                    pdfmetrics.registerFont(TTFont(font_name, font_path))
                    return font_name
                except Exception:
                    continue
    except Exception:
        pass

    # 最后回退到 Helvetica（不支持中文）
    return "Helvetica"


def export_minutes_to_pdf(data, output_path, project_name="项目"):
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.units import cm
        from reportlab.lib.colors import HexColor
        from reportlab.platypus import (
            SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
        )
    except ImportError:
        return {"error": "需要安装 reportlab: pip install reportlab"}

    cn_font = _register_pdf_fonts()

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    doc = SimpleDocTemplate(
        str(output_path), pagesize=A4,
        leftMargin=2*cm, rightMargin=2*cm,
        topMargin=2*cm, bottomMargin=2*cm,
    )

    title_style = ParagraphStyle("Title", fontName=cn_font, fontSize=18, leading=24,
                                   textColor=HexColor("#003366"), alignment=1, spaceAfter=12)
    h2_style = ParagraphStyle("H2", fontName=cn_font, fontSize=13, leading=18,
                               textColor=HexColor("#003366"), spaceBefore=10, spaceAfter=4)
    body_style = ParagraphStyle("Body", fontName=cn_font, fontSize=10, leading=15,
                                 textColor=HexColor("#222222"), spaceAfter=2)
    cell_style = ParagraphStyle("Cell", fontName=cn_font, fontSize=9.5, leading=13, spaceAfter=0)
    header_style = ParagraphStyle("Header", fontName=cn_font, fontSize=10, leading=13,
                                   textColor=HexColor("#FFFFFF"), spaceAfter=0)
    meta_style = ParagraphStyle("Meta", fontName=cn_font, fontSize=9, leading=12,
                                 textColor=HexColor("#888888"), alignment=1, spaceAfter=12)

    story = []
    story.append(Paragraph(_pdf_escape(f"会议纪要 - {project_name}"), title_style))
    story.append(Paragraph(f"生成时间：{_dt.now().strftime('%Y-%m-%d %H:%M')}", meta_style))

    meeting = data.get("meeting", {})
    if meeting:
        story.append(Paragraph("会议基本信息", h2_style))
        rows = [["项目", "内容"]]
        for k, label in [("subject", "主题"), ("start_time", "开始时间"),
                          ("duration", "时长"), ("meeting_code", "会议号")]:
            v = meeting.get(k)
            if v is not None:
                rows.append([label, str(v)])
        tbl = _build_pdf_table(rows, cn_font, cell_style, header_style)
        if tbl:
            story.append(tbl)
            story.append(Spacer(1, 8))

    minutes = data.get("minutes", "")
    if minutes and isinstance(minutes, str):
        story.append(Paragraph("会议纪要正文", h2_style))
        for line in minutes.split("\n"):
            line = line.strip()
            if not line:
                continue
            if line.startswith("### "):
                story.append(Paragraph(_pdf_escape(line[4:]), body_style))
            elif line.startswith("## "):
                story.append(Paragraph(_pdf_escape(line[3:]), h2_style))
            elif line.startswith("|") or line.startswith("---"):
                continue
            elif line.startswith("- "):
                story.append(Paragraph("• " + _pdf_escape(line[2:]), body_style))
            else:
                story.append(Paragraph(_pdf_escape(line), body_style))

    items = _get_items(data)
    if items:
        story.append(Paragraph("行动项清单", h2_style))
        rows = [["ID", "内容", "责任人", "到期"]]
        for it in items:
            content = it.get("content", "")
            if len(content) > 30:
                content = content[:30] + "…"
            rows.append([str(it.get("id", "—")), content,
                         it.get("owner", "—"), it.get("due", "—")])
        tbl = _build_pdf_table(rows, cn_font, cell_style, header_style)
        if tbl:
            story.append(tbl)
            story.append(Spacer(1, 8))

    try:
        doc.build(story)
    except Exception as e:
        return {"error": f"PDF 生成失败: {e}"}
    return {"file": str(output_path), "format": "pdf", "type": "minutes"}


def export_followup_to_pdf(data, output_path, project_name="项目"):
    """把跟进看板渲染为 PDF（v1.7 独立渲染）。

    此前误复用纪要渲染器：标题错为'会议纪要'、提醒状态与触发进度列全部丢失。
    现输出：状态统计 + 提醒明细表（内容/责任人/到期/状态/已触发计划数）。
    """
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.units import cm
        from reportlab.lib.colors import HexColor
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    except ImportError:
        return {"error": "需要安装 reportlab: pip install reportlab"}

    cn_font = _register_pdf_fonts()
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    doc = SimpleDocTemplate(
        str(output_path), pagesize=A4,
        leftMargin=2*cm, rightMargin=2*cm,
        topMargin=2*cm, bottomMargin=2*cm,
    )
    title_style = ParagraphStyle("Title", fontName=cn_font, fontSize=18, leading=24,
                                   textColor=HexColor("#003366"), alignment=1, spaceAfter=12)
    h2_style = ParagraphStyle("H2", fontName=cn_font, fontSize=13, leading=18,
                               textColor=HexColor("#003366"), spaceBefore=10, spaceAfter=4)
    body_style = ParagraphStyle("Body", fontName=cn_font, fontSize=10, leading=15,
                                 textColor=HexColor("#222222"), spaceAfter=2)
    cell_style = ParagraphStyle("Cell", fontName=cn_font, fontSize=9.5, leading=13, spaceAfter=0)
    header_style = ParagraphStyle("Header", fontName=cn_font, fontSize=10, leading=13,
                                   textColor=HexColor("#FFFFFF"), spaceAfter=0)
    meta_style = ParagraphStyle("Meta", fontName=cn_font, fontSize=9, leading=12,
                                 textColor=HexColor("#888888"), alignment=1, spaceAfter=12)

    status_cn = {"open": "进行中", "done": "已完成", "overdue": "已逾期"}
    reminders = _get_reminders(data)
    items = _get_items(data)

    story = [Paragraph(_pdf_escape(f"跟进看板 - {project_name}"), title_style),
             Paragraph(f"生成时间：{_dt.now().strftime('%Y-%m-%d %H:%M')}", meta_style)]

    story.append(Paragraph("状态统计", h2_style))
    stats = _summary_stats(reminders)
    story.append(Paragraph(
        "　".join(f"{k}：{v}" for k, v in stats.items()), body_style))
    story.append(Spacer(1, 6))

    if reminders:
        story.append(Paragraph("交付提醒明细", h2_style))
        rows = [["内容", "责任人", "到期", "状态", "已触发/计划"]]
        for r in reminders:
            content = str(r.get("content", "—"))
            if len(content) > 24:
                content = content[:24] + "…"
            rows.append([content,
                         str(r.get("owner", "—")),
                         str(r.get("due") or "未定"),
                         status_cn.get(_status_of(r), _status_of(r)),
                         f"{len(r.get('fired', []))}/{len(r.get('remind_at', []))}"])
        tbl = _build_pdf_table(rows, cn_font, cell_style, header_style)
        if tbl:
            story.append(tbl)
            story.append(Spacer(1, 8))
    elif items:
        story.append(Paragraph("行动项清单", h2_style))
        rows = [["ID", "内容", "责任人", "到期", "考核标准"]]
        for it in items:
            rows.append([str(it.get("id", "—")), str(it.get("content", "—")),
                         str(it.get("owner", "—")), str(it.get("due") or "未定"),
                         str(it.get("criteria") or "—")])
        tbl = _build_pdf_table(rows, cn_font, cell_style, header_style)
        if tbl:
            story.append(tbl)
    else:
        story.append(Paragraph("暂无跟进待办数据。", body_style))

    try:
        doc.build(story)
    except Exception as e:
        return {"error": f"PDF 生成失败: {e}"}
    return {"file": str(output_path), "format": "pdf", "type": "followup"}


def export_review_to_pdf(data, output_path, project_name="项目"):
    """把 review.json 渲染为 PDF 审核报告。

    v1.6.1 前此函数误复用纪要模板，审核分项/结论完全丢失；现独立渲染。
    """
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.units import cm
        from reportlab.lib.colors import HexColor
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    except ImportError:
        return {"error": "需要安装 reportlab: pip install reportlab"}

    cn_font = _register_pdf_fonts()
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    doc = SimpleDocTemplate(
        str(output_path), pagesize=A4,
        leftMargin=2*cm, rightMargin=2*cm,
        topMargin=2*cm, bottomMargin=2*cm,
    )
    title_style = ParagraphStyle("Title", fontName=cn_font, fontSize=18, leading=24,
                                   textColor=HexColor("#003366"), alignment=1, spaceAfter=12)
    h2_style = ParagraphStyle("H2", fontName=cn_font, fontSize=13, leading=18,
                               textColor=HexColor("#003366"), spaceBefore=10, spaceAfter=4)
    h3_style = ParagraphStyle("H3", fontName=cn_font, fontSize=11, leading=16,
                               textColor=HexColor("#333333"), spaceBefore=6, spaceAfter=2)
    body_style = ParagraphStyle("Body", fontName=cn_font, fontSize=10, leading=15,
                                 textColor=HexColor("#222222"), spaceAfter=2)
    meta_style = ParagraphStyle("Meta", fontName=cn_font, fontSize=9, leading=12,
                                 textColor=HexColor("#888888"), alignment=1, spaceAfter=12)

    story = [Paragraph(_pdf_escape(f"项目审核报告 - {project_name}"), title_style),
             Paragraph(f"生成时间：{_dt.now().strftime('%Y-%m-%d %H:%M')}", meta_style)]

    review = data.get("review", {})
    if not review:
        story.append(Paragraph("暂无审核数据。", body_style))
    else:
        if "summary" in review:
            story.append(Paragraph("整体结论", h2_style))
            for seg in str(review["summary"]).split("\n"):
                if seg.strip():
                    story.append(Paragraph(_pdf_escape(seg.strip()), body_style))
        if "score" in review:
            story.append(Paragraph(_pdf_escape(f"综合评分：{review['score']}"), h2_style))
        for section in review.get("sections", []):
            story.append(Paragraph(_pdf_escape(section.get("title", "—")), h2_style))
            if "score" in section:
                story.append(Paragraph(_pdf_escape(f"评分：{section['score']}"), body_style))
            for f in section.get("findings", []):
                story.append(Paragraph("• " + _pdf_escape(f), body_style))
            if section.get("suggestions"):
                story.append(Paragraph("改进建议", h3_style))
                for s in section["suggestions"]:
                    story.append(Paragraph("→ " + _pdf_escape(s), body_style))
            story.append(Spacer(1, 4))

    try:
        doc.build(story)
    except Exception as e:
        return {"error": f"PDF 生成失败: {e}"}
    return {"file": str(output_path), "format": "pdf", "type": "review"}


def _build_pdf_table(rows, cn_font, cell_style, header_style):
    from reportlab.platypus import Table, TableStyle, Paragraph
    from reportlab.lib.units import cm
    from reportlab.lib.colors import HexColor
    if not rows:
        return None
    n_cols = max(len(r) for r in rows)
    rows = [r + [""] * (n_cols - len(r)) for r in rows]

    data = []
    for ri, row in enumerate(rows):
        new_row = []
        for c in row:
            style = header_style if ri == 0 else cell_style
            new_row.append(Paragraph(_pdf_escape(c) or " ", style))
        data.append(new_row)

    page_width = 17 * cm
    col_widths = []
    for ci in range(n_cols):
        max_w = 0
        for row in rows:
            if ci < len(row):
                w = sum(2 if ord(ch) > 127 else 1 for ch in row[ci])
                max_w = max(max_w, w)
        col_widths.append(max(1.5, max_w * 0.4) * cm)

    total = sum(col_widths)
    if total > page_width:
        scale = page_width / total
        col_widths = [max(1.0 * cm, w * scale) for w in col_widths]

    tbl = Table(data, colWidths=col_widths, repeatRows=1)
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), HexColor("#003366")),
        ("TEXTCOLOR", (0, 0), (-1, 0), HexColor("#FFFFFF")),
        ("FONTNAME", (0, 0), (-1, -1), cn_font),
        ("FONTSIZE", (0, 0), (-1, -1), 9.5),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("GRID", (0, 0), (-1, -1), 0.4, HexColor("#CCCCCC")),
        *[("BACKGROUND", (0, r), (-1, r), HexColor("#F0F4FA"))
          for r in range(2, len(rows), 2)],
    ]))
    return tbl


# ============= Excel 导出 =============

def export_followup_to_excel(data, output_path, project_name="项目"):
    """导出跟进看板到 Excel：每个 sheet 一个状态分类（open/done/overdue）"""
    try:
        import openpyxl
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        from openpyxl.utils import get_column_letter
    except ImportError:
        return {"error": "需要安装 openpyxl: pip install openpyxl"}

    items = _get_items(data)
    reminders = _get_reminders(data)
    if not reminders:
        return {"error": "reminders.json 为空，无法生成跟进看板"}

    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    side = Side(border_style="thin", color="CCCCCC")
    border = Border(left=side, right=side, top=side, bottom=side)

    # Sheet 1: 跟进总览
    ws = wb.create_sheet("跟进总览")
    stats = _summary_stats(reminders)
    p = ws.cell(1, 1, f"{project_name} - 跟进看板")
    p.font = Font(name=CN_TITLE_FONT, size=14, bold=True, color="FFFFFF")
    p.fill = PatternFill("solid", fgColor="003366")
    p.alignment = Alignment(horizontal="center", vertical="center")
    ws.merge_cells("A1:D1")
    ws.row_dimensions[1].height = 32

    p = ws.cell(2, 1, f"生成时间：{_dt.now().strftime('%Y-%m-%d %H:%M')}")
    p.font = Font(name=CN_BODY_FONT, size=10)
    p.alignment = Alignment(horizontal="left", vertical="center")
    ws.merge_cells("A2:D2")

    # 统计表
    headers = ["指标", "数值", "占比"]
    for ci, h in enumerate(headers, start=1):
        cell = ws.cell(4, ci, h)
        cell.font = Font(name=CN_TITLE_FONT, size=11, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="003366")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    total = sum(int(v) for k, v in stats.items() if k != "项目数")
    for ri, (k, v) in enumerate(stats.items(), start=5):
        if k == "项目数":
            pct = "—"
        else:
            pct = f"{int(v) / total * 100:.1f}%" if total else "—"
        for ci, val in enumerate([k, str(v), pct], start=1):
            cell = ws.cell(ri, ci, val)
            cell.font = Font(name=CN_BODY_FONT, size=10)
            cell.alignment = Alignment(horizontal="center", vertical="center")
            if ri % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="F0F4FA")
            cell.border = border

    for ci, w in enumerate([16, 12, 12], start=1):
        ws.column_dimensions[get_column_letter(ci)].width = w
    ws.row_dimensions[4].height = 24
    ws.freeze_panes = "A5"

    # Sheet 2-4: 按状态分组
    status_color = {
        "open": "E3F2FD",      # 浅蓝
        "done": "C8E6C9",      # 浅绿
        "overdue": "FFCDD2",    # 浅红
    }
    for status in ("open", "done", "overdue"):
        ws = wb.create_sheet({
            "open": "进行中", "done": "已完成", "overdue": "已逾期",
        }[status])
        headers = ["ID", "内容", "负责人", "邮箱", "到期", "已触发", "状态"]
        for ci, h in enumerate(headers, start=1):
            cell = ws.cell(1, ci, h)
            cell.font = Font(name=CN_TITLE_FONT, size=11, bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="003366")
            cell.alignment = Alignment(horizontal="center", vertical="center")

        matching = [r for r in reminders if _status_of(r) == status]
        for ri, r in enumerate(matching, start=2):
            fired = len(r.get("fired", []))
            total_r = len(r.get("remind_at", []))
            row_data = [
                r.get("action_item_id", "—"),
                r.get("content", "—"),
                r.get("owner", "—"),
                r.get("email", "—") or "—",
                r.get("due", "—"),
                f"{fired}/{total_r}",
                status,
            ]
            for ci, v in enumerate(row_data, start=1):
                cell = ws.cell(ri, ci, v)
                cell.font = Font(name=CN_BODY_FONT, size=10)
                cell.fill = PatternFill("solid", fgColor=status_color[status])
                cell.alignment = Alignment(
                    horizontal="left" if ci in (2, 4) else "center",
                    vertical="center", wrap_text=True,
                )
            for ci in range(1, len(headers) + 1):
                ws.cell(ri, ci).border = border

        col_widths = [8, 36, 12, 22, 18, 10, 10]
        for ci, w in enumerate(col_widths, start=1):
            ws.column_dimensions[get_column_letter(ci)].width = w
        ws.freeze_panes = "A2"
        ws.row_dimensions[1].height = 24
        for r in range(2, len(matching) + 2):
            ws.row_dimensions[r].height = 32

    # Sheet: 团队排名
    if items:
        ws = wb.create_sheet("团队排名")
        # 按 owner 聚合任务数（v1.6.1 清理无用的 owners/status 死字段）
        owner_stats = {}
        for it in items:
            owner = it.get("owner", "未指派")
            owner_stats[owner] = owner_stats.get(owner, 0) + 1

        headers = ["排名", "负责人", "总任务", "进行中", "已完成", "已逾期", "完成率"]
        for ci, h in enumerate(headers, start=1):
            cell = ws.cell(1, ci, h)
            cell.font = Font(name=CN_TITLE_FONT, size=11, bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="003366")
            cell.alignment = Alignment(horizontal="center", vertical="center")

        # 按总任务数排序（owner_stats 值为任务数）
        sorted_owners = sorted(owner_stats.items(),
                                key=lambda x: x[1], reverse=True)
        for ri, (owner, total) in enumerate(sorted_owners, start=2):
            owner_reminders = [r for r in reminders if r.get("owner") == owner]
            open_n = sum(1 for r in owner_reminders if _status_of(r) == "open")
            done_n = sum(1 for r in owner_reminders if _status_of(r) == "done")
            overdue_n = sum(1 for r in owner_reminders if _status_of(r) == "overdue")
            rate = (done_n / total * 100) if total else 0
            row_data = [ri - 1, owner, total, open_n, done_n, overdue_n, f"{rate:.1f}%"]
            for ci, v in enumerate(row_data, start=1):
                cell = ws.cell(ri, ci, v)
                cell.font = Font(name=CN_BODY_FONT, size=10,
                                 bold=(ci == 1 or ci == 7),
                                 color=("FFFFFF" if ci == 7 and rate >= 80 else "000000"))
                cell.alignment = Alignment(horizontal="center", vertical="center")
                # Top 3 排名染色
                if ri == 2:
                    cell.fill = PatternFill("solid", fgColor="FFD700")  # 金
                elif ri == 3:
                    cell.fill = PatternFill("solid", fgColor="C0C0C0")  # 银
                elif ri == 4:
                    cell.fill = PatternFill("solid", fgColor="CD7F32")  # 铜
                elif ri % 2 == 0:
                    cell.fill = PatternFill("solid", fgColor="F0F4FA")
            for ci in range(1, len(headers) + 1):
                ws.cell(ri, ci).border = border

        col_widths = [8, 14, 10, 10, 10, 10, 12]
        for ci, w in enumerate(col_widths, start=1):
            ws.column_dimensions[get_column_letter(ci)].width = w
        ws.freeze_panes = "A2"
        ws.row_dimensions[1].height = 24
        for r in range(2, len(sorted_owners) + 2):
            ws.row_dimensions[r].height = 22

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        wb.save(str(output_path))
    except OSError as e:
        return {"error": f"Excel 保存失败（文件可能被占用）: {e}"}
    return {"file": str(output_path), "format": "xlsx", "sheets": len(wb.sheetnames)}


# ============= PPT 导出 =============

def export_minutes_to_ppt(data, output_path, project_name="项目"):
    """会议纪要 PPT"""
    try:
        from pptx import Presentation
        from pptx.util import Inches, Pt
        from pptx.dml.color import RGBColor
        from pptx.enum.text import PP_ALIGN
        from pptx.chart.data import CategoryChartData
        from pptx.enum.chart import XL_CHART_TYPE
    except ImportError:
        return {"error": "需要安装 python-pptx: pip install python-pptx"}

    tmpl = {
        "title_size": 32, "body_size": 16,
        "accent_rgb": (0, 51, 102), "secondary_rgb": (240, 244, 250),
        "title_font": CN_TITLE_FONT, "body_font": CN_BODY_FONT,
    }

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)

    items = _get_items(data)
    reminders = _get_reminders(data)

    # 1. 封面
    _ppt_cover(prs, f"会议纪要 · {project_name}",
                f"甲方沟通跟进 | {_dt.now().strftime('%Y-%m-%d')}",
                tmpl)

    # 2. 议程
    _ppt_outline_slide(prs, items, tmpl)

    # 3. 行动项列表
    if items:
        _ppt_action_items_slide(prs, items, tmpl)

    # 4. 跟进状态分布（柱状图）
    if reminders:
        _ppt_status_chart_slide(prs, reminders, tmpl)

    # 5. 结束页
    _ppt_ending(prs, project_name, tmpl)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        prs.save(str(output_path))
    except OSError as e:
        return {"error": f"PPT 保存失败（文件可能被占用）: {e}"}
    return {"file": str(output_path), "format": "pptx", "slides": len(prs.slides)}


# ============= PPT 内部 =============

def _ppt_cover(prs, title, subtitle, tmpl):
    from pptx.util import Inches, Pt
    from pptx.dml.color import RGBColor
    from pptx.enum.text import PP_ALIGN
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    bg = slide.background
    bg.fill.solid()
    bg.fill.fore_color.rgb = RGBColor(*tmpl["accent_rgb"])
    tb = slide.shapes.add_textbox(Inches(1), Inches(2.3), Inches(11.3), Inches(2))
    tf = tb.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    run = p.add_run()
    run.text = title
    _ppt_set_font(run, tmpl["title_font"], tmpl["title_size"], bold=True,
                   color_rgb=RGBColor(255, 255, 255))
    p2 = tf.add_paragraph()
    p2.alignment = PP_ALIGN.CENTER
    run2 = p2.add_run()
    run2.text = subtitle
    _ppt_set_font(run2, tmpl["body_font"], 18, color_rgb=RGBColor(220, 220, 220))


def _ppt_outline_slide(prs, items, tmpl):
    from pptx.util import Inches, Pt
    from pptx.dml.color import RGBColor
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _ppt_add_title(slide, "议程概览", tmpl)

    if not items:
        tb = slide.shapes.add_textbox(Inches(0.8), Inches(1.6), Inches(11.7), Inches(5))
        tf = tb.text_frame
        p = tf.paragraphs[0]
        run = p.add_run()
        run.text = "（暂无行动项）"
        _ppt_set_font(run, tmpl["body_font"], 24, color_rgb=RGBColor(120, 120, 120))
        return

    tb = slide.shapes.add_textbox(Inches(0.8), Inches(1.6), Inches(11.7), Inches(5.5))
    tf = tb.text_frame
    tf.word_wrap = True
    for i, it in enumerate(items[:10]):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        run = p.add_run()
        run.text = f"{i+1:02d}  {it.get('content', '—')}"
        _ppt_set_font(run, tmpl["body_font"], tmpl["body_size"] + 2,
                       color_rgb=RGBColor(40, 40, 40))
        p.space_after = Pt(12)


def _ppt_action_items_slide(prs, items, tmpl):
    from pptx.util import Inches, Pt
    from pptx.dml.color import RGBColor
    from pptx.enum.text import PP_ALIGN
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _ppt_add_title(slide, "行动项详情", tmpl)

    tb = slide.shapes.add_textbox(Inches(0.8), Inches(1.6), Inches(11.7), Inches(5.5))
    tf = tb.text_frame
    tf.word_wrap = True
    for i, it in enumerate(items[:8]):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        run = p.add_run()
        run.text = (f"▸ [{it.get('id', '?')}] {it.get('content', '—')} "
                    f"| 责任人 {it.get('owner', '—')} | 到期 {it.get('due', '—')}")
        _ppt_set_font(run, tmpl["body_font"], tmpl["body_size"],
                       color_rgb=RGBColor(40, 40, 40))
        p.space_after = Pt(8)


def _ppt_status_chart_slide(prs, reminders, tmpl):
    from pptx.util import Inches
    from pptx.dml.color import RGBColor
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE

    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _ppt_add_title(slide, "跟进状态分布", tmpl)

    stats = _summary_stats(reminders)
    # 取非"项目数"的条目
    labels = []
    values = []
    color_map = {
        "已完成": "4CAF50",
        "进行中": "2196F3",
        "已逾期": "F44336",
    }
    for k, v in stats.items():
        if k == "项目数":
            continue
        labels.append(k)
        values.append(int(v))

    data = CategoryChartData()
    data.categories = labels
    data.add_series("数量", values)

    chart_shape = slide.shapes.add_chart(
        XL_CHART_TYPE.BAR_CLUSTERED,
        Inches(2), Inches(1.8), Inches(9.3), Inches(5),
        data,
    )
    chart = chart_shape.chart
    chart.has_title = False
    try:
        chart.has_legend = False
    except Exception:
        pass
    _ppt_apply_chart_fonts(chart, tmpl)


def _ppt_ending(prs, signature, tmpl):
    from pptx.util import Inches
    from pptx.dml.color import RGBColor
    from pptx.enum.text import PP_ALIGN
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    bg = slide.background
    bg.fill.solid()
    bg.fill.fore_color.rgb = RGBColor(*tmpl["accent_rgb"])
    tb = slide.shapes.add_textbox(Inches(1), Inches(3), Inches(11.3), Inches(2))
    tf = tb.text_frame
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    run = p.add_run()
    run.text = "谢谢"
    _ppt_set_font(run, tmpl["title_font"], 60, bold=True,
                   color_rgb=RGBColor(255, 255, 255))
    p2 = tf.add_paragraph()
    p2.alignment = PP_ALIGN.CENTER
    run2 = p2.add_run()
    run2.text = signature
    _ppt_set_font(run2, tmpl["body_font"], 16, color_rgb=RGBColor(220, 220, 220))


def _ppt_add_title(slide, text, tmpl):
    from pptx.util import Inches
    from pptx.dml.color import RGBColor
    tb = slide.shapes.add_textbox(Inches(0.5), Inches(0.3), Inches(12.3), Inches(0.9))
    tf = tb.text_frame
    p = tf.paragraphs[0]
    run = p.add_run()
    run.text = text
    _ppt_set_font(run, tmpl["title_font"], 26, bold=True,
                   color_rgb=RGBColor(*tmpl["accent_rgb"]))


def _ppt_set_font(run, cn_font, size_pt, bold=None, color_rgb=None):
    from pptx.util import Pt
    from pptx.oxml.ns import qn
    run.font.size = Pt(size_pt)
    if bold is not None:
        run.font.bold = bold
    if color_rgb is not None:
        run.font.color.rgb = color_rgb
    run.font.name = EN_FONT
    try:
        rPr = run._r.get_or_add_rPr()
        for ea in rPr.findall(qn("a:ea")):
            rPr.remove(ea)
        ea = rPr.makeelement(qn("a:ea"), {"typeface": cn_font})
        rPr.append(ea)
        for hint in rPr.findall(qn("a:hint")):
            rPr.remove(hint)
        hint = rPr.makeelement(qn("a:hint"), {"val": "eastAsia"})
        rPr.append(hint)
    except Exception:
        pass


def _ppt_apply_chart_fonts(chart, tmpl):
    """应用图表字体设置，确保中文正确显示"""
    from pptx.oxml.ns import qn
    try:
        cn_font = tmpl.get("title_font", CN_TITLE_FONT)
        en_font = EN_FONT
        chart_xml = chart._chartSpace

        # 设置图表全局文本属性
        txPr = chart_xml.find(qn("c:txPr"))
        if txPr is None:
            txPr = chart_xml.makeelement(qn("c:txPr"), {})
            chart_xml.append(txPr)

        # 确保必要的子元素存在
        for child_tag in ("a:bodyPr", "a:lstStyle", "a:p"):
            child = txPr.find(qn(child_tag))
            if child is None:
                child = txPr.makeelement(qn(child_tag), {})
                txPr.append(child)

        # 设置段落属性
        p_elem = txPr.find(qn("a:p"))
        if p_elem is not None:
            # 清除旧的属性
            for tag in ("a:pPr", "a:defRPr", "a:endParaRPr"):
                el = p_elem.find(qn(tag))
                if el is not None:
                    p_elem.remove(el)

            # 创建新的段落属性
            pPr = p_elem.makeelement(qn("a:pPr"), {})
            defRPr = pPr.makeelement(qn("a:defRPr"), {"sz": "1800"})

            # 清除并重新设置字体
            for tag in ("a:latin", "a:ea", "a:hint"):
                for el in defRPr.findall(qn(tag)):
                    defRPr.remove(el)

            # 设置英文字体
            defRPr.append(defRPr.makeelement(qn("a:latin"), {"typeface": en_font}))
            # 设置中文字体
            defRPr.append(defRPr.makeelement(qn("a:ea"), {"typeface": cn_font}))
            # 设置字体提示
            defRPr.append(defRPr.makeelement(qn("a:hint"), {"val": "eastAsia"}))

            pPr.append(defRPr)
            p_elem.insert(0, pPr)

            # 设置段落结束属性
            endParaRPr = p_elem.makeelement(qn("a:endParaRPr"), {"lang": "en-US"})
            endParaRPr.append(endParaRPr.makeelement(qn("a:latin"), {"typeface": en_font}))
            endParaRPr.append(endParaRPr.makeelement(qn("a:ea"), {"typeface": cn_font}))
            endParaRPr.append(endParaRPr.makeelement(qn("a:hint"), {"val": "eastAsia"}))
            p_elem.append(endParaRPr)

        # 设置所有运行属性中的字体
        for rPr in chart_xml.iter(qn("a:rPr")):
            # 清除旧的字体设置
            for tag in ("a:latin", "a:ea"):
                for el in rPr.findall(qn(tag)):
                    rPr.remove(el)

            # 设置新的字体
            rPr.append(rPr.makeelement(qn("a:latin"), {"typeface": en_font}))
            rPr.append(rPr.makeelement(qn("a:ea"), {"typeface": cn_font}))

            # 更新字体提示
            for hint in rPr.findall(qn("a:hint")):
                rPr.remove(hint)
            rPr.append(rPr.makeelement(qn("a:hint"), {"val": "eastAsia"}))

    except Exception as e:
        # 如果字体设置失败，记录错误但不中断程序
        import sys
        print(f"警告：图表字体设置失败: {e}", file=sys.stderr)


# ============= 内部辅助 =============

def _status_of(r):
    """reminder 状态：缺 status 字段按 open 处理（与 check_reminders 扫描语义一致）"""
    return r.get("status") or "open"


def _summary_stats(reminders):
    """计算跟进状态统计"""
    open_n = sum(1 for r in reminders if _status_of(r) == "open")
    done_n = sum(1 for r in reminders if _status_of(r) == "done")
    overdue_n = sum(1 for r in reminders if _status_of(r) == "overdue")
    return {
        "项目数": len(reminders),
        "进行中": open_n,
        "已完成": done_n,
        "已逾期": overdue_n,
    }


def _set_doc_default_fonts(doc):
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    from docx.shared import Pt
    try:
        normal = doc.styles["Normal"]
        normal.font.name = EN_FONT
        normal.font.size = Pt(11)
        rpr = normal.element.get_or_add_rPr()
        for ea in rpr.findall(qn("w:rFonts")):
            rpr.remove(ea)
        rfonts = OxmlElement("w:rFonts")
        rfonts.set(qn("w:ascii"), EN_FONT)
        rfonts.set(qn("w:hAnsi"), EN_FONT)
        rfonts.set(qn("w:eastAsia"), CN_BODY_FONT)
        rfonts.set(qn("w:cs"), EN_FONT)
        rpr.append(rfonts)
    except Exception:
        pass

    for h_idx, h_size, h_color in [(1, 18, (0, 51, 102)),
                                     (2, 14, (0, 51, 102)),
                                     (3, 12, (51, 51, 51))]:
        try:
            heading = doc.styles[f"Heading {h_idx}"]
            from docx.shared import RGBColor
            heading.font.name = EN_FONT
            heading.font.size = Pt(h_size)
            heading.font.bold = True
            heading.font.color.rgb = RGBColor(*h_color)
            rpr = heading.element.get_or_add_rPr()
            for ea in rpr.findall(qn("w:rFonts")):
                rpr.remove(ea)
            rfonts = OxmlElement("w:rFonts")
            rfonts.set(qn("w:ascii"), EN_FONT)
            rfonts.set(qn("w:hAnsi"), EN_FONT)
            rfonts.set(qn("w:eastAsia"), CN_TITLE_FONT)
            rfonts.set(qn("w:cs"), EN_FONT)
            rpr.append(rfonts)
        except KeyError:
            pass


def _set_run_font(run, size_pt=None, bold=None, color=None, cn_font=None):
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    from docx.shared import Pt
    if cn_font is None:
        cn_font = CN_BODY_FONT
    if size_pt is not None:
        run.font.size = Pt(size_pt)
    if bold is not None:
        run.font.bold = bold
    if color is not None:
        run.font.color.rgb = color
    run.font.name = EN_FONT
    try:
        rpr = run._element.get_or_add_rPr()
        for ea in rpr.findall(qn("w:rFonts")):
            rpr.remove(ea)
        rfonts = OxmlElement("w:rFonts")
        rfonts.set(qn("w:ascii"), EN_FONT)
        rfonts.set(qn("w:hAnsi"), EN_FONT)
        rfonts.set(qn("w:eastAsia"), cn_font)
        rpr.append(rfonts)
    except Exception:
        pass


def _add_para_spacing(paragraph, before=0, after=0):
    from docx.shared import Pt
    try:
        pf = paragraph.paragraph_format
        if before:
            pf.space_before = Pt(before)
        if after:
            pf.space_after = Pt(after)
    except Exception:
        pass


def _set_cell_bg(cell, hex_color):
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    try:
        tcPr = cell._tc.get_or_add_tcPr()
        for sh in tcPr.findall(qn("w:shd")):
            tcPr.remove(sh)
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), hex_color)
        tcPr.append(shd)
    except Exception:
        pass


def _add_word_table(doc, rows, header_color="003366", stripe_color="F0F4FA"):
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    from docx.shared import Pt, RGBColor
    if not rows:
        return
    n_cols = max(len(r) for r in rows)
    rows = [r + [""] * (n_cols - len(r)) for r in rows]
    n_rows = len(rows)

    table = doc.add_table(rows=n_rows, cols=n_cols)
    table.style = "Light Grid Accent 1"

    for ri, row in enumerate(rows):
        for ci, val in enumerate(row):
            cell = table.cell(ri, ci)
            cell.text = ""
            p = cell.paragraphs[0]
            run = p.add_run(str(val))
            run.font.size = Pt(10)
            # 表头使用标题字体，正文使用正文字体
            if ri == 0:
                _set_run_font(run, cn_font=CN_TITLE_FONT)
                run.bold = True
                run.font.color.rgb = RGBColor(255, 255, 255)
                _set_cell_bg(cell, header_color)
            else:
                _set_run_font(run, cn_font=CN_BODY_FONT)
                if ri % 2 == 0:
                    _set_cell_bg(cell, stripe_color)


def _pdf_escape(text):
    return (str(text)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;"))


# ============= CLI =============

def main():
    parser = argparse.ArgumentParser(
        description="tencent-meeting-followup 多格式报告导出（Word/PDF/Excel/PPT）",
    )
    parser.add_argument("project_dir", nargs="?", default=None,
                        help="项目目录（含 action-items.json / reminders.json）")
    parser.add_argument("--type", choices=["minutes", "followup", "review", "all"],
                        default="all", help="导出内容类型（默认 all）")
    parser.add_argument("--format", choices=["docx", "pdf", "xlsx", "pptx", "all"],
                        default="all", help="输出格式（默认 all）")
    parser.add_argument("--output", "-o", help="输出文件名前缀")
    parser.add_argument("--demo", action="store_true",
                        help="用内置示例数据演示")
    args = parser.parse_args()

    if args.demo:
        data = _demo_data()
    elif not args.project_dir:
        parser.print_help(sys.stderr)
        print("错误: 需要提供 project_dir 或使用 --demo", file=sys.stderr)
        return 2
    else:
        data = load_project_data(args.project_dir)
        if not data:
            print(f"错误: 项目目录不存在或为空: {args.project_dir}", file=sys.stderr)
            return 2

    project_name = "项目"
    if "project_state" in data and isinstance(data["project_state"], dict):
        project_name = data["project_state"].get("project_id", project_name)
    elif "project_dir" in data:
        project_name = Path(data["project_dir"]).name

    base = args.output or (
        Path(args.project_dir or ".") / "exports" / f"{project_name}_报告"
    )
    # 仅剔除已知导出扩展名：旧逻辑遇路径/项目名含任意点号会误截断（v1.6.1 修复）
    base_path = Path(str(base))
    if base_path.suffix.lower() in (".docx", ".pdf", ".xlsx", ".pptx"):
        base = str(base_path.with_suffix(""))
    else:
        base = str(base_path)
    Path(base).parent.mkdir(parents=True, exist_ok=True)

    types = (["minutes", "followup", "review"] if args.type == "all"
             else [args.type])
    formats = (["docx", "pdf", "xlsx", "pptx"] if args.format == "all"
               else [args.format])

    results = []
    for typ in types:
        # Word: review/followup/minutes 各有专门的函数
        if typ == "minutes":
            for fmt in formats:
                out = f"{base}_会议纪要.{fmt}"
                if fmt == "docx":
                    r = export_minutes_to_word(data, out, project_name)
                elif fmt == "pdf":
                    r = export_minutes_to_pdf(data, out, project_name)
                elif fmt == "pptx":
                    r = export_minutes_to_ppt(data, out, project_name)
                else:
                    continue
                results.append(r)
        elif typ == "followup":
            for fmt in formats:
                out = f"{base}_跟进看板.{fmt}"
                if fmt == "docx":
                    r = export_followup_to_word(data, out, project_name)
                elif fmt == "pdf":
                    r = export_followup_to_pdf(data, out, project_name)
                elif fmt == "xlsx":
                    r = export_followup_to_excel(data, out, project_name)
                else:
                    continue
                results.append(r)
        elif typ == "review":
            for fmt in formats:
                out = f"{base}_审核报告.{fmt}"
                if fmt == "docx":
                    r = export_review_to_word(data, out, project_name)
                elif fmt == "pdf":
                    r = export_review_to_pdf(data, out, project_name)
                else:
                    continue
                results.append(r)

    for r in results:
        if "error" in r:
            print(f"❌ {r['error']}")
        else:
            print(f"✅ {r.get('format', '?').upper()}: {r.get('file', '?')}")
    return 0


def _demo_data():
    return {
        "project_dir": "(demo)",
        "project_state": {
            "project_id": "abc-tech-review",
            "current_phase": "phase-5",
        },
        "meeting": {
            "subject": "需求评审会",
            "start_time": "2026-07-22T14:00:00",
            "duration": 60,
            "meeting_code": "123-456-789",
            "join_url": "https://meeting.tencent.com/dm/xxx",
        },
        "attendees": {
            "attendees": [
                {"name": "张三", "email": "zhangsan@abc-tech.com", "role": "客户"},
                {"name": "李四", "email": "lisi@ourcompany.com", "role": "开发"},
                {"name": "赵六", "email": "zhaoliu@ourcompany.com", "role": "PM"},
            ],
        },
        "action_items": [
            {"id": 1, "content": "确认 UI 设计稿并交付开发",
             "owner": "张三", "due": "2026-07-25",
             "criteria": "覆盖三种登录方式 UI"},
            {"id": 2, "content": "申请支付宝商户号",
             "owner": "张三", "due": "2026-07-23",
             "criteria": "审核通过"},
            {"id": 3, "content": "完成登录模块开发",
             "owner": "李四", "due": "2026-08-25",
             "criteria": "通过 30 个测试用例"},
        ],
        "reminders": [
            {"action_item_id": 1, "content": "确认 UI 设计稿", "owner": "张三",
             "email": "zhangsan@abc-tech.com", "due": "2026-07-25T09:00:00",
             "criteria": "覆盖三种登录方式 UI",
             "remind_at": ["2026-07-24T09:00:00", "2026-07-25T09:00:00"],
             "fired": ["2026-07-24T09:00:00"],
             "status": "open",
             "escalate_to": {"email": "zhaoliu@ourcompany.com"}},
            {"action_item_id": 2, "content": "申请支付宝商户号", "owner": "张三",
             "email": "zhangsan@abc-tech.com", "due": "2026-07-23T09:00:00",
             "criteria": "审核通过",
             "remind_at": ["2026-07-23T09:00:00"],
             "fired": ["2026-07-23T09:00:00"],
             "status": "overdue",
             "escalate_to": {"email": "zhaoliu@ourcompany.com"}},
            {"action_item_id": 3, "content": "完成登录模块开发", "owner": "李四",
             "email": "lisi@ourcompany.com", "due": "2026-08-25T09:00:00",
             "criteria": "通过 30 个测试用例",
             "remind_at": ["2026-08-18T09:00:00", "2026-08-24T09:00:00"],
             "fired": [],
             "status": "open",
             "escalate_to": {"email": "zhaoliu@ourcompany.com"}},
        ],
        "minutes": """# 需求评审会议纪要

## 1. 会议基本信息

本次会议为需求评审会，讨论 UI 设计稿确认、支付模块开发等议题。

## 2. 主要决议

- 确认三种登录方式
- 申请支付宝商户号
- 完成登录/支付模块开发

## 3. 待办事项

详见 action-items.json。
""",
    }


if __name__ == "__main__":
    sys.exit(main())
