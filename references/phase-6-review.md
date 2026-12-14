# Phase 6: 项目审核（交付前）

## 目标

在向甲方正式提交交付物前，根据甲方要求完成审核工作。支持三类审核：
- **6a 公告文稿审核**：文本类（公告、新闻稿、文案、说明书）
- **6b 设计图文/视频/音频审核**：媒体类（海报、图片、宣传视频、音频素材）
- **6c 开发代码审核**：代码类（功能代码、配置、脚本）

生成审核报告，给出"通过/不通过"结论、问题清单与修改建议。审核结果仅作内部参考，最终是否交付由人工确认。

## 输入

- 待审核交付物（文件路径或目录）
- 审核依据：`requirements.json`（甲方要求）、`minutes` 决议、`action-items.json`（该交付物对应的待办与考核标准）
- 用户指定：审核类型（自动识别或用户指定）、审核严格度
- 能力矩阵：TENCENT_AUTH_OK（媒体审核）、PY_DEPS_READY（代码审核工具）

## 产出

- `./meetings/<project-id>/reviews/<timestamp>-<type>-review.md` -- 审核报告
- `./meetings/<project-id>/review-log.md` -- 审核历史汇总（追加写入）
- 更新 `project-state.json` 的 `phase-6` 记录

## 子路由识别

根据交付物类型自动路由（用户也可显式指定审核类型：text/media/code）：

| 交付物特征 | 路由 |
|---|---|
| `.txt/.md/.docx/.doc` 文本/文档 | 6a 文稿审核 |
| `.png/.jpg/.psd/.ai` 图片/设计稿 | 6b 媒体审核 |
| `.mp4/.mov/.avi` 视频 | 6b 媒体审核 |
| `.mp3/.wav/.aac` 音频 | 6b 媒体审核 |
| `.py/.js/.ts/.java/.go/.rs/.c/.cpp` 等代码 | 6c 代码审核 |
| 目录/混合类型 | 按文件类型分别路由，汇总报告 |

---

## 6a 公告文稿审核

### 审核维度

1. **错别字与语法**：常见错别字、标点误用、语法不通顺
2. **敏感词与合规**：政治敏感、绝对化用语（《广告法》禁用词如"最""第一"）、虚假宣传、未授权引用
3. **事实准确性**：数据/日期/名称/规格与 `requirements.json` 及会议决议一致
4. **完整性**：是否覆盖甲方要求的全部信息点（对照 `client_requirements` 逐条核对）
5. **语气与品牌一致性**：是否符合对外口径、甲方品牌调性
6. **格式规范**：标题层级、联系方式、版权声明等

### 工作流

1. agent 读取文稿全文（docx 用 python-docx 提取文本）
2. 逐维度审查，**这是 agent 智力任务**：
   - 错别字/语法：agent 通读标注
   - 敏感词：维护一份常用敏感词清单（`references/` 可扩展），agent 匹配 + 上下文判断
   - 事实核对：把文稿中的数据/日期/名称与 `requirements.json`/`minutes` 比对
   - 完整性：逐条勾选 `client_requirements`
3. 生成审核报告（见末尾模板）

### 降级

无需外部 API，agent + 本地敏感词清单即可完成。文稿过长（>2万字）时分段审核后汇总。

---

## 6b 设计图文/视频/音频审核

### 审核维度

1. **内容安全合规**：图片/视频/音频是否含违禁内容（色情、暴恐、政治敏感、广告违规）
2. **品牌一致性**：Logo/色彩/字体是否符合甲方品牌规范（若有品牌手册）
3. **规格符合性**：尺寸/时长/分辨率/格式是否符合甲方要求（对照 `requirements.json`）
4. **质量**：清晰度、构图、音质、字幕准确性

### 工作流

1. **内容安全**（TENCENT_AUTH_OK）：调腾讯云内容安全
   - 图片：`ImageModeration`（IMS，ims.tencentcloudapi.com，同步）
   - 视频：`CreateVideoModerationTask`（VM，vm.tencentcloudapi.com，异步轮询）
   - 音频：`CreateAudioModerationTask`（AMS，ams.tencentcloudapi.com，异步轮询）
   返回 `Suggestion`（pass/review/block）+ 命中的标签
2. **品牌与规格**：agent 读取 `requirements.json` 的规格要求，用 `Pillow`/`ffprobe` 提取媒体元数据比对
3. **质量**：agent 主观判断（基于缩略图/片段），无法机器判定的项标"建议人工复核"
4. 汇总报告

