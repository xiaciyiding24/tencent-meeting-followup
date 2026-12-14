# 检测流程与能力矩阵

本文件是 SKILL.md Step 1 的展开。所有阶段在执行前必须先完成本检测，得到一张"能力矩阵"，再据此决定每个阶段走主路径还是降级路径。

## 一、四类依赖探测

用 Bash 依次执行下面四个探测命令，得到四个状态码。

### 1. Python 依赖（PY_DEPS_READY / PY_DEPS_MISSING）

涉及库：`python-docx`（Word 纪要）、`python-pptx`（PPT 纪要）、`icalendar`（.ics 跟进日历）、`requests`（HTTP 调用）、`openpyxl`（参会人名单 Excel 读写）。

```bash
python3 -c "import docx, pptx, icalendar, requests, openpyxl; print('PY_DEPS_READY')" 2>/dev/null || echo "PY_DEPS_MISSING"
```

若 `PY_DEPS_MISSING`，安装命令（跨平台，用 `python3 -m pip`）：

```bash
python3 -m pip install --user python-docx python-pptx icalendar requests openpyxl
```

安装后重新探测。若仍失败（如缺少 C 编译器导致个别库装不上），记录缺失库，后续阶段按"降级路径"处理（如缺 `python-pptx` 则纪要降级为 Word/纯文本）。

### 2. 企业微信凭证（WECOM_AUTH_OK / WECOM_AUTH_NEEDED）

需要三个环境变量：`WECOM_CORP_ID`（企业 ID）、`WECOM_AGENT_ID`（自建应用 ID）、`WECOM_SECRET`（应用 Secret）。

```bash
python3 -c "import os; ok=all(os.environ.get(k) for k in ['WECOM_CORP_ID','WECOM_AGENT_ID','WECOM_SECRET']); print('WECOM_AUTH_OK' if ok else 'WECOM_AUTH_NEEDED')"
```

若 `WECOM_AUTH_NEEDED`，引导用户到企业微信管理后台（`work.weixin.qq.com` -> 应用管理 -> 自建应用）创建应用并获取三个值，然后设置环境变量：

```bash
# Linux/macOS
export WECOM_CORP_ID="ww..."
export WECOM_AGENT_ID="1000002"
export WECOM_SECRET="..."
# Windows PowerShell（持久化）
setx WECOM_CORP_ID "ww..."
```

降级：无企微凭证时，Phase 1 仅用邮件渠道采集需求，Phase 2/4 仅用邮件发送通知/纪要。详见各 phase 文件的"降级路径"小节。

### 3. 腾讯云凭证（TENCENT_AUTH_OK / TENCENT_AUTH_NEEDED）

需要 `TENCENTCLOUD_SECRETID` 与 `TENCENTCLOUD_SECRETKEY`。用于 Phase 3 实时转录（ASR）、Phase 3 翻译（TMT）、Phase 6 媒体内容安全（IMS/VM/AMS）。

```bash
python3 -c "import os; ok=all(os.environ.get(k) for k in ['TENCENTCLOUD_SECRETID','TENCENTCLOUD_SECRETKEY']); print('TENCENT_AUTH_OK' if ok else 'TENCENT_AUTH_NEEDED')"
```

若 `TENCENT_AUTH_NEEDED`，引导到 `console.cloud.tencent.com/cam/capi` 创建 API 密钥，并确认已开通：语音识别 ASR、机器翻译 TMT、内容安全。设置环境变量同上。

实时转录（Phase 3 实时模式）额外需要 `TENCENT_ASR_APPID`；缺失时降级为事后模式。

降级：无腾讯云凭证时，Phase 3 降级为"用户手动上传已转写的 transcript.txt"，agent 跳过 ASR 调用直接进入翻译/纪要环节；Phase 6 媒体审核降级为人工 checklist。

### 4. 邮件凭证（EMAIL_AUTH_OK / EMAIL_AUTH_NEEDED）

需要 `EMAIL_IMAP_HOST`、`EMAIL_SMTP_HOST`、`EMAIL_USER`、`EMAIL_PASSWORD`（邮箱授权码而非登录密码）。

```bash
python3 -c "import os; ok=all(os.environ.get(k) for k in ['EMAIL_IMAP_HOST','EMAIL_SMTP_HOST','EMAIL_USER','EMAIL_PASSWORD']); print('EMAIL_AUTH_OK' if ok else 'EMAIL_AUTH_NEEDED')"
```

若 `EMAIL_AUTH_NEEDED`，按用户邮箱类型给出配置：常用邮箱的 IMAP/SMTP 主机、端口与授权码获取方式见 `references/email-and-calendar.md` 第一节"常用邮箱配置表"。

