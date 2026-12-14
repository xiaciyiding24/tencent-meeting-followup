# 行情异动监控（market_monitor.py，v1.5.0 新增）

A 股个股三类异动的量化监控：**量比异动 / 换手率异动 / 主力资金流向**。免费免密钥，主源失败自动降级。

> 定位：独立工具，不属于六阶段工作流。典型场景是甲方/客户为上市公司时的会前背景速览、会后跟进期股价异动复盘；报告文本可直接复用 Phase 2/5 的邮件/企微发送通道下发。

## 1. 数据源与降级链

| 优先级 | 数据源 | 内容 | 说明 |
|---|---|---|---|
| 主源 | 东财 push2（含 push2delay 镜像） | 实时快照（f10 量比 / f8 换手率 / f43 现价 / f48 成交额）+ 分时资金流 | 接口偶发断连，脚本内置重试 + 镜像域名降级 |
| 备源 | 腾讯行情 qt.gtimg.cn | GBK 文本（位号 3 现价 / 32 涨跌% / 37 成交额万 / 38 换手率 / 49 量比） | 无资金流数据，资金面自动降级为"缺失" |

降级规则：
- 东财返回无量比字段或网络异常 → 自动切腾讯（已联调验证字段一致）
- 腾讯备源也没有资金流接口 → `capital_flow` 置缺失，综合分仅由量比+换手率贡献，不报错

## 2. 量化算法

综合分 = 量比分×0.30 + 换手率分×0.25 + 资金分×0.45（资金面权重最高）

- **量比分**：量比 ≤1 记 0 分，1→5 线性到 100 分
- **换手率分**：绝对档（0~15% 线性）与相对历史均值倍数（2 倍→60 分起步，3 倍→100）取高者
- **资金分**：主力净流入绝对额打分（5000 万→80 分，1 亿→100 分）+ 占成交额比例加分（≥10% 补满）
- **级别**：≥75 强烈异动 / ≥50 异动（默认告警线）/ ≥30 关注 / 否则 正常
- **量价信号**：放量+涨=放量上攻、放量+跌=资金出逃；主力大额净流入/流出（≥5000 万）单独标记

## 3. 用法

```bash
# 基本监控（人类可读报告）
python scripts/market_monitor.py --watch 600000,000001,300750

# JSON 输出（供下游脚本/发送通道消费）
python scripts/market_monitor.py --watch 600000 --json

# watchlist 持久化 + 告警落盘（v1.6.1：不带 --watchlist 时 --save-watchlist 用默认路径 ./market-monitor/watchlist.json）
python scripts/market_monitor.py --watch 600000,300750 \
    --watchlist ./market-monitor/watchlist.json --save-watchlist
python scripts/market_monitor.py --watch 600000 --save-watchlist   # 存到默认路径
python scripts/market_monitor.py --watchlist ./market-monitor/watchlist.json \
    --alerts ./market-monitor/alerts.jsonl

# 自定义阈值（大盘蓝筹换手普遍低，可下调冷清线）
python scripts/market_monitor.py --watch 600000 --thresholds '{"to_cold": 0.3, "alert_score": 40}'
```

退出码：`0` 无告警 / `1` 有告警（供定时任务判定）/ `2` 参数错误。

### watchlist.json 结构

```json
{
  "codes": ["600000", "300750"],
  "hist_turnout": {"600000": 0.5, "300750": 1.2},
  "thresholds": {"to_cold": 0.3, "alert_score": 45}
}
```

`hist_turnout` 为各股历史平均换手率（%），提供后启用"相对历史倍数"评分，对低换手蓝筹更敏感。

### 默认阈值（均可用 `--thresholds` 或 watchlist 覆盖）

| 键 | 默认 | 含义 |
|---|---|---|
| `vr_watch` / `vr_active` / `vr_extreme` | 2 / 3 / 5 | 量比三档 |
| `to_watch` / `to_active` / `to_extreme` | 3% / 7% / 15% | 换手率三档 |
| `to_cold` | 1% | 换手率冷清线（大盘蓝筹建议 0.3~0.5） |
| `to_hist_ratio` | 2.0 | 换手率 ≥ 历史均值该倍数算相对异动 |
| `flow_big` | 5000 万 | 主力净流入大额线 |
| `alert_score` | 50 | 综合分 ≥ 该值触发告警并写入 alerts JSONL |

## 4. 与其他阶段联动

1. **会前背景速览**：甲方是上市公司时，Phase 1 采集需求后可跑一次监控，把量比/换手/资金面摘要附在会前材料里
2. **报告下发**：`format_report_text` 输出的纯文本可直接作为 Phase 2/5 邮件正文或企微文本卡片内容（发送前仍需预览确认）
3. **定时巡检**：配 cron / Task Scheduler 周期运行（配合 `--alerts` 落盘），告警时退出码 1 可作为触发条件
4. **导出增强**：监控 JSON 结果可与 `export_reports.py` 的跟进看板结合，作为跟进期市场动态附录

## 5. 测试

```bash
# 纯函数层 + 编排层 + CLI 全量回归（不依赖网络，fake fetcher 注入）
py -3.11 -m pytest tests/test_market_monitor.py -q   # 65 passed
```

真实行情联调要点（v1.5.0 已验证）：东财主源与腾讯备源字段一致（现价/量比/换手率）；主源断连自动降级；资金流缺失不阻断评估。
