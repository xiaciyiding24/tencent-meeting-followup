# -*- coding: utf-8 -*-
"""scripts/export_reports.py 单元测试（v1.4 新增）

覆盖：
- Word 字体双设置 (Calibri + 宋体/微软雅黑)
- Word 真表格斑马纹 + 表头深蓝底白字
- PDF 中文字体 + 真表格
- Excel 跟进看板：状态染色 + 团队排名 + 冻结
- PPT 图表中文字体 (c:txPr + a:rPr)
- CLI demo 端到端
"""
import os
import sys
import unittest
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))


SAMPLE_DATA = {
    "project_dir": "(demo)",
    "project_state": {"project_id": "abc-tech-review", "current_phase": "phase-5"},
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
        ],
    },
    "action_items": [
        {"id": 1, "content": "确认 UI 设计稿", "owner": "张三",
         "due": "2026-07-25", "criteria": "三种登录方式 UI"},
        {"id": 2, "content": "申请支付宝商户号", "owner": "张三",
         "due": "2026-07-23", "criteria": "审核通过"},
        {"id": 3, "content": "完成登录模块开发", "owner": "李四",
         "due": "2026-08-25", "criteria": "通过 30 个测试"},
    ],
    "reminders": [
        {"action_item_id": 1, "content": "确认 UI 设计稿", "owner": "张三",
         "email": "zhangsan@abc-tech.com", "due": "2026-07-25T09:00:00",
         "criteria": "三种登录方式 UI",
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
         "criteria": "通过 30 个测试",
         "remind_at": ["2026-08-18T09:00:00", "2026-08-24T09:00:00"],
         "fired": [],
         "status": "open",
         "escalate_to": {"email": "zhaoliu@ourcompany.com"}},
    ],
    "minutes": "# 需求评审会议纪要\n\n## 主要决议\n\n- 确认 UI 设计\n- 申请支付\n- 完成开发\n",
}


class TestMinutesWord(unittest.TestCase):
    """会议纪要 Word 导出"""

    def setUp(self):
        from export_reports import export_minutes_to_word
        self.fn = export_minutes_to_word
        self.data = SAMPLE_DATA

    def test_word_generated(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "m.docx")
            r = self.fn(self.data, out)
            self.assertIn("file", r)
            self.assertGreater(os.path.getsize(r["file"]), 1000)

    def test_word_chinese_font(self):
        from docx import Document
        from docx.oxml.ns import qn
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "m.docx")
            self.fn(self.data, out)
            doc = Document(out)
            style = doc.styles["Normal"]
            rpr = style.element.find(qn("w:rPr"))
            rfonts = rpr.find(qn("w:rFonts"))
            self.assertIsNotNone(rfonts)
            ea = rfonts.get(qn("w:eastAsia"))
            self.assertIn(ea, ("宋体", "微软雅黑", "Microsoft YaHei"))

    def test_word_tables_with_action_items(self):
        from docx import Document
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "m.docx")
            self.fn(self.data, out)
            doc = Document(out)
            # 至少有会议信息表 + 行动项表 + 提醒表
            self.assertGreaterEqual(len(doc.tables), 2)


class TestFollowupWord(unittest.TestCase):
    """跟进看板 Word 导出"""

    def setUp(self):
        from export_reports import export_followup_to_word
        self.fn = export_followup_to_word
        self.data = SAMPLE_DATA

    def test_followup_word_generated(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "f.docx")
            r = self.fn(self.data, out)
            self.assertIn("file", r)


