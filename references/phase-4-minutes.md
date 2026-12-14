# Phase 4: 会后纪要生成与下发

## 目标

根据 Phase 3 的转录文本，由 agent 提取议题、讨论要点、决议、待办（含责任人与截止日），按要求生成**纯文本 / Word / PPT** 会议纪要，并通过邮件和企业微信发送给所有参会人。

## 输入

- `transcript.txt`（Phase 3 产出）
- `requirements.json`（议题、参会人、会前准备事项）
- `attendees.json`（收件人）
- `meeting.json`（会议时间，用于纪要抬头）
- 用户指定：输出格式（text/word/ppt，可多选，默认 word）、发送渠道（邮件/企微/都发）
- 能力矩阵：PY_DEPS_READY（docx/pptx）、EMAIL_AUTH_OK、WECOM_AUTH_OK

## 产出

- `./meetings/<project-id>/minutes.{txt|docx|pptx}`（按用户选的格式生成）
- `./meetings/<project-id>/minutes-dispatch.json` -- 发送回执
- 更新 `project-state.json` 的 `phase-4` 完成时间戳

## 工作流

### 4.1 纪要内容提取（agent 完成）

agent 通读 `transcript.txt`，结合 `requirements.json` 的议题，提取以下结构化内容。**这是 agent 的智力任务。**

提取结构：

| 字段 | 说明 |
|---|---|
| `meeting_header` | 会议主题、时间、地点（腾讯会议号）、主持人、参会人、记录人 |
| `agenda_discussed` | 实际讨论的议题列表（可能与会前议题有出入，以实际为准） |
| `key_points` | 每个议题下的讨论要点（按议题分组，每点 1-2 句） |
| `decisions` | 明确达成的决议（"决定..."、"确认..."、"采纳..."） |
| `action_items` | 待办事项，每条含：内容、责任人、截止日、考核标准（若会上提及） |
| `open_issues` | 未决问题/需下次讨论的事项 |
| `next_meeting` | 下次会议时间/议题（若会上约定） |

**提取要点**：
- 决议必须有明确依据（引用 transcript 时间戳，如"决定采用方案B [00:23:15]"）
- 责任人必须是参会人名单中的人，无法对应时标 `[待确认]`
- 截止日用绝对日期，从"下周三""月底"等表述结合会议日期推算
- 待办的考核标准若会上未明确，留空并在纪要末尾标注"需补充考核标准"
- 方言/外语段落以译文为准整理，原文备注

### 4.2 按格式生成纪要

#### 纯文本 minutes.txt

```
==============================
{会议主题} 会议纪要
会议时间：{start_time} - {end_time}
腾讯会议：{meeting_code}（{join_url}）
主持人：{host}   记录人：ZCode 自动生成
参会人员：{attendees 列表}
==============================

一、讨论议题与要点

【议题1：{议题名}】
- 要点1
- 要点2

【议题2：...】
...

二、决议
1. {决议1}  [依据 00:23:15]
2. ...

三、待办事项
| 序号 | 内容 | 责任人 | 截止日 | 考核标准 |
|---|---|---|---|---|
| 1 | ... | 张三 | 2026-07-25 | ... |

四、未决问题
1. ...

五、下次会议
{next_meeting 或 "待定"}
```

#### Word minutes.docx（python-docx）

```python
from docx import Document
from docx.shared import Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH

def build_minutes_docx(data, out_path):
    doc = Document()
    # 标题
    h = doc.add_heading(data["meeting_topic"], level=0)
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER
    # 抬头信息表
    doc.add_paragraph(f"会议时间：{data['time_range']}")
    doc.add_paragraph(f"腾讯会议：{data['meeting_code']}（{data['join_url']}）")
    doc.add_paragraph(f"主持人：{data['host']}    参会人员：{data['attendees_str']}")
    # 议题
    doc.add_heading("一、讨论议题与要点", level=1)
    for ag in data["agenda_discussed"]:
        doc.add_heading(f"【{ag['topic']}】", level=2)
        for pt in ag["points"]:
            doc.add_paragraph(pt, style="List Bullet")
    # 决议
    doc.add_heading("二、决议", level=1)
    for i, d in enumerate(data["decisions"], 1):
        doc.add_paragraph(f"{i}. {d['text']}  [依据 {d['ref']}]", style="List Number")
    # 待办表
    doc.add_heading("三、待办事项", level=1)
    tbl = doc.add_table(rows=1, cols=5)
    tbl.style = "Light Grid Accent 1"
    for i, h in enumerate(["序号","内容","责任人","截止日","考核标准"]):
        tbl.rows[0].cells[i].text = h
    for idx, a in enumerate(data["action_items"], 1):
        row = tbl.add_row().cells
        row[0].text, row[1].text, row[2].text, row[3].text, row[4].text = \
            str(idx), a["content"], a["owner"], a["due"], a.get("criteria","")
    doc.add_heading("四、未决问题", level=1)
    for i, q in enumerate(data["open_issues"], 1):
        doc.add_paragraph(f"{i}. {q}", style="List Number")
    doc.save(out_path)
```

