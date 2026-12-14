# 邮件（IMAP/SMTP）与日历（.ics）参考

本文件供 Phase 1（读邮件采集需求）、Phase 2/4（发通知/纪要）、Phase 5（生成 .ics 跟进日历）使用。全部基于 Python 标准库 `imaplib`/`smtplib` + `icalendar`，跨平台无外部依赖。

## 一、常用邮箱配置表

| 邮箱 | IMAP_HOST | IMAP_PORT | SMTP_HOST | SMTP_PORT | 密码字段说明 |
|---|---|---|---|---|---|
| QQ 邮箱 | imap.qq.com | 993 (SSL) | smtp.qq.com | 465 (SSL) | 授权码（设置->账户->IMAP/SMTP 服务开启后生成） |
| 163 邮箱 | imap.163.com | 993 (SSL) | smtp.163.com | 465 (SSL) | 客户端授权码 |
| Gmail | imap.gmail.com | 993 (SSL) | smtp.gmail.com | 465 (SSL) | 应用专用密码（需开两步验证） |
| Outlook/Hotmail | outlook.office365.com | 993 (SSL) | smtp.office365.com | 587 (STARTTLS) | 账号密码或应用密码 |
| 腾讯企业邮 | imap.exmail.qq.com | 993 (SSL) | smtp.exmail.qq.com | 465 (SSL) | 客户端专用密码 |
| 阿里企业邮 | imap.mxhichina.com | 993 (SSL) | smtp.mxhichina.com | 465 (SSL) | 客户端专用密码 |

> **`EMAIL_PASSWORD` 一律填授权码/应用专用密码，不是登录密码。** 各邮箱在安全设置里生成。

## 二、IMAP 读取邮件（Phase 1 采集）

```python
import imaplib, email, os
from email.header import decode_header

def imap_connect():
    m = imaplib.IMAP4_SSL(os.environ["EMAIL_IMAP_HOST"], 993)
    m.login(os.environ["EMAIL_USER"], os.environ["EMAIL_PASSWORD"])
    m.select("INBOX", readonly=True)
    return m

def search_meeting_mails(m, keywords, since_days=14):
    """按关键词+日期搜索甲方沟通邮件"""
    from datetime import datetime, timedelta
    since = (datetime.now() - timedelta(days=since_days)).strftime("%d-%b-%Y")
    # IMAP OR 搜索语法：OR OR <kw1> <kw2> <kw3> SINCE <date>
    criteria = f'(OR OR SUBJECT "{keywords[0]}" SUBJECT "{keywords[1]}" SUBJECT "{keywords[2]}" SINCE {since})'
    typ, data = m.search(None, criteria)
    return data[0].split()

def fetch_mail(m, uid):
    typ, data = m.fetch(uid, "(RFC822)")
    msg = email.message_from_bytes(data[0][1])
    subject = decode_header_str(msg["Subject"])
    body = extract_body(msg)
    return {"from": msg["From"], "subject": subject, "date": msg["Date"],
            "body": body, "attachments": list_attachments(msg)}
```

> **中文关键词注意**：很多 IMAP 服务器对非 ASCII 的 `SEARCH SUBJECT` 支持不佳（无 CHARSET 协商时中文主题搜不到）。项目名/关键词含中文时，更稳妥的做法是只用 `SINCE <date>` 拉回时间窗内邮件，在客户端侧对主题/发件人做关键词过滤：
>
> ```python
> def search_recent_mails(m, since_days=14):
>     from datetime import datetime, timedelta
>     since = (datetime.now() - timedelta(days=since_days)).strftime("%d-%b-%Y")
>     typ, data = m.search(None, f'(SINCE {since})')
>     return data[0].split()
> # 之后逐个 fetch，用 Python 对 subject/from 做 keywords 匹配
> ```

**搜索关键词策略**（Phase 1）：
- 第一轮：项目名/甲方公司名（用户提供，或从近期邮件主题提取）
- 第二轮：`会议`、`沟通`、`对接`、`评审`、`需求` 等通用词
- 第三轮：若用户给了具体会议主题，直接搜主题
- 默认回溯 14 天，用户可自然语言覆盖（如"只查最近 7 天"）

### 提取正文与附件

```python
def extract_body(msg):
    if msg.is_multipart():
        for part in msg.walk():
            ct = part.get_content_type()
            if ct == "text/plain":
                return part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "ignore")
            if ct == "text/html":
                html = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "ignore")
                return html  # agent 可解析
    return msg.get_payload(decode=True).decode("utf-8", "ignore")
```

附件（会议邀请 .ics、需求文档 .docx 等）下载到 `./meetings/<project-id>/attachments/` 供 agent 读取。

## 三、SMTP 发送邮件（Phase 2 通知 / Phase 4 纪要）

### 纯文本/HTML 邮件