降级：无邮件凭证时，Phase 1 仅用企微渠道采集；Phase 2/4 仅用企微发送。若邮件与企微同时缺失，提示用户至少配置其一，否则 skill 无法对外通信。

## 二、能力矩阵

完成上述四类探测后，构建能力矩阵。每行一个阶段，列出该阶段"主路径依赖"与"降级路径依赖"：

| 阶段 | 主路径依赖 | 降级路径（任一缺失时） |
|---|---|---|
| Phase 1 会前采集 | EMAIL_AUTH_OK **或** WECOM_AUTH_OK（满足其一即可） | 仅邮件 / 仅企微；两者皆无则要求用户手动粘贴沟通内容 |
| Phase 2 会议通知 | EMAIL_AUTH_OK **或** WECOM_AUTH_OK + 腾讯会议入口 | 单渠道发送；无腾讯会议入口则要求用户提供会议号/链接 |
| Phase 3 实时转录 | TENCENT_AUTH_OK + PY_DEPS_READY | 无腾讯云->用户手动提供 transcript.txt；缺 pptx 不影响本阶段 |
| Phase 4 会后纪要 | transcript 可用 + PY_DEPS_READY | 缺 docx/pptx->纯文本 minutes.txt；无发送凭证->仅生成文件不发送 |
| Phase 5 跟进日历 | icalendar 可用（含在 PY_DEPS） | 缺 icalendar->生成 reminders.json + 文本清单，提示用户手动建日历 |
| Phase 6 项目审核 | 视子类型：文稿(无外部依赖)/媒体(TENCENT_AUTH_OK)/代码(PY_DEPS_READY) | 媒体缺腾讯云->人工 checklist；代码缺工具->纯规则审查 |

**关键原则**：能力矩阵写入 `./meetings/<project-id>/project-state.json` 的 `capabilities` 字段，后续阶段执行前读取该字段决定路径，避免重复探测。

## 三、腾讯会议入口检测（Phase 2 专用）

Phase 2 还需检测腾讯会议入口来源，三选一：

1. **腾讯会议 REST API 凭证**（企业版）：检测 `TENCENT_MEETING_APP_ID` + `TENCENT_MEETING_SDK_ID` + `TENCENT_MEETING_SECRET`。有则调用建会接口自动创建会议并获取入会链接。详见 `references/phase-2-notification.md`。
2. **用户提供的会议号/链接**：用户在 Phase 2 启动时直接给出腾讯会议号（如 `123-456-789`）或入会链接（`meeting.tencent.com/dm/xxx`）。skill 直接使用。
3. **都没有**：提示用户二选一，默认引导走第 2 条（手动提供），因为腾讯会议企业版 API 申请门槛较高。

## 四、安装命令按平台

| 平台 | Python 安装 | pip 安装方式 |
|---|---|---|
| Windows | 官网下载或 `winget install Python.Python.3` | `py -m pip install --user python-docx python-pptx icalendar requests openpyxl` |
| macOS | `brew install python` | `python3 -m pip install --user ...` |
| Linux (apt) | `sudo apt install python3 python3-pip` | `python3 -m pip install --user ...` |
| Linux (yum) | `sudo yum install python3` | `python3 -m pip install --user ...` |

实时转录（Phase 3 实时模式）额外需要：`websockets`、`sounddevice`；Windows 系统音频采集用 `PyAudioWPatch`。代码审核（Phase 6c）可选：`ruff bandit pip-audit semgrep`。

## 五、检测输出格式

检测完成后，向用户输出一张精简能力卡片（也写入 project-state.json）：

```
[能力检测]
  Python 依赖:    PY_DEPS_READY
  企业微信:       WECOM_AUTH_OK
  腾讯云:         TENCENT_AUTH_OK
  邮件:           EMAIL_AUTH_OK
  腾讯会议入口:   手动提供（用户输入会议号/链接）

[阶段可用性]
  Phase 1 采集    ✅ 主路径（邮件+企微）
  Phase 2 通知    ✅ 主路径（邮件+企微，手动会议入口）
  Phase 3 转录    ✅ 主路径（腾讯云 ASR+翻译）
  Phase 4 纪要    ✅ 主路径（文本/Word/PPT 全支持）
  Phase 5 日历    ✅ 主路径（.ics + 轮询提醒）
  Phase 6 审核    ✅ 主路径（文稿/媒体/代码 全支持）
```

任一阶段显示"降级"时，在卡片中标注降级方式，并在进入该阶段时再次向用户说明。
