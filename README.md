# 腾讯会议甲方沟通跟进

<a id="top"></a>

![封面：腾讯会议 甲方跟进 — Tencent Meeting Follow-up](assets/cover.png)

> **中文** · 腾讯会议甲方跟进：会前需求采集、会议通知、实时转录（方言 / 外语翻译）、纪要生成与跟进提醒，17 个 MCP 工具
>
> **English** · Tencent Meeting client follow-up: requirement intake, invites, live transcription with dialect and foreign-language translation, minutes and reminders; 17 MCP tools

**Start here / 从这里开始** · [⚡ Quickstart / 30 秒上手](#quickstart) · [English](#english) · [Download ZIP / 下载](https://github.com/xiaciyiding24/tencent-meeting-followup/releases/latest/download/tencent-meeting-followup.zip) · [All 29 Skills / 全部合集](https://github.com/xiaciyiding24/xiaciyiding24)

**中文** · [English](#english)

---

<!-- quickstart:start -->
## ⚡ 30 秒上手 · 30-second quickstart

**1. 让 Agent 自己装（推荐）**：把本仓库链接发给支持 `SKILL.md` 的 Agent（Claude Code / Codex / WorkBuddy 等），直接说：

> 帮我安装这个 Skill：https://github.com/xiaciyiding24/tencent-meeting-followup。阅读 SKILL.md 后，用腾讯会议甲方跟进，把这次会议内容整理成纪要并拆出待办。

**Let your Agent install it (English)**: send this repo URL to a `SKILL.md`-compatible Agent and say:

> Install this skill: https://github.com/xiaciyiding24/tencent-meeting-followup. Read SKILL.md and help me with my first task.

**2. 下载 ZIP / Download ZIP**

[![Download ZIP](https://img.shields.io/badge/Download_ZIP-2ea44f?style=for-the-badge&logo=github&logoColor=white)](https://github.com/xiaciyiding24/tencent-meeting-followup/releases/latest/download/tencent-meeting-followup.zip) [![All 29 Skills](https://img.shields.io/badge/All_29_Skills-0969da?style=for-the-badge&logo=github&logoColor=white)](https://github.com/xiaciyiding24/xiaciyiding24)

⭐ [喜欢就点个 Star / Star this repo](https://github.com/xiaciyiding24/tencent-meeting-followup/stargazers) — 你的 Star 会帮助更多人发现这个 Skill。/ Your star helps more people discover it.

解压后，把仓库根目录（`SKILL.md` 所在处）放进 Agent 的 Skills 目录；也可以从命令行安装：

```bash
# 一条命令安装（推荐，自动识别 SKILL.md）/ one-command install via skills CLI
npx skills@latest add xiaciyiding24/tencent-meeting-followup
# 或者 / or clone the repo
git clone https://github.com/xiaciyiding24/tencent-meeting-followup.git
```

**English**: unzip the download and put the repository root (where `SKILL.md` lives) into your Agent’s skills directory, or run the git clone command above.

**环境 / Requires**：Python · 17 MCP tools · optional DeepSeek key · [完整说明 / Docs ↓](#english) · [回到顶部 / Top ↑](#top)
<!-- quickstart:end -->

---
> v1.7 三大升级（MCP stdio 服务 17 工具接入；AI 纪要洞察引擎 5 类模板 DeepSeek 可选；全面审查修复 14 处问题）
>
> v1.6.1 修复与优化（超期通知发送失败自动重试；企微 XML 消息去重修复；审核报告 PDF 独立渲染；导出文件名含点号不再误截断；提醒轮询支持 `--project` 过滤）
>
> v1.6 项目健康看板 + 安全加固（project_dashboard.py 一屏总览全部项目；企微回调防穿越/防重放/去重；转录支持飞书妙记/讯飞听见）
>
> v1.5.1 提醒轮询加固（check_reminders.py：`--json` 结构化输出 + 超期通知去重，不再重复轰炸）
>
> v1.5 新增行情异动监控（A 股量比/换手率/主力资金三维量化评分，东财主源+腾讯备源自动降级）
>
> v1.4 新增多格式报告导出（Word/PDF/Excel/PPT，中文字体双设置 + 真表格 + 斑马纹 + 图表字体）
>
> 把一次甲方腾讯会议从"会前采集"到"交付审核"全流程串起来的 AI 助手。

## 5 分钟快速上手

### 第一步：检查环境（30 秒）

```bash
python scripts/setup_check.py
```

这个命令会检测 Python 依赖、企微凭证、腾讯云凭证、邮件凭证四项。**缺什么补什么，不少功能不需要全部配齐也能用。**

### 第二步：说出你的需求

直接对着 AI 说人话即可，不需要记命令：

| 你想做什么 | 直接说 |
|-----------|--------|
| 整理甲方需求 | "帮我从邮件整理下周和 ABC 科技的需求评审会" |
| 发会议通知 | "给参会人发腾讯会议通知" |
| 转录会议录音 | "把这段会议录音转成文字" |
| 出会议纪要 | "出个会议纪要 Word 发给参会人" |
| 排跟进日历 | "排个交付跟进日历，提前 24 小时提醒" |
| 审核交付材料 | "审核下这份公告稿" / "检查下这批代码" |
| 看全部项目状况 | "看看所有项目的健康状况" |
| 盯行情异动 | "盯一下 600000 和 300750 的异动" |

### 第三步：按 AI 引导走完流程

AI 会自动检测你在哪个阶段，按流程引导你。每次完成后会提示下一步做什么。

---

## 六阶段工作流

```
Phase 1 ──→ Phase 2 ──→ Phase 3 ──→ Phase 4 ──→ Phase 5 ──→ Phase 6
会前采集    会议通知    实时转录    会后纪要    跟进日历    项目审核
```

每阶段产出自动存到 `meetings/<项目名>/`，跨天、跨阶段不丢数据。

---

## 环境要求（按需配置）

**不要求全部配齐**，每个阶段有降级路径（见下方能力表）。

### 必装（Python 依赖）
```bash
pip install python-docx python-pptx icalendar requests openpyxl reportlab
```

### 按需选装

| 你需要什么功能 | 需要配什么 | 不配的降级方案 |
|--------------|-----------|---------------|
| 发邮件 | `EMAIL_SMTP_HOST` 等 4 个环境变量 | 改发企微，或手动复制发送 |
| 发企业微信 | `WECOM_CORP_ID` 等 3 个环境变量 | 改发邮件，或手动复制发送 |
| 会议语音转文字 | `TENCENTCLOUD_SECRETID` + `SECRETKEY` | 用户手动上传转录文本 |
| 媒体内容安全审核 | `TENCENTCLOUD_SECRETID` + `SECRETKEY` | 人工 checklist |
| 代码自动 lint | `ruff` / `bandit` / `semgrep` | agent 人工审查 |
| 企微消息自动采集 | 部署 `wecom_callback.py` | 手动粘贴消息 |

### 环境变量快速设置

**Windows PowerShell:**
```powershell
# 邮件（QQ邮箱示例）
setx EMAIL_IMAP_HOST "imap.qq.com"
setx EMAIL_SMTP_HOST "smtp.qq.com"
setx EMAIL_USER "your@qq.com"
setx EMAIL_PASSWORD "授权码（非登录密码）"

# 企业微信
setx WECOM_CORP_ID "ww..."
setx WECOM_AGENT_ID "1000002"
setx WECOM_SECRET "..."

# 腾讯云（语音转文字/内容审核）
setx TENCENTCLOUD_SECRETID "AKID..."
setx TENCENTCLOUD_SECRETKEY "..."
```

**macOS / Linux:**
```bash
export EMAIL_IMAP_HOST="imap.qq.com"
# ... 同上格式
```

---

## 常见使用场景

### 场景 1：全新甲方会议（完整六阶段）

```
你：「下周要和 ABC 科技开需求评审会，帮我准备下」
AI：  → 读邮件/企微整理甲方需求
     → 让你确认会议日期和参会人
     → 生成并发送腾讯会议通知

你：「会议马上开始，帮我转录」
AI：  → 确认合规（已征得同意）
     → 实时转录会议为文字

你：「出个纪要 Word 发给所有人」
AI：  → 提取议题/决议/待办
     → 生成 minutes.docx
     → 预览确认后发送

你：「排个跟进日历，李四的方案下周五交」
AI：  → 生成 followup.ics + reminders.json
     → 告诉你如何配定时提醒

你：「审核下李四交的方案公告稿」
AI：  → 检查错别字/敏感词/合规
     → 生成审核报告
```

### 场景 2：仅会议转录 + 纪要（Phase 3+4）

```
你：「把这段录音转成文字，然后出个中文纪要」
AI：  → 事后转录 → 提取要点 → 生成纪要
```

### 场景 3：仅审核交付材料（Phase 6）

```
你：「检查下这批 Python 代码有没有安全问题」
AI：  → 识别语言 → 运行 bandit + agent 审查 → 审核报告
```

### 场景 4：查看跟进看板

```bash
python scripts/check_reminders.py --meetings-dir ./meetings --board
```

### 场景 5：项目健康看板（v1.6 新增）

```bash
# 一屏总览全部项目：阶段进度 + 逾期/即将到期待办 + 行动项完成率
python scripts/project_dashboard.py --dir ./meetings

# 导出 Markdown 存档 / JSON 程序化接入
python scripts/project_dashboard.py --markdown --output board.md
python scripts/project_dashboard.py --json
```

与 `--board` 的分工：`check_reminders.py --board` 看逐条提醒的轮询进度，`project_dashboard.py` 看项目整体健康度（红黄绿分级）。

### 场景 6：行情异动监控（v1.5 新增）

```bash
# 快速监控几只个股（量比/换手率/主力资金三维评分）
python scripts/market_monitor.py --watch 600000,000001,300750

# 告警落盘 + 定时巡检（退出码 1 = 触发告警）
python scripts/market_monitor.py --watchlist ./market-monitor/watchlist.json \
    --alerts ./market-monitor/alerts.jsonl
```

甲方是上市公司时特别适合：会前跑一次当背景速览，报告文本可直接用邮件/企微通道下发。详见 `references/market-monitor.md`。

---

## 文件结构

```
tencent-meeting-followup/
├── SKILL.md                 # AI 执行手册（路由+工作流）
├── README.md                # 本文件（用户教程）
├── scripts/
│   ├── check_reminders.py   # 定时提醒轮询脚本
│   ├── wecom_callback.py    # 企微消息回调接收
│   ├── setup_check.py       # 一键环境检测
│   ├── transcribe_helper.py # 转录辅助脚本
│   ├── export_reports.py    # 多格式报告导出（v1.4）
│   ├── market_monitor.py    # 行情异动监控（v1.5）
│   ├── project_dashboard.py # 项目健康看板（v1.6）
│   ├── ai_insight_engine.py # AI 纪要洞察引擎（v1.7）
│   ├── mcp_server.py        # MCP stdio 服务（v1.7）
│   └── code_review_helper.py # 代码审核辅助脚本
├── references/              # 各阶段详细参考
│   ├── detection.md         # 环境检测与能力矩阵
│   ├── phase-1-premeeting.md
│   ├── phase-2-notification.md
│   ├── phase-3-transcription.md
│   ├── phase-4-minutes.md
│   ├── phase-5-followup.md
│   ├── phase-6-review.md
│   ├── wecom-api.md
│   ├── tencent-asr-api.md
│   ├── email-and-calendar.md
│   └── market-monitor.md    # 行情监控（v1.5）
├── tests/                   # 回归测试
└── meetings/                # 项目数据（按项目分目录，包内示例已平铺）
    ├── example-project-requirements.json   # 示例项目六阶段数据
    ├── example-project-attendees.json
    ├── example-project-transcript.txt
    ├── example-project-action-items.json
    ├── example-project-reminders.json
    └── example-project-project-state.json
```

---

## 辅助脚本一览

| 脚本 | 用途 | 怎么跑 |
|------|------|--------|
| `setup_check.py` | 一键检测四项环境 | `python scripts/setup_check.py` |
| `check_reminders.py` | 扫描到期提醒并发送（超期通知发送成功才记去重，失败自动重试） | 配 cron/定时任务，每天跑；程序化接入加 `--json`；v1.6.1 起可 `--project` 只扫指定项目 |
| `wecom_callback.py` | 接收企业微信回调消息 | 部署到服务器，配置企微回调 URL |
| `transcribe_helper.py` | 辅助转录（环境检测+参数引导） | `python scripts/transcribe_helper.py check` |
| `code_review_helper.py` | 辅助代码审核（工具检测+运行） | `python scripts/code_review_helper.py check` |
| `export_reports.py` | **v1.4 新增** 多格式报告导出（会议纪要/跟进看板/审核报告 → Word/PDF/Excel/PPT） | `python scripts/export_reports.py ./meetings/<id> [--type minutes\|followup\|review] [--format docx\|pdf\|xlsx\|pptx]` |
| `market_monitor.py` | **v1.5 新增** 行情异动监控（量比/换手率/主力资金量化评分，东财+腾讯双源自动降级） | `python scripts/market_monitor.py --watch 600000,000001 [--json] [--alerts alerts.jsonl]` |
| `project_dashboard.py` | **v1.6 新增** 项目健康看板（只读聚合阶段进度/逾期待办/完成率/审核记录，红黄绿分级） | `python scripts/project_dashboard.py [--dir ./meetings] [--json \| --markdown] [--output 路径]` |
| `ai_insight_engine.py` | **v1.7 新增** AI 纪要洞察引擎（5 类提示词模板：纪要提取/行动项/需求采集/文稿审核/跟进周报；DeepSeek 可选直出，无 key 降级为提示词） | `python scripts/ai_insight_engine.py --list-templates`；`--template minutes-extract --input transcript.txt [--run]` |
| `mcp_server.py` | **v1.7 新增** MCP stdio 服务（17 个工具封装全部脚本能力，供 Qoder/Claude 等 MCP 客户端直接调用） | 客户端配置 `command: python, args: ["scripts/mcp_server.py"]`；自检 `python scripts/mcp_server.py --check` |

---

## 版本

- v1.7.0 (2026-10-04)：🚀 **MCP 服务 + AI 洞察引擎 + 全面审查加固** — 新增 `mcp_server.py`（stdio MCP 服务，17 个工具覆盖环境检测/转录/提醒/看板/导出/行情/代码审核/AI 洞察，提醒类默认 dry-run，含子进程端到端协议测试）；新增 `ai_insight_engine.py`（纪要提取/行动项识别/需求采集/文稿审核/跟进周报 5 类提示词模板，`DEEPSEEK_API_KEY` 就绪时 API 直出，否则降级为提示词交 agent 执行，纯标准库）；全面审查修复 14 处：PPT 行动项页永远空白（run.text 未赋值）、缺 status 待办提醒静默失效（统一按 open）、停牌股行情报告格式化崩溃（change_pct=None）、跟进看板 PDF 误用纪要模板丢状态列（独立渲染含触发进度）、GBK/BOM 转录文本裸 traceback、aware/naive 时间混比提前整个时区触发提醒（先换算再剥 tz）、export 无参运行 TypeError、save 文件占用异常防护、market `--json` stdout 被提示污染+单只失败短路告警退出码、run_tool"无问题"误占 error 槽、能力矩阵按阶段判级（Phase 3/4 不再被全量依赖误报降级）、wecom 请求体 128KB 上限+空容差配置不再关闭防重放+`?project=<id>` 按项目落库、看板坏数据单条隔离+完成率封顶、`--json`/`--board`/`--now` 边界全路径纯 JSON、全角冒号与 >=100h 时间戳兼容；新增 69 例测试（全量 298 passed）
- v1.6.1 (2026-08-25)：🔧 **修复与优化** — `check_reminders.py`：超期通知发送失败不再误写 `escalated_at`（下次自动重试）+ 单条提醒坏时间格式隔离不影响其他提醒（兼容纯日期 due）+ 新增 `--project` 项目过滤；`wecom_callback.py`：修复企微 XML 消息 MsgId 去重完全失效（键名 `msgid` 兼容）+ PKCS#7 填充合法性校验；`export_reports.py`：审核报告 PDF 独立渲染（此前审核内容丢失）+ 项目名/路径含点号不再误截断输出文件名 + Excel 统计缺 status 字段按 open 计数；`setup_check.py`：企微回调可选依赖（flask/pycryptodome）与必装依赖分开检测；`market_monitor.py`：`--save-watchlist` 未配 `--watchlist` 时用默认路径；新增 24 例回归测试（全量 229 passed）
- v1.6.0 (2026-08-19)：📊 **项目健康看板 + 安全加固** — 新增 `project_dashboard.py`（只读聚合全部项目的六阶段进度/逾期与 7 天内到期待办/行动项完成率/审核记录，终端/JSON/Markdown 输出，损坏文件隔离）；`wecom_callback.py` 安全加固（project_id 白名单消毒防路径穿越、timestamp 防重放（容差可调）、MsgId 去重不重复落库、XML 消息字段解析）；`transcribe_helper.py` 新增飞书妙记/讯飞听见导出格式自动探测与标准化（`--list-formats`）；`setup_check.py` 补齐 reportlab（PDF 导出）依赖检测；修复 win32 下 lint 工具输出乱码与 semgrep 超时过短；新增 108 例回归测试（全量 205 passed，7 个脚本全覆盖）
- v1.5.1 (2026-08-18)：🔧 **提醒轮询加固** — `check_reminders.py` 落地 `--json` 程序化输出（events/errors 结构，日志静默）；超期通知只在状态翻转时发一次（`escalated_at` 去重，修复定时任务重复轰炸）；修复无 due 字段时的变量引用隐患；清理仓库遗留临时文件；新增 15 例回归测试（全量 97 passed）
- v1.5.0 (2026-08-18)：📈 **行情异动监控** — 新增 `market_monitor.py`：A 股量比/换手率/主力资金三维量化评分（综合分 = 量比×0.30 + 换手×0.25 + 资金×0.45）；东财主源（含 push2delay 镜像+重试）+ 腾讯备源自动降级；watchlist 持久化 + 告警 JSONL 落盘 + 阈值自定义（新增 `to_cold` 冷清线，适配大盘蓝筹）；报告可复用邮件/企微通道；真实行情联调通过；测试 65 例
- v1.4.0 (2026-07-28)：🎨 **多格式报告导出** — 新增 `export_reports.py` 支持会议纪要 / 跟进看板 / 审核报告导出为 Word/PDF/Excel/PPT；中文字体双设置（Calibri + 宋体/微软雅黑）；真表格斑马纹 + 表头深蓝底白字；Excel 状态染色 + 团队排名（带金银铜）+ 冻结；PPT 图表中文字体注入；测试 0→13
- v1.3.0 (2026-07)：跨 Skill 联动（tencent-meeting-OCR）
- v1.0.0 (2026-07)：初版，六阶段全流程 + 7 个工具脚本

---

## 常见问题

**Q: 没有腾讯云 API 密钥能用 Phase 3（转录）吗？**
A: 能。用户手动上传转录文本（腾讯会议自带转写、飞书妙记、讯飞听见等导出的 txt），`transcribe_helper.py format` 会自动探测格式并标准化（v1.6 起原生支持飞书妙记/讯飞听见），AI 再继续。

**Q: 怎么把本技能接入 MCP 客户端（Qoder/Claude 等）？**
A: 在 MCP 配置里添加 stdio 服务：`command: python`，`args: ["<技能目录>/scripts/mcp_server.py", "--meetings-dir", "./meetings"]`。运行 `python scripts/mcp_server.py --check` 可自检 17 个工具清单。AI 类工具在无 `DEEPSEEK_API_KEY` 时自动降级返回提示词，不影响使用。

**Q: AI 洞察引擎会上传会议内容吗？**
A: 只有显式 `--run` 且配置了 `DEEPSEEK_API_KEY` 时才调用 DeepSeek API；默认模式只在本地渲染提示词，不发送任何数据。敏感会议可让当前对话的 agent 直接使用提示词完成提取。

**Q: 没有企微怎么发通知？**
A: 改发邮件。两者都没有就生成预览文件，手动复制发送。

**Q: 代码审核能替代专业 Code Review 吗？**
A: 不能。它做的是基础检查（硬编码密钥、SQL 注入、lint 规范），不替代人工审查和测试。

**Q: 转录的文件会怎么处理？**
A: 音频通过腾讯云 ASR 处理；敏感会议建议使用腾讯会议自带录制+转写，不走外部 API。

---

## 合规提示

- 录音/转录前必须征得全体参会人同意
- 企业微信仅限企业内部合规使用
- 对外发送前强制预览确认
- 审核结论仅作内部参考，最终交付由人工确认
## English

**End-to-end client-communication follow-up for Tencent Meeting.** Requirement intake from email and WeCom messages; meeting invites with time/agenda/attendees/join links; real-time transcription with dialect and foreign-language translation; post-meeting minutes in text/Word/PPT; follow-up calendars and scheduled reminders with deliverables, dates and acceptance criteria.

<p align="right"><sub><a href="#top">↑ 中文 / Back to top</a></sub></p>

---



## 使用边界 / Usage boundaries

- **中文**：请先阅读 `SKILL.md` 与仓库内的 `references/`；核验输入、来源、假设与输出，再用于实际决策。涉及外部发送、提交、付款、投资或隐私数据时，最终操作由用户确认。
- **English**: Read `SKILL.md` and the repository references first. Verify inputs, sources, assumptions and outputs before acting. For external messages, submissions, payments, investments or private data, the user should make the final decision.

## License / 许可

MIT License © 2026 xiaciyiding24 · 可自由使用、复制、修改、合并、发布、分发、再许可及销售，须保留版权与许可声明。见 [LICENSE](LICENSE)。

<p align="right"><sub><a href="#top">↑ 中文 / Back to top</a></sub></p>
