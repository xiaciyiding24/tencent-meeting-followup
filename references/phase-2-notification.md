# Phase 2: 会议通知发送

## 目标

根据 Phase 1 采集的需求与参会人员，生成包含**开会时间、讨论内容、参会人员、腾讯会议入口**的会议通知，通过邮件和企业微信发送给所有参会人。

## 输入

- `requirements.json`（会议日期、议题、参会人准备事项）
- `attendees.json`（收件人邮箱 + 企微 userid）
- 腾讯会议入口（三路径之一，见 2.1）
- 能力矩阵：EMAIL_AUTH_OK / WECOM_AUTH_OK

## 产出

- `./meetings/<project-id>/meeting.json` -- 会议信息（时间/入口/会议号）
- `./meetings/<project-id>/notification.json` -- 发送记录与回执
- `./meetings/<project-id>/notification-preview.html` -- 通知正文预览（留档）
- 更新 `project-state.json` 的 `phase-2` 完成时间戳

## 工作流

### 2.1 确定腾讯会议入口（三路径，按可用性降级）

#### 路径 A：腾讯会议 REST API 自动建会（企业版）

检测环境变量 `TENCENT_MEETING_APP_ID` + `TENCENT_MEETING_SDK_ID` + `TENCENT_MEETING_SECRET`。三者齐全时，调用腾讯会议"创建会议"接口：

```
POST https://api.meeting.tencent.com/v1/meetings
Body: {
  "userid": "zcode-bot",
  "instanceid": 1,
  "subject": "{会议主题}",
  "type": 0,                       // 0 预约会议
  "start_time": "{unix_timestamp}",
  "duration": 3600,                 // 秒
  "meeting_type": 0,
  "settings": {"auto_record": true} // 建议开启云录制便于 Phase 3
}
```

返回的 `join_url` 与 `meeting_code` 写入 `meeting.json`。

> **鉴权注意**：腾讯会议 REST API 不使用腾讯云 TC3 签名，而是用自有鉴权头（`AppId`/`SdkId`/`X-TC-Key`/`X-TC-Nonce`/`X-TC-Timestamp`/`X-TC-Signature`，签名算法见腾讯会议 API 文档"鉴权"章节）。调用前按文档实现签名，失败时降级到路径 B。

#### 路径 B：用户提供会议号（默认）

用户在启动 Phase 2 时直接给出腾讯会议号（如 `123-456-789`）或入会链接（`meeting.tencent.com/dm/xxx`）。skill 直接使用，`meeting.json` 记录来源 `manual`。

#### 路径 C：都没有

提示用户二选一。**默认引导路径 B**（手动提供），因为腾讯会议企业版 API 需企业认证且申请门槛较高。提示语：

> 请提供腾讯会议入口（二选一）：
> 1. 会议号，如 123-456-789
> 2. 入会链接，如 https://meeting.tencent.com/dm/xxxxxx
> 若你有腾讯会议企业版 API 凭证（TENCENT_MEETING_APP_ID 等），可配置后让我自动创建会议。

### 2.2 生成通知内容

通知正文必须包含四要素（用户原始要求）：

| 要素 | 来源 | 示例 |
|---|---|---|
| 开会时间 | `requirements.json.meeting_date_confirmed` | 2026-07-22（周三）14:00-15:30 |
| 讨论内容 | `sub_topics` + `client_requirements` | 1. 用户登录模块 2. 支付流程 3. 数据看板 |
| 参会人员 | `attendees.json` | 张三(ABC科技)、李四(我方) 等 |
| 腾讯会议入口 | `meeting.json` | 会议号 123-456-789，链接 https://... |

附带（可选）：会前准备事项、需甲方提前提供的材料。

agent 用 `references/email-and-calendar.md` 的 HTML 模板生成邮件正文，同时生成企微文本卡片消息体（`references/wecom-api.md` 第四节）。

### 2.3 发送前预览确认（强制）

> **合规要求**：对外发送动作不可撤销。发送前必须向用户展示完整预览并等待确认。

预览内容：
- 收件人列表（邮件 + 企微各几个人，标注渠道）
- 通知正文（HTML 渲染或纯文本）
- 腾讯会议入口
- 预计发送时间

用户确认"发送"后才执行。用户可要求修改后重新预览。

### 2.4 执行发送

#### 邮件渠道

调 `send_html_mail(to_addrs, subject, html_body)`。收件人 = `attendees.json` 中所有 `email` 非空的人。主题统一格式：`【会议通知】{会议主题} - {日期}`。

#### 企微渠道

- 先补全 userid：对 `wecom_userid` 为 null 的人，用手机号/邮箱调 `user/getuserid` 解析。
- 发文本卡片消息（含"加入会议"按钮跳转 `join_url`），`touser` 用 `|` 拼接所有 userid。
- 若 `attendees.json.wecom_chatid` 已有群 chatid，额外发一条到群（`appchat/send`）。

每条发送记录写入 `notification.json` 的 `dispatches` 数组，含 `channel`/`to`/`status`/`error`/`sent_at`。

### 2.5 写入 meeting.json 与 notification.json

#### meeting.json schema

```json
{
  "project_id": "abc-tech-需求评审",
  "meeting_code": "123-456-789",
  "join_url": "https://meeting.tencent.com/dm/xxx",
  "start_time": "2026-07-22T14:00:00",
  "duration_minutes": 90,
  "entry_source": "manual",
  "auto_record": false,
  "created_at": "2026-07-20T11:00:00"
}
```

#### notification.json schema

```json
{
  "project_id": "abc-tech-需求评审",
  "subject": "【会议通知】ABC科技 Q3产品需求评审 - 07-22",
  "dispatches": [
    {"channel": "email", "to": "zhangsan@abc.com", "status": "sent", "sent_at": "..."},
    {"channel": "wecom", "to": "zhangsan", "status": "sent", "sent_at": "..."},
    {"channel": "wecom", "to": "lisi", "status": "failed", "error": "81013 userid invalid", "sent_at": "..."}
  ],
  "failures": [{"to": "lisi", "channel": "wecom", "reason": "userid 不在可见范围"}],
  "sent_at": "2026-07-20T11:05:00"
}
```

## 退出条件（进入 Phase 3 的前置）

- [ ] `meeting.json` 的 `join_url` 与 `meeting_code` 非空
- [ ] `notification.json` 的 `dispatches` 至少有 1 条 `status=sent`
- [ ] 所有参会人至少有一个渠道发送成功（或失败已记录并提示用户补发）

## 降级路径

- 无企微凭证：仅发邮件，`notification.json` 标注企微渠道跳过。
- 无邮件凭证：仅发企微，同上。
- 两者皆无：生成通知正文存为 `notification-preview.html`，提示用户手动复制发送。
- userid 解析失败：该人改走邮件；若该人无邮箱，记录到 `failures` 并提示用户补联系方式。
- 腾讯会议 API 建会失败：降级为路径 B（要求用户提供会议号/链接）。