#### PPT minutes.pptx（python-pptx）

每页一个议题，封面+议题页+决议页+待办页+结尾页。骨架：

```python
from pptx import Presentation
from pptx.util import Inches, Pt

def build_minutes_pptx(data, out_path):
    prs = Presentation()
    # 封面
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    slide.shapes.title.text = data["meeting_topic"]
    slide.placeholders[1].text = f"{data['time_range']}\n参会：{data['attendees_str']}"
    # 每议题一页
    for ag in data["agenda_discussed"]:
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = ag["topic"]
        body = s.placeholders[1].text_frame
        for i, pt in enumerate(ag["points"]):
            p = body.paragraphs[0] if i == 0 else body.add_paragraph()
            p.text = f"• {pt}"
    # 决议页
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "决议"
    body = s.placeholders[1].text_frame
    for i, d in enumerate(data["decisions"]):
        p = body.paragraphs[0] if i == 0 else body.add_paragraph()
        p.text = f"{i+1}. {d['text']}"
    # 待办页
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = "待办事项"
    # 用表格占位符或文本罗列
    tb = s.shapes.add_table(len(data["action_items"])+1, 5, Inches(0.5), Inches(1.5),
                            Inches(9), Inches(4)).table
    for i, h in enumerate(["序号","内容","责任人","截止日","考核标准"]):
        tb.cell(0, i).text = h
    for r, a in enumerate(data["action_items"], 1):
        tb.cell(r,0).text=str(r); tb.cell(r,1).text=a["content"]
        tb.cell(r,2).text=a["owner"]; tb.cell(r,3).text=a["due"]
        tb.cell(r,4).text=a.get("criteria","")
    prs.save(out_path)
```

### 4.3 发送前预览确认（强制）

> 对外发送不可撤销，发送前展示纪要正文摘要 + 收件人列表，用户确认后发送。

预览：纪要抬头、决议数、待办数、收件人（邮件 N 人 + 企微 N 人）、附件清单（生成的文件）。

### 4.4 发送

- **邮件**：`send_html_mail`，正文用纪要 HTML 渲染版，附件挂 `minutes.docx/pptx`。
- **企微**：
  - 文本消息发纪要摘要（抬头 + 决议 + 待办，控制在 2000 字内）
  - 文件消息发完整 `minutes.docx/pptx`（先 `upload_media` 换 media_id）
- 发送记录写 `minutes-dispatch.json`（结构同 Phase 2 的 notification.json）。

### 4.5 待办数据沉淀（供 Phase 5 使用）

把 `action_items` 单独写入 `./meetings/<project-id>/action-items.json`，供 Phase 5 生成跟进日历直接读取，避免重复解析。

```json
{
  "project_id": "...",
  "action_items": [
    {"id": 1, "content": "完成登录模块技术方案", "owner": "李四",
     "due": "2026-07-25", "criteria": "覆盖微信/账号/手机三种登录方式"}
  ]
}
```

## 退出条件（进入 Phase 5 的前置）

- [ ] 至少生成一种格式的 minutes 文件
- [ ] `action-items.json` 已写入（即使无待办也写空数组）
- [ ] 发送回执已记录（或用户选择"仅生成不发送"）

## 降级路径

- 缺 `python-docx`：Word 不可用，降级为纯文本或 PPT。
- 缺 `python-pptx`：PPT 不可用，降级为 Word 或纯文本。
- 两者都缺：仅生成 `minutes.txt`，提示用户安装库后可补生成。
- 无发送凭证：仅生成文件，`minutes-dispatch.json` 标注"未发送"，提示用户手动转发。
- transcript 质量差（识别错误多）：agent 在纪要中标注"本纪要基于自动转录，关键决议请以人工核对为准"，并提示用户校对。
