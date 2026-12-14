# Phase 1: 会前需求采集

## 目标

从邮件和/或企业微信群消息中，提取甲方沟通前期要求，结构化记录**会议日期、沟通内容摘要、参会人员名单**，为后续阶段（通知、转录、纪要、跟进）提供基础数据。

## 输入

- 用户提供（可选）：项目名/甲方公司名/会议主题、回溯天数（默认 14）
- 能力矩阵（来自 Step 1 检测）：EMAIL_AUTH_OK / WECOM_AUTH_OK 状态
- 渠道数据源：邮箱 INBOX、企微 inbox（`./meetings/<project-id>/wecom-inbox.jsonl`）、或用户手动粘贴

## 产出

- `./meetings/<project-id>/requirements.json` —— 会议日期与沟通内容
- `./meetings/<project-id>/attendees.json` —— 参会人员名单
- `./meetings/<project-id>/attachments/` —— 相关附件（需求文档、历史会议纪要等）
- 更新 `project-state.json` 的 `phase-1` 完成时间戳

## 工作流

### 1.1 确定 project-id 与采集范围

- 若用户指定 project-id，直接用；否则从用户给的项目名/甲方名 slugify 生成（小写、连字符、去特殊字符），如 `abc-tech-需求评审`。
- 创建 `./meetings/<project-id>/` 目录（含 `attachments/` 子目录）。
- 询问/默认采集范围：项目名关键词 + 回溯天数（默认 14 天）。

### 1.2 渠道采集（按能力矩阵降级）

#### 邮件渠道（EMAIL_AUTH_OK）

调用 `references/email-and-calendar.md` 的 `search_meeting_mails`：
- 第一轮按项目名/甲方公司名搜 `SUBJECT`
- 第二轮追加通用词 `会议`/`沟通`/`评审`/`需求`
- 第三轮若用户给了具体会议主题，直接搜主题
- 把命中的邮件正文+附件拉到本地，附件存 `attachments/`

#### 企微渠道（WECOM_AUTH_OK）

按 `references/wecom-api.md` 第二节"读取消息"的三档降级：
- 检测 `WECOM_CHAT_PRIVATE_KEY` -> 档位 A（会话存档拉群历史）
- 否则读 `./meetings/<project-id>/wecom-inbox.jsonl` -> 档位 B（回调落库）
- 都没有 -> 档位 C：提示用户把甲方沟通消息粘贴给 agent

档位 C 的提示语：
> 我没有检测到企业微信消息接入（会话存档或回调 inbox）。请把甲方沟通相关的微信消息（群聊截图/文字/转发）直接粘贴给我，我会一并纳入需求整理。若希望后续自动读取，可部署 `scripts/wecom_callback.py`（企微回调接收最小示例）。

#### 档位 B 部署安全说明（v1.6 加固）

`scripts/wecom_callback.py` 公网部署时已内置四层防护，无需额外封装：

| 防护 | 机制 | 可调项 |
|---|---|---|
| 路径穿越 | 消息里的 `project_id` 经白名单消毒（仅 `A-Za-z0-9_-`，非法字符替换，空值回落 `default`），不可能写出 `MEETINGS_DIR` 之外 | 无 |
| 防重放 | 签名校验后再验 timestamp 与当前时间差，超容差拒绝 | `WECOM_TIMESTAMP_TOLERANCE`（秒，默认 300，设 `0` 关闭以便本地调试） |
| 重复落库 | 企微重推消息按 MsgId 去重（进程内存 + inbox 最近 200 条双层判断） | 无 |
| 消息解析 | 明文优先按 JSON 解析，失败再按 XML 解析出 content/fromusername/msgid/createtime 字段，均失败保留 `raw_msg` | 无 |

注意：服务仍建议放在反向代理（nginx 等）后面并启用 HTTPS；企微回调本身要求 URL 可达，但 Token/EncodingAESKey 不要写进代码库。

#### 手动兜底

用户直接粘贴邮件/微信内容，agent 走相同的提取流程。