class TestFollowupExcel(unittest.TestCase):
    """跟进看板 Excel 导出"""

    def setUp(self):
        from export_reports import export_followup_to_excel
        self.fn = export_followup_to_excel
        self.data = SAMPLE_DATA

    def test_excel_has_status_sheets(self):
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "f.xlsx")
            r = self.fn(self.data, out)
            self.assertIn("file", r)
            wb = load_workbook(r["file"])
            # 至少应有：跟进总览 + 进行中 + 已逾期 + 团队排名
            self.assertIn("跟进总览", wb.sheetnames)
            self.assertIn("进行中", wb.sheetnames)
            self.assertIn("已逾期", wb.sheetnames)
            self.assertIn("团队排名", wb.sheetnames)

    def test_excel_status_coloring(self):
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "f.xlsx")
            r = self.fn(self.data, out)
            wb = load_workbook(r["file"])
            # 进行中 sheet 第 2 行应有浅蓝底色
            ws = wb["进行中"]
            cell = ws.cell(2, 1)
            self.assertIsNotNone(cell.fill.fgColor.rgb,
                                 "状态 sheet 单元格应有底色")

    def test_excel_team_ranking_top3(self):
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "f.xlsx")
            r = self.fn(self.data, out)
            wb = load_workbook(r["file"])
            ws = wb["团队排名"]
            # Top 1 应该有金色
            self.assertEqual(ws.cell(2, 1).fill.fgColor.rgb, "00FFD700",
                             "Top 1 应有金色")

    def test_excel_freeze_panes(self):
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "f.xlsx")
            r = self.fn(self.data, out)
            wb = load_workbook(r["file"])
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                if ws.max_row > 1:
                    # 跟进总览表格从第 4 行开始（A5 冻结），其他 sheet 从第 2 行（A2）
                    expected = "A5" if sheet_name == "跟进总览" else "A2"
                    self.assertEqual(ws.freeze_panes, expected,
                                     f"{sheet_name} 应冻结 {expected}")


class TestPDF(unittest.TestCase):
    """PDF 导出"""

    def test_minutes_pdf_chinese(self):
        from export_reports import export_minutes_to_pdf
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "m.pdf")
            r = export_minutes_to_pdf(SAMPLE_DATA, out)
            self.assertIn("file", r)
            import pdfplumber
            with pdfplumber.open(r["file"]) as pdf:
                text = "\n".join(p.extract_text() or "" for p in pdf.pages)
                self.assertIn("会议", text, "PDF 应包含中文")
                self.assertIn("需求评审", text, "PDF 应包含会议主题")

    def test_followup_pdf_chinese(self):
        """v1.7：跟进看板 PDF 独立渲染——标题'跟进看板'、含提醒明细与触发进度列，
        不再误用纪要模板（旧版标题'会议纪要'且状态列丢失）"""
        from export_reports import export_followup_to_pdf
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "f.pdf")
            r = export_followup_to_pdf(SAMPLE_DATA, out)
            self.assertIn("file", r)
            import pdfplumber
            with pdfplumber.open(r["file"]) as pdf:
                text = "\n".join(p.extract_text() or "" for p in pdf.pages)
                self.assertIn("跟进看板", text)
                self.assertIn("交付提醒明细", text)
                self.assertIn("已逾期", text)
                self.assertNotIn("会议纪要", text)


class TestPPT(unittest.TestCase):
    """PPT 导出"""

    def test_minutes_ppt_chinese_chart(self):
        from export_reports import export_minutes_to_ppt
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "m.pptx")
            r = export_minutes_to_ppt(SAMPLE_DATA, out)
            self.assertIn("file", r)
            self.assertGreater(r["slides"], 1)
            # 图表字体验证
            with zipfile.ZipFile(r["file"]) as z:
                chart_xmls = [n for n in z.namelist()
                              if "chart" in n.lower() and n.endswith(".xml")]
                if chart_xmls:
                    xml = z.read(chart_xmls[0]).decode("utf-8", errors="ignore")
                    self.assertIn("Microsoft YaHei", xml,
                                  "PPT 图表 XML 应包含中文字体")
                    self.assertIn('val="eastAsia"', xml,
                                  "PPT 图表 XML 应包含 hint=eastAsia")


class TestReviewWord(unittest.TestCase):
    """审核报告 Word 导出"""

    def test_review_word_with_data(self):
        from export_reports import export_review_to_word
        data = {
            "review": {
                "summary": "整体通过，有 2 处需改进",
                "score": 85,
                "sections": [
                    {
                        "title": "文稿审核",
                        "score": 90,
                        "findings": ["用词规范", "无错别字"],
                        "suggestions": ["可增加图表说明"],
                    },
                ],
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "r.docx")
            r = export_review_to_word(data, out, "审核项目")
            self.assertIn("file", r)
            from docx import Document
            doc = Document(r["file"])
            self.assertGreater(len(doc.paragraphs), 0)


class TestCLI(unittest.TestCase):
    """CLI 端到端测试"""

    def test_cli_demo_generates_all(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.join(tmp, "demo")
            r = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "export_reports.py"),
                 "--demo", "--output", base],
                capture_output=True, text=True, cwd=str(ROOT),
            )
            self.assertEqual(r.returncode, 0, f"stderr: {r.stderr}")
            # 应生成 8 个文件
            expected = [
                f"{base}_会议纪要.docx", f"{base}_会议纪要.pdf", f"{base}_会议纪要.pptx",
                f"{base}_跟进看板.docx", f"{base}_跟进看板.pdf", f"{base}_跟进看板.xlsx",
                f"{base}_审核报告.docx", f"{base}_审核报告.pdf",
            ]
            for f in expected:
                self.assertTrue(os.path.exists(f), f"未生成: {f}")


