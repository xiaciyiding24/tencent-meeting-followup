# Phase 3: 会议实时转录

## 目标

在腾讯会议进行中（或会后）实时转录会议内容为文字，支持**方言识别**与**外语翻译**，产出带时间戳、说话人、原文+译文的 `transcript.txt`，供 Phase 4 生成纪要。

## 输入

- `meeting.json`（会议信息、是否开启云录制）
- `requirements.json`（议题，帮助判断是否需要翻译/方言）
- 用户指定：转录模式（实时/事后）、语种/方言、是否开启翻译、译文目标语言
- 能力矩阵：TENCENT_AUTH_OK + PY_DEPS_READY

## 产出

- `./meetings/<project-id>/transcript.txt` -- 标准格式转录文本
- `./meetings/<project-id>/audio/` -- 原始音频文件（事后模式留档）
- `./meetings/<project-id>/transcription-meta.json` -- 转录元数据（引擎/语种/时长）
- 更新 `project-state.json` 的 `phase-3` 完成时间戳

## 前置合规检查（强制）

> **合规要求**：会议录音/实时转录涉及参会人隐私，必须提前征得全体参会人同意。

启动 Phase 3 时，agent 必须先向用户展示并要求确认：

```
[转录合规确认]
本次转录将采集会议音频并上传至腾讯云进行语音识别与翻译。
请确认：
  1. 已在会议通知中告知参会人本次会议将进行录音/转录（Phase 2 通知应已包含此声明）
  2. 已获得全体参会人同意
  3. 转录内容仅用于生成本次会议纪要，不用于其他用途
确认继续？(yes/no)
```

用户未确认则中止 Phase 3。建议在 Phase 2 通知正文里就加入"本次会议将进行录音与语音转写，用于会后生成纪要"的声明。

## 工作流

### 3.1 选择转录模式

| 模式 | 触发条件 | 引擎 | 适用场景 |
|---|---|---|---|
| 实时模式 | 会议进行中，用户要求实时转录 | RealTimeASR (WebSocket) | 会中边开边出文字 |
| 事后模式 | 会议已结束，有录音文件 | FlashRecognition | 会后批量转写 |

**默认**：用户说"开始转录"且会议正在进行 -> 实时模式；用户说"转录昨天/已结束的会议"或提供了录音文件 -> 事后模式。无法判断时询问用户。

### 3.2 实时模式（RealTimeASR）

详细 API 见 `references/tencent-asr-api.md` 第三节。要点：

1. **音频采集**：用户选择音源
   - 麦克风（本机参会）：`sounddevice` 读 PCM 16k 16bit 单声道，200ms 分片
   - 系统音频（捕捉腾讯会议扬声器输出）：Windows 用 `pyaudiowpatch` WASAPI loopback；macOS 用 BlackHole 虚拟设备；Linux 用 PulseAudio monitor
   - 双通道（推荐）：麦克风+系统音频分别建一条 WebSocket，结果按时间戳合并
2. **引擎选择**：
   - 中文会议含方言：`engine_model_type=16k_zh_dialect`（自动识别粤语/四川话/上海话/河南话等）
   - 纯普通话：`16k_zh`
   - 中英混合：`16k_zh-PY`
   - 纯外语：`16k_en` 等
3. **翻译**（可选）：识别结果每攒 3-5 句批量调 TMT `TextTranslate`，避免逐句调用延迟过高。目标语言默认 `zh`（外语会议翻成中文）；中文会议翻成 `en`（需对接外籍参会人时）。
4. **结果落盘**：每收到一句 `final=1` 的结果，立即按标准格式追加写入 `transcript.txt`（防止中途中断丢失）。

### 3.3 事后模式（FlashRecognition）

1. **获取录音文件**：
   - 用户提供本地文件路径（mp3/wav/m4a）
   - 或从腾讯会议云录制下载（需腾讯会议 API 或用户手动下载）
2. **引擎与参数**：同实时模式选 `EngineType`；开启 `SpeakerDiarization=1` 做说话人分离。
3. **调用**：大文件（>5MB）用 `CreateRecTask` + `DescribeTaskStatus` 轮询；小文件直接 `FlashRecognition` 同步返回。
4. **结果格式化**：把返回的分句数组按 `BeginTime` 排序，转成标准 transcript 格式。
5. **翻译**（可选）：对每段文本调 TMT 翻译，拼到译文位置。

### 3.4 transcript 标准格式

```
[00:00:12] 说话人A(原文): 各位好，我们今天讨论甲方需求评审。
[00:00:12] 说话人A(译文): Hello everyone, today we'll discuss the client requirements review.
[00:00:25] 说话人B(原文): 好的，我先过一下背景。上次我们确认了登录模块的范围。
[00:00:25] 说话人B(译文): OK, let me go through the background first. Last time we confirmed the scope of the login module.
...
```

规则：
- 时间戳 `HH:MM:SS`，从会议开始计时
- 说话人：分离成功用 `说话人A/B/C`；未分离用 `发言者`；若 `attendees.json` 能对应上声纹/姓名则替换为真实姓名
- 原文行必填；译文行仅在开启翻译时输出，翻译失败标 `[翻译失败]`
- 方言场景"原文"保留 ASR 转写的普通话文本（ASR 已把方言转普通话）

### 3.5 写入转录元数据

```json
{
  "project_id": "abc-tech-需求评审",
  "mode": "realtime",
  "engine": "16k_zh_dialect",
  "translation": {"enabled": true, "source": "zh", "target": "en"},
  "duration_seconds": 5400,
  "speaker_diarization": true,
  "audio_files": ["audio/meeting-20260722.mp3"],
  "started_at": "2026-07-22T14:00:00",
  "finished_at": "2026-07-22T15:30:00"
}
```

## 退出条件（进入 Phase 4 的前置）

- [ ] `transcript.txt` 存在且非空
- [ ] 转录时长与会议时长基本一致（差异 >20% 时提示用户检查）
- [ ] `transcription-meta.json` 已写入

## 降级路径

- 无 `TENCENTCLOUD_SECRETID/KEY`：跳过 ASR 调用，提示用户手动提供 transcript。可选来源：
  - 腾讯会议自带的"会议转写"功能导出的文本（粘贴或上传 .txt）
  - 其他转录工具（飞书妙记/讯飞听见）导出的文本
  用 `python scripts/transcribe_helper.py format <input.txt> <output.txt>` 标准化（v1.6 起自动探测四种格式：标准透传 / 飞书妙记「说话人+时间戳独立行」/ 讯飞听见「说话人(时间戳): 内容」/ 通用「时间戳 说话人 内容」，`--list-formats` 查看格式说明），随后用 `validate` 子命令校验后进入 Phase 4。
- 无 `TENCENT_ASR_APPID`（实时模式必需）：实时模式不可用，降级为事后模式（建议用户用腾讯会议自带录制，会后转写）。
- 音频采集库缺失：用户用腾讯会议自带云录制/本地录制，导出文件后走事后模式。
- TMT 翻译失败：原文照常转录，译文留空标 `[翻译失败]`；Phase 4 纪要环节由 agent 用自身能力补译。
- 中途 WebSocket 断连：自动重连 3 次；仍失败则保留已转录部分，标注中断时间点，提示用户可事后补录缺失段。
