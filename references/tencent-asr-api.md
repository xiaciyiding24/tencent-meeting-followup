# 腾讯云 ASR + TMT 翻译 API 参考

本文件供 Phase 3（会议实时转录）与 Phase 6b（媒体内容安全部分用到腾讯云鉴权）使用。涵盖实时语音识别、录音文件识别、文本翻译三类接口。

> **合规提示**：会议录音/实时转录须提前征得全体参会人同意。在 Phase 3 启动前向用户展示"已确认获得参会人同意"的确认项，未确认不开始转录。音频数据上传至腾讯云，敏感会议评估是否使用私有化部署。

## 一、签名方法（TC3-HMAC-SHA256）

腾讯云 API v3 统一签名。HTTP 接口（FlashRecognition、TMT）用此签名；WebSocket 实时识别用专门的签名串（见第三节）。

```python
import hashlib, hmac, time, datetime, os

# 各服务的 X-TC-Version（填错会报 InvalidAction/AuthFailure，务必按下表）
API_VERSIONS = {
    "asr": "2019-06-14",   # 语音识别 asr.tencentcloudapi.com
    "tmt": "2018-03-21",   # 机器翻译 tmt.tencentcloudapi.com
    "ims": "2020-12-29",   # 图片内容安全 ims.tencentcloudapi.com
    "vm":  "2021-09-22",   # 视频内容安全 vm.tencentcloudapi.com
    "ams": "2020-12-29",   # 音频内容安全 ams.tencentcloudapi.com
}

def sign_v3(service, host, endpoint, payload, action, region=""):
    secret_id = os.environ["TENCENTCLOUD_SECRETID"]
    secret_key = os.environ["TENCENTCLOUD_SECRETKEY"]
    ts = int(time.time())
    date = datetime.datetime.utcfromtimestamp(ts).strftime("%Y-%m-%d")

    # 1. 拼接规范请求串
    http_method = "POST"
    canonical_uri = "/"
    canonical_qs = ""
    ct = "application/json; charset=utf-8"
    canonical_headers = f"content-type:{ct}\nhost:{host}\nx-tc-action:{action.lower()}\n"
    signed_headers = "content-type;host;x-tc-action"
    hashed_payload = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    canonical_request = f"{http_method}\n{canonical_uri}\n{canonical_qs}\n{canonical_headers}\n{signed_headers}\n{hashed_payload}"

    # 2. 拼接待签名字符串
    algorithm = "TC3-HMAC-SHA256"
    cred_date = f"{date}/{service}/tc3_request"
    hashed_canonical = hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()
    string_to_sign = f"{algorithm}\n{ts}\n{cred_date}\n{hashed_canonical}"

    # 3. 计算签名
    def _h(k, s): return hmac.new(k, s.encode("utf-8"), hashlib.sha256).digest()
    secret_date = _h(("TC3" + secret_key).encode("utf-8"), date)
    secret_service = _h(secret_date, service)
    secret_signing = _h(secret_service, "tc3_request")
    signature = hmac.new(secret_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    authorization = (f"{algorithm} Credential={secret_id}/{cred_date}, "
                     f"SignedHeaders={signed_headers}, Signature={signature}")
    return {
        "Authorization": authorization,
        "Content-Type": ct,
        "Host": host,
        "X-TC-Action": action,
        "X-TC-Timestamp": str(ts),
        "X-TC-Version": API_VERSIONS[service],
        "X-TC-Region": region or "",
    }
```

## 二、FlashRecognition - 录音文件识别（事后模式）

适合 Phase 3 的"事后转录"：用户上传腾讯会议导出的录音文件（mp3/wav/m4a，<5GB，<5小时）。

```
POST https://asr.tencentcloudapi.com/
Action: FlashRecognition
```

请求体（关键字段）：
```json
{
  "EngineType": "16k_zh",        // 16k_zh 中文 | 16k_en 英文 | 16k_zh-PY 中英混合
  "VoiceFormat": "mp3",
  "Data": "<base64 编码的音频数据>",
  "DataLen": 1234567,
  "SpeakerDiarization": 1,       // 说话人分离，转写带说话人标签
  "FilterDirty": 0,
  "ConvertNum": 1                 // 数字智能转换
}
```

支持方言的引擎型号（在 `EngineType` 中指定）：
| EngineType | 说明 |
|---|---|
| 16k_zh | 普通话（默认） |
| 16k_zh_dialect | 普通话+多方言（粤语/四川话/上海话/河南话等自动识别） |
| 16k_en | 英语 |
| 16k_zh-PY | 中英混合 |

返回的 `Result` 是分句数组，每句含 `BeginTime`/`EndTime`(ms)、`Text`、`SpeakerId`。agent 据此拼装带时间戳和说话人的 transcript。

**大文件处理**：超过 5MB 建议先用 `CreateRecTask`（长录音异步识别）+ `DescribeTaskStatus` 轮询，避免超时。详见腾讯云文档。