class TestExcelFonts(unittest.TestCase):
    """Excel 字体验证"""

    def test_excel_uses_chinese_fonts(self):
        """验证 Excel 使用中文字体"""
        from export_reports import export_followup_to_excel
        from openpyxl import load_workbook

        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "fonts.xlsx")
            r = export_followup_to_excel(SAMPLE_DATA, out)
            self.assertIn("file", r)

            wb = load_workbook(r["file"])
            # 检查跟进总览 sheet 的标题字体
            ws = wb["跟进总览"]
            title_cell = ws.cell(1, 1)
            self.assertIn(title_cell.font.name, ["Microsoft YaHei", "宋体"],
                         "标题应使用中文字体")

            # 检查进行中 sheet 的表头字体
            ws = wb["进行中"]
            header_cell = ws.cell(1, 1)
            self.assertIn(header_cell.font.name, ["Microsoft YaHei", "宋体"],
                         "表头应使用中文字体")

            # 检查数据行字体
            data_cell = ws.cell(2, 2)
            self.assertIn(data_cell.font.name, ["Microsoft YaHei", "宋体"],
                         "数据行应使用中文字体")


class TestWordTableFonts(unittest.TestCase):
    """Word 表格字体验证"""

    def test_word_table_header_font(self):
        """验证 Word 表格表头使用标题字体"""
        from export_reports import export_minutes_to_word
        from docx import Document
        from docx.oxml.ns import qn

        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "table_fonts.docx")
            r = export_minutes_to_word(SAMPLE_DATA, out)
            self.assertIn("file", r)

            doc = Document(r["file"])
            # 找到第一个表格
            self.assertGreater(len(doc.tables), 0, "应有表格")
            table = doc.tables[0]

            # 检查表头行的字体
            header_row = table.rows[0]
            for cell in header_row.cells:
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:
                        rpr = run._element.find(qn("w:rPr"))
                        if rpr is not None:
                            rfonts = rpr.find(qn("w:rFonts"))
                            if rfonts is not None:
                                ea = rfonts.get(qn("w:eastAsia"))
                                self.assertIn(ea, ["Microsoft YaHei", "宋体"],
                                             "表头应设置 eastAsia 字体")
                                break
                    break
                break


class TestPPTChartFonts(unittest.TestCase):
    """PPT 图表字体验证"""

    def test_ppt_chart_font_settings(self):
        """验证 PPT 图表字体设置正确"""
        from export_reports import export_minutes_to_ppt

        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "chart_fonts.pptx")
            r = export_minutes_to_ppt(SAMPLE_DATA, out)
            self.assertIn("file", r)

            # 检查图表 XML 中的字体设置
            with zipfile.ZipFile(r["file"]) as z:
                chart_xmls = [n for n in z.namelist()
                              if "chart" in n.lower() and n.endswith(".xml")]
                if chart_xmls:
                    xml = z.read(chart_xmls[0]).decode("utf-8", errors="ignore")
                    # 验证中文字体设置
                    self.assertIn("Microsoft YaHei", xml,
                                  "图表应包含 Microsoft YaHei 字体设置")
                    # 验证字体提示
                    self.assertIn('val="eastAsia"', xml,
                                  "图表应包含 eastAsia 字体提示")


class TestPDFFontFallback(unittest.TestCase):
    """PDF 字体回退验证"""

    def test_pdf_font_registration(self):
        """验证 PDF 字体注册成功"""
        from export_reports import _register_pdf_fonts

        font = _register_pdf_fonts()
        # 应该成功注册一个中文字体
        self.assertNotEqual(font, "Helvetica",
                           "应成功注册中文字体，而不是回退到 Helvetica")


if __name__ == "__main__":
    unittest.main()
