# Phase 5: 跟进日历与定时提醒

## 目标

从会议纪要的待办事项提取**交付内容、交付日期、责任人、考核标准**，生成 `.ics` 跟进日历发给相关人，并建立定时提醒机制，后续及时提请相关人员跟进项目。

## 输入

- `action-items.json`（Phase 4 产出）
- `attendees.json`（责任人联系方式）
- 用户指定：提醒提前量（默认交付前 24 小时 + 当天）、是否发送 .ics 给相关人
- 能力矩阵：PY_DEPS_READY（icalendar）、EMAIL_AUTH_OK

## 产出

- `./meetings/<project-id>/followup.ics` -- 跟进日历文件
- `./meetings/<project-id>/reminders.json` -- 轮询提醒计划
- `./meetings/<project-id>/calendar-dispatch.json` -- .ics 发送回执
- 更新 `project-state.json` 的 `phase-5` 完成时间戳

## 工作流

### 5.1 待办数据校验与补全

读取 `action-items.json`，对每条待办校验四要素（用户原始要求）：

| 要素 | 字段 | 缺失处理 |
|---|---|---|
| 交付内容 | `content` | 必填，缺失则跳过该条并警告 |
| 交付日期 | `due` | 必填，缺失则询问用户 |
| 责任人 | `owner` | 必填，缺失标 `[待确认]` |
| 考核标准 | `criteria` | 可选，缺失时提示用户补充（影响后续验收） |

若 `criteria` 普遍缺失，向用户提示：
> 检测到 N 条待办未填写考核标准。考核标准是后续验收的依据，建议补充。是否现在补充？（可逐条填写或跳过）

### 5.2 生成 .ics 跟进日历

调 `references/email-and-calendar.md` 第四节的 `build_followup_ics`。每个待办一个 VEVENT：

- `SUMMARY`: `[交付] {交付内容} - {责任人}`
- `DESCRIPTION`: 交付内容 + 考核标准 + 责任人 + 关联会议
- `DTSTART/DTEND`: 交付日当天（默认 09:00-10:00）
- `ATTENDEE`: 责任人邮箱（`mailto:` 形式）
- `ORGANIZER`: 我方项目负责人邮箱
- `VALARM`: 提前提醒
  - 默认 2 个 VALARM：交付前 24 小时 + 交付当天 09:00
  - 用户可自然语言指定（如"提前 48 小时 + 当天"）

写入 `followup.ics`。

### 5.3 发送 .ics 给相关人

- **邮件**：每条待办的 VEVENT 作为 .ics 附件发对应责任人邮箱；或汇总一个 .ics 发给所有责任人（用户选择，默认汇总）。
- **企微**：.ics 无法直接在企微展示，改发文本提醒卡片，含交付内容/日期/考核标准，并附 .ics 文件（`upload_media` + 文件消息）。
- 发送前预览确认（同 Phase 2/4）。

### 5.4 生成 reminders.json（轮询提醒计划）

`followup.ics` 的 VALARM 依赖用户日历客户端触发，**只能提醒到 .ics 的订阅者本人**。要主动提醒**相关责任人**（无论是否导入日历），需建立轮询计划，由 `scripts/check_reminders.py` 定时扫描并发送提醒。

#### reminders.json schema

```json
{
  "project_id": "abc-tech-需求评审",
  "reminders": [
    {
      "action_item_id": 1,
      "content": "完成登录模块技术方案",
      "owner": "李四",
      "email": "lisi@mycompany.com",
      "wecom_userid": "lisi",
      "due": "2026-07-25T09:00:00",
      "criteria": "覆盖微信/账号/手机三种登录方式",
      "remind_at": ["2026-07-24T09:00:00", "2026-07-25T09:00:00"],
      "fired": [],
      "status": "open",
      "escalate_to": {"email": "pm@mycompany.com", "wecom_userid": "pm"}
    }
  ],
  "updated_at": "2026-07-20T12:00:00"
}
```

- `remind_at`：提醒触发时间点数组；`fired` 记录已触发的时间点（避免重复发送）
- `status`：`open`/`done`/`overdue`
- `escalate_to`（可选）：超期时提醒的我方项目负责人联系方式；缺省时超期仅标记不发送

### 5.5 定时提醒轮询（scripts/check_reminders.py）

