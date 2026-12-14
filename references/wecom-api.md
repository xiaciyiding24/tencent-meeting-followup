# 企业微信（WeCom）API 参考

本文件供 Phase 1（读取群消息采集需求）、Phase 2/4（发送通知/纪要）使用。所有调用基于企业微信自建应用，不涉及个人微信。

> **合规提示**：须使用企业自建应用，在管理后台配置可信 IP 与可见范围。会话存档功能需企业单独开通且仅限本企业内部合规使用，不得用于监控个人微信。

## 一、获取 access_token

所有接口调用前先换 access_token（有效期 7200 秒，建议本地缓存）。

```python
import os, requests, time, json

_token_cache = {"token": None, "expire_at": 0}

def get_wecom_token():
    if _token_cache["token"] and time.time() < _token_cache["expire_at"] - 60:
        return _token_cache["token"]
    r = requests.get("https://qyapi.weixin.qq.com/cgi-bin/gettoken", params={
        "corpid": os.environ["WECOM_CORP_ID"],
        "corpsecret": os.environ["WECOM_SECRET"],
    }, timeout=10).json()
    if r.get("errcode") != 0:
        raise RuntimeError(f"WECOM gettoken failed: {r}")
    _token_cache["token"] = r["access_token"]
    _token_cache["expire_at"] = time.time() + r["expires_in"]
    return r["access_token"]
```

## 二、读取消息（Phase 1 采集需求）

企业微信"主动读取群历史消息"能力受限，按可用性分三档，**按档位降级**：

### 档位 A：会话存档（Conversation Archive）— 最强

需企业开通"会话存档"功能 + 配置 RSA 公私钥对 + 设置环境变量 `WECOM_CHAT_PRIVATE_KEY`。可拉取员工收发的群/单聊消息。

```
POST https://qyapi.weixin.qq.com/cgi-bin/msgaudit/groupchat_get
```

适合长期沉淀甲方沟通记录。**若未开通，跳到档位 B。**

### 档位 B：应用消息回调（被动接收）— 推荐

用户在企微里把甲方沟通消息**转发/分享给自建应用**，或 `@应用` 发送，应用通过回调 URL 接收消息并落库。Phase 1 读取本地已落库的消息。

skill 不直接部署回调服务，而是约定：用户把要纳入采集的消息转发给应用，应用侧把消息写入 `./meetings/<project-id>/wecom-inbox.jsonl`，Phase 1 解析该文件。`scripts/wecom_callback.py` 提供回调接收的最小示例（生产部署前须补验签与解密，见文件头注释）。

### 档位 C：手动粘贴 — 兜底

无任何上述能力时，用户直接把微信群/邮件内容粘贴给 agent，agent 走相同的提取流程。这是最常用的兜底路径。

**判断逻辑**：Phase 1 启动时检测 `WECOM_CHAT_PRIVATE_KEY` -> 档位 A；否则检测 `./meetings/<project-id>/wecom-inbox.jsonl` 是否有内容 -> 档位 B；都没有 -> 档位 C（提示用户粘贴）。

## 三、userid 解析（参会人名单）

Phase 1 从邮件/消息里拿到的常是姓名+手机号/邮箱，发送消息需换成企微 `userid`。

```
POST https://qyapi.weixin.qq.com/cgi-bin/user/getuserid
Body: {"mobile": "13800138000"}  或  {"email": "a@b.com"}
返回: {"userid": "zhangsan"}
```

未匹配到的用户标记 `wecom_userid: null`，该用户的通知/纪要改走邮件渠道。

## 四、发送应用消息（Phase 2 通知 / Phase 4 纪要）

```
POST https://qyapi.weixin.qq.com/cgi-bin/message/send?access_token=TOKEN
```

### 文本消息
```json
{
  "touser": "zhangsan|lisi",
  "msgtype": "text",
  "agentid": 1000002,
  "text": {"content": "【会议通知】..."}
}
```

### 文本卡片消息（通知推荐，含点击跳转腾讯会议）
```json
{
  "touser": "zhangsan|lisi",
  "msgtype": "textcard",
  "agentid": 1000002,
  "textcard": {
    "title": "甲方需求评审会 - 会议通知",
    "description": "时间：2026-07-22 14:00\n议题：...\n参会：张三、李四",
    "url": "https://meeting.tencent.com/dm/xxx",
    "btntxt": "加入会议"
  }
}
```

### 发送到群聊（appchat）

需先用 `appchat/create` 建群获取 `chatid`，或使用已有 `chatid`（存于 `attendees.json` 的 `wecom_chatid` 字段）：

```
POST https://qyapi.weixin.qq.com/cgi-bin/appchat/send?access_token=TOKEN
Body: {"chatid": "xxx", "msgtype": "text", "text": {"content": "..."}}
```

## 五、发送文件（Phase 4 纪要附件）

纪要 Word/PPT 作为附件发送需两步：先上传临时素材换 `media_id`，再发文件消息。

```python
def upload_media(filepath, token, type="file"):
    with open(filepath, "rb") as f:
        r = requests.post(
            f"https://qyapi.weixin.qq.com/cgi-bin/media/upload?access_token={token}&type={type}",
            files={"media": f}, timeout=60).json()
    return r["media_id"]

# 发送
msg = {"touser": "zhangsan", "msgtype": "file", "agentid": AGENT_ID,
       "file": {"media_id": media_id}}
requests.post(f"https://qyapi.weixin.qq.com/cgi-bin/message/send?access_token={token}",
              json=msg)
```

`media_id` 有效期 3 天，需在发送前即时上传。

## 六、常用错误码

| errcode | 含义 | 处理 |
|---|---|---|
| 0 | 成功 | - |
| 40014 | access_token 不合法 | 清缓存重新获取 |
| 41001 | 缺少 access_token | 检查 corpid/secret |
| 81013 | userid 不合法/不在可见范围 | 该用户改走邮件；检查应用可见范围 |
| 60020 | 访问 IP 不在白名单 | 管理后台配置企业可信 IP |

## 七、降级路径

- 无 `WECOM_SECRET`：Phase 1 不读企微（仅邮件/手动）；Phase 2/4 不发企微（仅邮件）。
- userid 解析失败：该参会人所有企微发送降级为邮件，并在 `attendees.json` 标记 `wecom_unreachable: true`。
- 发送失败：重试 1 次；仍失败则记录到 `notification.json` 的 `failures` 字段，最后向用户汇总未送达名单，建议人工补发。