## 三、RealTimeASR - 实时语音识别（实时模式）

适合 Phase 3 的"会议进行中实时转录"。基于 WebSocket，边采集音频边返回识别结果。

```
wss://asr.cloud.tencent.com/asr/v2/<appid>?<签名参数>
```

### WebSocket 签名串

参数通过 query 传递，签名拼接方式：
```
projectid=0&sub_service_type=2&engine_model_type=16k_zh_dialect&
vad_silence_time=1000&voice_format=1&needvad=1&
voice_id=<uuid>&timestamp=<ts>&expired=<ts+3600>&nonce=<rand>&
secretid=<secretid>&signature=<hmac-sha1(secretkey, 签名原文)>
```

签名原文 = 上面所有参数（不含 signature）按 key 字典序拼接成 `key1=value1&key2=value2...`，再 HMAC-SHA1。

### Python 接入要点

```python
import websockets, json, asyncio, hmac, hashlib, base64, uuid, time, os

async def realtime_asr(on_result):
    appid = os.environ.get("TENCENT_ASR_APPID", "")
    secretid = os.environ["TENCENTCLOUD_SECRETID"]
    secret_key = os.environ["TENCENTCLOUD_SECRETKEY"]
    voice_id = str(uuid.uuid1())
    ts = int(time.time())
    params = {
        "projectid": 0, "sub_service_type": 2,
        "engine_model_type": "16k_zh_dialect",  # 含方言
        "vad_silence_time": 1000, "voice_format": 1, "needvad": 1,
        "voice_id": voice_id, "timestamp": ts, "expired": ts + 3600,
        "nonce": str(ts), "secretid": secretid,
    }
    sign_str = "&".join(f"{k}={v}" for k, v in sorted(params.items()))
    sig = hmac.new(secret_key.encode(), sign_str.encode(), hashlib.sha1).digest()
    params["signature"] = base64.b64encode(sig).decode()
    url = f"wss://asr.cloud.tencent.com/asr/v2/{appid}?" + "&".join(f"{k}={v}" for k, v in params.items())

    async with websockets.connect(url) as ws:
        async for msg in ws:
            data = json.loads(msg)
            if data.get("code") == 0 and data.get("final") == 1:
                await on_result(data["result"])  # 交 agent 写入 transcript
```

### 音频流采集（跨平台）

- **麦克风**：用 `sounddevice` 库读 PCM 16k 16bit 单声道，按 200ms 分片发送。
- **系统音频（腾讯会议扬声器输出）**：
  - Windows: `pyaudiowpatch`（WASAPI loopback）
  - macOS: `BlackHole` 虚拟音频设备
  - Linux: PulseAudio monitor source
- skill 文档说明采集方式，不强制依赖某一库；用户也可用 OBS 导出音频流。

## 四、TMT 文本翻译（外语翻译）

Phase 3 实时模式收到识别结果后，若开启翻译，逐句调用 TMT。

```
POST https://tmt.tencentcloudapi.com/
Action: TextTranslate
Body: {"SourceText": "Hello", "Source": "en", "Target": "zh", "ProjectId": 0}
```

常用语种对（`Source`/`Target` 两字母代码）：
| 代码 | 语言 | 代码 | 语言 |
|---|---|---|---|
| zh | 中文 | en | 英文 |
| ja | 日文 | ko | 韩文 |
| fr | 法文 | de | 德文 |
| ru | 俄文 | es | 西班牙文 |

**翻译策略**：实时模式为降延迟，可批量翻译（攒 3-5 句一次调用）；事后模式整段翻译。腾讯云 TMT 单次最多 2000 字符，长文本分块。

## 五、transcript 输出格式

Phase 3 产出的 `transcript.txt` 统一格式（便于 Phase 4 纪要解析）：

```
[00:00:12] 说话人A(原文): 各位好，我们今天讨论甲方需求评审。
[00:00:12] 说话人A(译文): Hello everyone, today we'll discuss the client requirements review.
[00:00:25] 说话人B(原文): 好的，我先过一下背景。
...
```

时间戳格式 `HH:MM:SS`；方言场景"原文"保留方言转写文本；外语场景同时输出原文+译文。无说话人分离时用 `说话人1/说话人2` 占位。

## 六、降级路径

- 无 `TENCENTCLOUD_SECRETID/KEY`：Phase 3 跳过 ASR 调用，提示用户手动提供 `transcript.txt`（可粘贴腾讯会议自带的"会议转写"导出文本），agent 直接进入翻译/纪要环节。
- 无 `TENCENT_ASR_APPID`（实时识别需要 appid）：实时模式不可用，降级为事后模式（录音后走 FlashRecognition）。
- 音频采集库缺失：用户用腾讯会议自带录制，导出文件后走事后模式。
- TMT 翻译失败：原文照常转录，译文留空并标注 `[翻译失败]`，纪要环节由 agent 用自身能力补译。