### 内容安全调用骨架

```python
# 签名见 references/tencent-asr-api.md 第一节 sign_v3
def image_moderate(image_path, token_headers):
    import base64
    with open(image_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    payload = json.dumps({"BizType": "", "FileUrl": "", "FileContent": b64})
    headers = sign_v3("ims", "ims.tencentcloudapi.com", "/", payload, "ImageModeration")
    r = requests.post("https://ims.tencentcloudapi.com", headers=headers, data=payload).json()
    return r["Response"]
```

### 降级

- 无 TENCENT_AUTH_OK：跳过机器内容安全，改用人工 checklist（agent 输出审核要点清单，由人工逐项确认）
- 无 `Pillow`/`ffprobe`：规格核对降级为人工测量，agent 列出需人工核对的规格项

---

## 6c 开发代码审核

### 审核维度

1. **安全漏洞**：硬编码密钥/密码、SQL 注入、XSS、命令注入、不安全反序列化、权限绕过
2. **功能完整性**：是否实现 `requirements.json`/`action-items.json` 要求的功能点
3. **代码规范**：命名、注释、结构是否符合项目规范（若有 lint 配置）
4. **依赖安全**：第三方库版本是否有已知漏洞（可选，需 `pip-audit`/`npm audit`）
5. **配置安全**：配置文件是否泄露敏感信息、是否使用安全默认值

### 工作流

1. agent 扫描代码目录，识别语言与项目结构
2. **静态分析**（按可用工具降级）：
   - Python：`ruff`/`flake8`（规范）+ `bandit`（安全）+ `pip-audit`（依赖）
   - JS/TS：`eslint` + `npm audit`
   - 通用：`semgrep`（多语言安全扫描）
   - 检测到工具则调用，缺失则降级为 agent 人工审查
3. **agent 智能审查**：通读关键文件，重点查硬编码密钥、权限校验、输入校验、与需求一致性
4. **功能核对**：把 `action-items.json` 中代码类待办逐条与代码实现比对
5. 汇总报告

### 工具调用骨架

```python
import subprocess, json
def run_lint(tool, target):
    try:
        out = subprocess.run([tool, target, "--format=json"], capture_output=True,
                             text=True, timeout=120)
        return json.loads(out.stdout) if out.stdout else []
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None  # 工具缺失，降级
```

### 降级

- 无任何 lint 工具：纯 agent 人工审查，报告标注"未运行静态分析工具，建议安装 ruff/bandit/semgrep 后复审"
- 工具超时/报错：跳过该项，记录到报告
- 代码量过大（>5万行）：按目录/模块抽样审查，标注抽样范围

---

## 审核报告模板（review-log.md 追加）

```markdown
# 审核报告 - {交付物名称}

- 审核时间：{timestamp}
- 审核类型：{text|media|code}
- 交付物：{文件路径}
- 审核依据：{requirements.json / minutes 决议 / action-items}
- 审核结论：**{通过 | 有条件通过 | 不通过}**

## 一、审核项与结果

| 序号 | 审核维度 | 结果 | 说明 |
|---|---|---|---|
| 1 | 错别字/语法 | 通过 | - |
| 2 | 敏感词合规 | 不通过 | 命中"国家级"绝对化用语 |
| 3 | 事实准确性 | 有条件通过 | 日期 07-22 与会议记录一致，但用户数 100万 缺依据 |
| ... | ... | ... | ... |

## 二、问题清单

### 问题 1 [严重]
- 位置：第 3 段第 2 行
- 描述：使用了《广告法》禁用词"最佳"
- 建议：改为"优质"或删除

### 问题 2 [一般]
- ...

## 三、修改建议汇总
1. ...
2. ...

## 四、需人工确认项
1. 用户数 100万 的数据来源（建议核实）
2. ...

## 五、复审建议
修改后建议复审维度：{2, 3}
```

## 退出条件

- [ ] 审核报告已生成并写入 `reviews/` 目录
- [ ] `review-log.md` 已追加本次审核记录
- [ ] 结论为"不通过"时，明确列出必须修改项
- [ ] 已向用户提示"审核结果仅作内部参考，最终是否交付请人工确认"

## 合规提示

- 审核结果**不替代人工验收**，仅作内部参考
- 媒体内容安全审核基于腾讯云模型，可能存在误判/漏判，关键交付物需人工复核
- 代码审核无法覆盖逻辑漏洞与业务边界，需配合测试
- 审核报告中涉及甲方敏感信息的，注意分发范围