### 1.3 信息提取（agent 完成）

把采集到的所有原始材料（邮件正文、企微消息、附件文本）汇总后，agent 按下面结构化要求提取信息。**这是 agent 的智力任务，不调外部 LLM API。**

提取要点（agent prompt 思路）：
- **会议日期**：从消息中识别"X月X日""下周X""X号"等表述，结合消息发送时间推断绝对日期。多个候选时列全让用户选。
- **沟通内容**：每条沟通材料提取 1-3 句要点（甲方诉求、我方承诺、待确认项、背景约束）。
- **参会人员**：从邮件收发件人、消息 @、正文提到的人名中提取。每人尽量补全：姓名、公司/角色（甲方/我方/第三方）、邮箱、手机号、企微 userid（可后续调 `user/getuserid` 补）。
- **会前准备事项**：甲方要求我方带什么材料、需提前完成的准备。
- **会议主题/议题**：从材料归纳 1 个主题 + N 个分议题。

### 1.4 写入结构化文件

#### requirements.json schema

```json
{
  "project_id": "abc-tech-需求评审",
  "project_name": "ABC科技 需求评审会",
  "client_company": "ABC科技有限公司",
  "meeting_topic": "Q3 产品需求评审",
  "meeting_date_candidates": ["2026-07-22T14:00:00", "2026-07-23T10:00:00"],
  "meeting_date_confirmed": null,
  "sub_topics": ["用户登录模块", "支付流程", "数据看板"],
  "communication_summary": [
    {"source": "email", "date": "2026-07-15", "summary": "甲方提出新增微信登录..."},
    {"source": "wecom", "date": "2026-07-16", "summary": "我方确认支付流程需对接..."}
  ],
  "client_requirements": ["要求 8 月底前上线登录模块", "支付需支持微信/支付宝"],
  "pre_meeting_prep": ["我方需准备技术方案 PPT", "确认历史 bug 修复进度"],
  "open_questions": ["数据看板的数据源是否包含第三方接口？"],
  "source_materials": ["attachments/甲方需求v2.docx", "wecom-inbox.jsonl"],
  "collected_at": "2026-07-20T10:30:00"
}
```

#### attendees.json schema

```json
{
  "project_id": "abc-tech-需求评审",
  "attendees": [
    {
      "name": "张三",
      "role": "client_pm",
      "company": "ABC科技",
      "email": "zhangsan@abc.com",
      "mobile": "13800138000",
      "wecom_userid": null,
      "wecom_userid_resolved": false,
      "wecom_unreachable": false
    }
  ],
  "wecom_chatid": null,
  "collected_at": "2026-07-20T10:30:00"
}
```

`wecom_userid` 初始为 null；Phase 2 发送前若需企微渠道，调 `user/getuserid`（手机号或邮箱换 userid）补全，标记 `wecom_userid_resolved: true`。解析失败标 `wecom_unreachable: true`，该人改走邮件。

### 1.5 向用户确认

输出采集摘要，请用户确认或修正：
- 识别到的会议日期候选（多个时让用户选）
- 参会人员名单（核对姓名/邮箱/角色）
- 沟通要点是否完整

确认后写文件并更新 `project-state.json`。

## 退出条件（进入 Phase 2 的前置）

- [ ] `requirements.json` 中 `meeting_date_confirmed` 已确定（用户选定）
- [ ] `attendees.json` 至少 1 人，且每人有至少一种可达渠道（email 或 wecom_userid）
- [ ] `meeting_topic` 非空

未满足时，向用户指出缺失项并引导补充，不强制推进。

## 降级路径

- 仅邮件可用：跳过企微采集，参会人员以邮件收发件人为主。
- 仅企微可用：跳过邮件采集，参会人员以企微消息 @/提及为主。
- 两者皆无：纯手动粘贴，agent 仍按相同流程提取。
- 邮件搜索无结果：放宽关键词或扩大回溯天数；仍无果则提示用户手动提供会议背景。