```python
import smtplib, os
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders

def send_html_mail(to_addrs, subject, html_body, attachments=None):
    msg = MIMEMultipart("mixed")
    msg["From"] = os.environ["EMAIL_USER"]
    msg["To"] = ", ".join(to_addrs)
    msg["Subject"] = subject
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    for path in (attachments or []):
        with open(path, "rb") as f:
            part = MIMEBase("application", "octet-stream")
            part.set_payload(f.read())
            encoders.encode_base64(part)
            part.add_header("Content-Disposition", f'attachment; filename="{os.path.basename(path)}"')
            msg.attach(part)

    with smtplib.SMTP_SSL(os.environ["EMAIL_SMTP_HOST"], 465) as s:
        s.login(os.environ["EMAIL_USER"], os.environ["EMAIL_PASSWORD"])
        s.sendmail(os.environ["EMAIL_USER"], to_addrs, msg.as_string())
```

> **发送前预览**：Phase 2/4 的所有对外发送动作，发送前必须向用户展示正文预览 + 收件人列表，用户确认后才调用 `send_html_mail`。防止误发甲方。

### Phase 2 通知邮件 HTML 模板骨架

```html
<div style="font-family:微软雅黑;max-width:640px;margin:0 auto;border:1px solid #e0e0e0">
  <div style="background:#0052D9;color:#fff;padding:16px 24px">
    <h2 style="margin:0">腾讯会议 - {{会议主题}}</h2>
  </div>
  <div style="padding:24px">
    <p><b>会议时间：</b>{{会议时间}}</p>
    <p><b>讨论内容：</b>{{讨论内容}}</p>
    <p><b>参会人员：</b>{{参会人员列表}}</p>
    <p><b>腾讯会议入口：</b><a href="{{入会链接}}">{{入会链接}}</a>（会议号 {{会议号}}）</p>
    <div style="background:#f5f7fa;padding:12px;margin-top:16px">
      <b>会前准备：</b>{{会前准备事项}}
    </div>
  </div>
</div>
```

## 四、icalendar 生成 .ics（Phase 5 跟进日历）

```python
from icalendar import Calendar, Event, Alarm, vText
from datetime import datetime, timedelta

def build_followup_ics(todos):
    """todos: [{summary, description, due(dt), owner, criteria, remind_hours_before}]"""
    cal = Calendar()
    cal.add("prodid", "-//TencentMeetingFollowup//ZCode//CN")
    cal.add("version", "2.0")
    for t in todos:
        ev = Event()
        ev.add("summary", f"[交付] {t['summary']} - {t['owner']}")
        ev.add("description", f"交付内容：{t['summary']}\n考核标准：{t['criteria']}\n责任人：{t['owner']}")
        ev.add("dtstart", t["due"] - timedelta(hours=1))
        ev.add("dtend", t["due"])
        ev.add("dtstamp", datetime.utcnow())
        # VALARM 提前提醒
        alarm = Alarm()
        alarm.add("action", "DISPLAY")
        alarm.add("description", f"交付提醒：{t['summary']}")
        alarm.add("trigger", timedelta(hours=-t.get("remind_hours_before", 24)))
        ev.add_component(alarm)
        cal.add_component(ev)
    return cal.to_ical()
```

### VEVENT 关键字段

| 字段 | 用途 | Phase 5 映射 |
|---|---|---|
| `SUMMARY` | 事件标题 | `[交付] {交付内容} - {责任人}` |
| `DESCRIPTION` | 详情 | 交付内容 + 考核标准 + 责任人 |
| `DTSTART`/`DTEND` | 起止时间 | 交付日当天（默认 09:00-10:00） |
| `STATUS` | 状态 | `CONFIRMED` |
| `ORGANIZER` | 组织者 | 我方项目负责人邮箱 |
| `ATTENDEE` | 参与人 | 责任人邮箱（`mailto:` 形式） |
| `VALARM` | 提醒 | 提前 N 小时 DISPLAY 提醒（默认 24h） |

### .ics 发送

.ics 作为邮件附件发送给所有相关人；用户双击导入 Outlook/Apple Calendar/Google Calendar 即可。提醒由日历客户端触发（不需 skill 常驻）。

## 五、降级路径

- 无 `EMAIL_PASSWORD`：Phase 1 不读邮件（仅企微/手动）；Phase 2/4 不发邮件（仅企微）；Phase 5 的 .ics 改为存到本地目录，由用户手动分发。
- IMAP 搜索返回过多邮件：限定 `SINCE` 范围收窄，或要求用户给更精确的项目名/主题。
- SMTP 发送失败（频率限制/被拒）：记录失败收件人，提示"15 分钟后重试"或改走企微。
- `icalendar` 库缺失：降级为生成纯文本的待办清单 + `reminders.json`（供 `scripts/check_reminders.py` 轮询），并在输出中提示用户手动建日历。