本 skill 附带可直接运行的轮询脚本 `scripts/check_reminders.py`：扫描 meetings 目录下所有项目的 `reminders.json`，对到期提醒通过邮件/企微发送，超期项标记 `overdue` 并提醒 `escalate_to`（**超期通知发送成功才写 `escalated_at` 去重，定时任务反复运行不会重复轰炸；发送失败不写标记，下次运行自动重试**（v1.6.1 修复））。触发语义：有联系方式但发送失败不记入 `fired`，下次运行自动重试；**无联系方式（unreachable）的提醒重试永远不会成功，记入 `fired` 防止日志刷屏**，待办仍保持 open 并正常参与超期判定。回写采用原子替换，中断不会写坏文件。时间解析宽容处理（v1.6.1）：`remind_at`/`due` 支持纯日期（如 `2026-07-25`，按当天 00:00 计），单条坏时间格式仅跳过该条并记入 `errors`，不影响同项目其他提醒。另支持 `--board` 全局跟进看板（只读汇总所有项目待办状态，不发送不回写）、`--json` 结构化输出（v1.5.1，日志静默，stdout 输出 `{now, fired_total, events[], errors[]}`，供程序化接入）与 `--project <名称>` 只扫指定项目（v1.6.1，可逗号分隔多个；无匹配时 `--json` 模式在 `errors` 中报告）。

```
# 手动运行一次
python3 <skill目录>/scripts/check_reminders.py --meetings-dir ./meetings
# 演练模式（只打印不发送、不回写）
python3 <skill目录>/scripts/check_reminders.py --meetings-dir ./meetings --dry-run
# 全局跟进看板（只读汇总，不发送）
python3 <skill目录>/scripts/check_reminders.py --meetings-dir ./meetings --board
# 结构化输出（v1.5.1，程序化接入；stdout 为 JSON，日志静默）
python3 <skill目录>/scripts/check_reminders.py --meetings-dir ./meetings --json
# 只扫指定项目（v1.6.1，可逗号分隔多个）
python3 <skill目录>/scripts/check_reminders.py --meetings-dir ./meetings --project abc-tech-需求评审,proj.v2
```

脚本行为：见 5.4 schema 上方的说明；无任何发送凭证时仅输出到控制台/日志，不丢状态。

#### 轮询频率建议

- 每天 09:00 跑一次（捕获当天到期项）
- 每天 14:00 跑一次（捕获当天紧急项，可选）

#### 操作系统定时任务配置

**Windows Task Scheduler**（PowerShell 一键注册，每天 09:00）：

```powershell
$action = New-ScheduledTaskAction -Execute "py" `
  -Argument "<skill目录>\scripts\check_reminders.py --meetings-dir .\meetings" `
  -WorkingDirectory "C:\path\to\your\project"
$trigger = New-ScheduledTaskTrigger -Daily -At 9am
Register-ScheduledTask -TaskName "TencentMeetingReminders" -Action $action -Trigger $trigger
```

**macOS / Linux cron**：

```bash
crontab -e
# 每天 09:00 运行
0 9 * * * cd /path/to/project && python3 <skill目录>/scripts/check_reminders.py --meetings-dir ./meetings >> reminders.log 2>&1
```

### 5.6 待办状态回写与闭环

- 责任人完成后，让用户手动标记 `status=done`（或通过企微回复"已完成"触发，需回调服务支持，作为增强项）。
- 轮询脚本发现 `due` 已过且 `status=open` 时，标记 `overdue` 并提醒 `escalate_to` 配置的我方负责人。
- 所有项目的 reminders 状态汇总，可在 skill 输出"全局跟进看板"。

## 退出条件（进入 Phase 6 的前置）

- [ ] `followup.ics` 已生成（或 icalendar 缺失时降级为 reminders.json + 文本清单）
- [ ] `reminders.json` 已写入
- [ ] .ics 已发送（或用户选择"仅生成不发送"）
- [ ] 已告知用户如何配置 `check_reminders.py` 定时任务（见 5.5 节）

## 降级路径

- 缺 `icalendar` 库：跳过 .ics 生成，仅生成 `reminders.json` + 一份纯文本的"跟进清单"（交付内容/日期/责任人/考核标准表格），提示用户手动录入日历。
- 无邮件/企微凭证：.ics 与提醒无法自动发送，仅生成本地文件，提示用户手动分发；`check_reminders.py` 仍可运行，仅不发送（输出到控制台/日志）。
- 责任人邮箱/userid 缺失：该待办的提醒记录标 `unreachable`，提示用户补联系方式。
- 用户未配置定时任务：提醒不会自动触发，但 reminders.json 仍记录计划，用户可随时手动运行 `check_reminders.py` 检查一次。
