#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""行情异动监控脚本（market_monitor.py，v1.5 新增）

监控 A 股个股的三类异动并输出量化评分：
  1. 量比异动   —— 量比放大（≥2/≥3/≥5 三档），结合涨跌方向判定放量上攻/放量出逃
  2. 换手率异动 —— 绝对阈值分档（<1 冷清 / 3-7 活跃 / 7-15 高换手 / >15 极端）
                   + 相对历史均值倍数（可选传入 --hist-turnout）
  3. 资金监控   —— 当日主力净流入金额/占比、超大单与大单拆分、尾盘资金方向

数据源（免费免密钥，主源失败自动降级）：
  - 主源：东方财富 push2（实时快照 f10 量比 / f8 换手率 + 分时资金流）
  - 备源：腾讯行情 qt.gtimg.cn（GBK 文本，量比/换手率字段位解析）

量化算法（composite_score）：
  综合分 = 量比分×0.30 + 换手率分×0.25 + 资金分×0.45
  级别：≥75 强烈异动 / ≥50 异动 / ≥30 关注 / 否则 正常

CLI：
  python market_monitor.py --watch 600000,000001
  python market_monitor.py --watch 600000 --json
  python market_monitor.py --watchlist ./market-monitor/watchlist.json
  python market_monitor.py --watch 600000 --alerts ./market-monitor/alerts.jsonl

依赖：requests（缺省自动回退 urllib，均为零额外配置）
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


# ============================================================================
# 量化算法层（纯函数，无 IO，便于测试与调参）
# ============================================================================

# 默认阈值（可用 --thresholds JSON 覆盖）
DEFAULT_THRESHOLDS = {
    "vr_watch": 2.0,        # 量比关注线
    "vr_active": 3.0,       # 量比活跃线
    "vr_extreme": 5.0,      # 量比极端线
    "to_watch": 3.0,        # 换手率关注线（%）
    "to_active": 7.0,       # 换手率活跃线
    "to_extreme": 15.0,     # 换手率极端线
    "to_cold": 1.0,         # 换手率冷清线（大盘蓝筹可下调，如 0.3）
    "to_hist_ratio": 2.0,   # 换手率 ≥ 历史均值该倍数视为相对异动
    "flow_watch": 0.0,      # 主力净流入关注线（元，>0 即关注净流入）
    "flow_big": 5e7,        # 主力净流入 ≥ 5000 万视为大额
    "alert_score": 50,      # 综合分 ≥ 该值输出异动告警
}

# 综合评分权重：资金面权重最高，量比次之
WEIGHTS = {"volume_ratio": 0.30, "turnover": 0.25, "capital_flow": 0.45}


def classify_volume_ratio(vr, th=None):
    """量比分档。返回 (级别, 描述)；vr 为 None 返回 unknown。"""
    if vr is None:
        return "unknown", "量比数据缺失"
    th = {**DEFAULT_THRESHOLDS, **(th or {})}
    if vr >= th["vr_extreme"]:
        return "extreme", f"量比极端放大（{vr:.2f} ≥ {th['vr_extreme']:.1f}）"
    if vr >= th["vr_active"]:
        return "active", f"量比显著放大（{vr:.2f} ≥ {th['vr_active']:.1f}）"
    if vr >= th["vr_watch"]:
        return "watch", f"量比温和放大（{vr:.2f} ≥ {th['vr_watch']:.1f}）"
    return "normal", f"量比正常（{vr:.2f}）"


def classify_turnover(rate, th=None):
    """换手率分档（绝对阈值）。rate 单位 %。"""
    if rate is None:
        return "unknown", "换手率数据缺失"
    th = {**DEFAULT_THRESHOLDS, **(th or {})}
    if rate >= th["to_extreme"]:
        return "extreme", f"换手率极端（{rate:.2f}% ≥ {th['to_extreme']:.0f}%），筹码剧烈换手"
    if rate >= th["to_active"]:
        return "active", f"换手率高企（{rate:.2f}% ≥ {th['to_active']:.0f}%）"
    if rate >= th["to_watch"]:
        return "watch", f"换手率活跃（{rate:.2f}% ≥ {th['to_watch']:.0f}%）"
    if rate < th["to_cold"]:
        return "cold", f"换手率冷清（{rate:.2f}% < {th['to_cold']:.1f}%）"
    return "normal", f"换手率正常（{rate:.2f}%）"


def score_volume_ratio(vr, th=None):
    """量比 → 0~100 分。1.0 以下 0 分，极端线以上 100 分，中间线性。"""
    if vr is None or vr <= 1.0:
        return 0.0
    th = {**DEFAULT_THRESHOLDS, **(th or {})}
    span = max(th["vr_extreme"] - 1.0, 1e-9)
    return min(100.0, (vr - 1.0) / span * 100.0)


def score_turnover(rate, hist_avg=None, th=None):
    """换手率 → 0~100 分。绝对档 + 相对历史倍数取较高者。"""
    if rate is None:
        return 0.0
    th = {**DEFAULT_THRESHOLDS, **(th or {})}
    span = max(th["to_extreme"], 1e-9)
    abs_score = min(100.0, rate / span * 100.0)
    rel_score = 0.0
    if hist_avg and hist_avg > 0:
        ratio = rate / hist_avg
        if ratio >= th["to_hist_ratio"]:
            # 2 倍历史均值 → 60 分起步，3 倍以上线性到 100
            rel_score = min(100.0, 60.0 + (ratio - th["to_hist_ratio"]) * 40.0)
    return max(abs_score, rel_score)


def score_capital_flow(main_net_in, amount=None, th=None):
    """资金面 → 0~100 分 + 方向信号。

    main_net_in: 当日主力净流入（元，负为净流出）
    amount:      当日成交额（元，可选，用于算净流入占比）
    """
    th = {**DEFAULT_THRESHOLDS, **(th or {})}
    if main_net_in is None:
        return 0.0, "unknown", "资金流数据缺失"
    direction = "inflow" if main_net_in > 0 else ("outflow" if main_net_in < 0 else "flat")

    # 绝对额打分：0 → 0 分，flow_big（5000 万）→ 80 分，2 倍 → 100 分
    abs_val = abs(main_net_in)
    big = max(th["flow_big"], 1e-9)
    abs_score = min(100.0, abs_val / big * 80.0) if abs_val <= big \
        else min(100.0, 80.0 + (abs_val - big) / big * 20.0)

    # 占比加分：净流入占成交额 >10% 补到满分
    ratio_bonus = 0.0
    if amount and amount > 0:
        ratio = main_net_in / amount
        if abs(ratio) >= 0.10:
            ratio_bonus = 20.0
        elif abs(ratio) >= 0.05:
            ratio_bonus = 10.0

    score = min(100.0, abs_score + ratio_bonus)
    return score, direction, None


def composite_score(vr_score, to_score, flow_score):
    """三维加权综合分（0~100）。"""
    return (vr_score * WEIGHTS["volume_ratio"]
            + to_score * WEIGHTS["turnover"]
            + flow_score * WEIGHTS["capital_flow"])


def composite_level(score, th=None):
    """综合分 → 级别。"""
    th = {**DEFAULT_THRESHOLDS, **(th or {})}
    if score >= 75:
        return "strong"
    if score >= th["alert_score"]:
        return "alert"
    if score >= 30:
        return "watch"
    return "normal"


def volume_direction_signal(vr, change_pct):
    """量价配合信号：放量+涨=上攻，放量+跌=出逃，缩量=观望。"""
    if vr is None or change_pct is None:
        return "unknown"
    if vr >= DEFAULT_THRESHOLDS["vr_watch"]:
        return "bullish_volume" if change_pct > 0 else "bearish_volume"
    return "calm"


def evaluate(quote, flow=None, hist_turnout=None, th=None):
    """对单只个股做完整评估。

    quote: {"code","name","price","change_pct","volume_ratio","turnover","amount"}
    flow:  {"main_net_in": float|None, "super_net_in": ..., "big_net_in": ...}（可选）
    返回含各维度分数、信号、综合分与级别的 dict。
    """
    th = {**DEFAULT_THRESHOLDS, **(th or {})}
    vr = quote.get("volume_ratio")
    to = quote.get("turnover")
    chg = quote.get("change_pct")

    vr_level, vr_desc = classify_volume_ratio(vr, th)
    to_level, to_desc = classify_turnover(to, th)
    vr_s = score_volume_ratio(vr, th)
    to_s = score_turnover(to, hist_turnout, th)

    flow = flow or {}
    flow_s, flow_dir, flow_err = score_capital_flow(
        flow.get("main_net_in"), quote.get("amount"), th)

    total = composite_score(vr_s, to_s, flow_s)
    level = composite_level(total, th)

    signals = []
    vd = volume_direction_signal(vr, chg)
    if vd == "bullish_volume":
        signals.append("放量上攻：量价配合偏多")
    elif vd == "bearish_volume":
        signals.append("放量下跌：警惕资金出逃")
    if flow_dir == "inflow" and flow.get("main_net_in") and \
            flow["main_net_in"] >= th["flow_big"]:
        signals.append("主力大额净流入")
    if flow_dir == "outflow" and flow.get("main_net_in") and \
            abs(flow["main_net_in"]) >= th["flow_big"]:
        signals.append("主力大额净流出")

    return {
        "code": quote.get("code"),
        "name": quote.get("name"),
        "price": quote.get("price"),
        "change_pct": chg,
        "volume_ratio": vr,
        "volume_ratio_level": vr_level,
        "volume_ratio_desc": vr_desc,
        "turnover": to,
        "turnover_level": to_level,
        "turnover_desc": to_desc,
        "capital_flow": flow,
        "capital_flow_direction": flow_dir,
        "capital_flow_error": flow_err,
        "scores": {
            "volume_ratio": round(vr_s, 1),
            "turnover": round(to_s, 1),
            "capital_flow": round(flow_s, 1),
            "composite": round(total, 1),
        },
        "level": level,
        "signals": signals,
        "is_alert": total >= th["alert_score"],
        "evaluated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


# ============================================================================
# 采集层（东财主源 + 腾讯备源，自动降级）
# ============================================================================


def _http_get(url, encoding="utf-8", timeout=10):
    """GET 文本，requests 优先，缺失时用 urllib 兜底。"""
    try:
        import requests
        resp = requests.get(url, timeout=timeout, headers={
            "User-Agent": "Mozilla/5.0 (market-monitor/1.0)",
            "Referer": "https://quote.eastmoney.com/",
        })
        resp.raise_for_status()
        if encoding:
            resp.encoding = encoding
        return resp.text
    except ImportError:
        from urllib.request import Request, urlopen
        req = Request(url, headers={
            "User-Agent": "Mozilla/5.0 (market-monitor/1.0)",
            "Referer": "https://quote.eastmoney.com/",
        })
        with urlopen(req, timeout=timeout) as f:
            return f.read().decode(encoding or "utf-8", errors="replace")


def _http_get_json(url, timeout=10, retries=2):
    """GET JSON，带重试（东财接口偏尔会断开连接，重试一次通常即恢复）。"""
    last_err = None
    for attempt in range(retries + 1):
        try:
            text = _http_get(url, encoding="utf-8", timeout=timeout)
            return json.loads(text)
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise
        except Exception as e:  # 网络/超时/连接被断 → 重试
            last_err = e
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
    raise last_err


# 东财 push2 镜像域名：主域名断连时逐个降级（delay 源同样提供实时/资金流数据）
EASTMONEY_HOSTS = ["push2.eastmoney.com", "push2delay.eastmoney.com"]


def _eastmoney_get_json(path, timeout=10):
    """对东财 path（以 / 开头）依次尝试镜像域名，每域名带重试，全失败返回 None。"""
    for host in EASTMONEY_HOSTS:
        try:
            return _http_get_json(f"https://{host}{path}", timeout=timeout)
        except Exception:
            continue
    return None


def normalize_symbol(code):
    """股票代码 → (secid, 带前缀代码)。如 600000 → ("1.600000", "sh600000")。"""
    code = str(code).strip()
    for prefix in ("sh", "sz", "bj"):
        if code.lower().startswith(prefix):
            code = code[len(prefix):]
            break
    code = code.split(".")[0]
    if code.isdigit():
        code = code.zfill(6)
    if code.startswith(("60", "68", "90", "51", "58")):
        return f"1.{code}", f"sh{code}"
    if code.startswith(("4", "8")):
        return f"0.{code}", f"bj{code}"
    # 其余 0/3（含创业板）开头均为深市 secid 前缀 0
    return f"0.{code}", f"sz{code}"


def fetch_quote_eastmoney(code, timeout=10):
    """东财实时快照。f10 量比(×100)、f8 换手率(×100)、f43 现价(×100)、f48 成交额。"""
    secid, _ = normalize_symbol(code)
    path = ("/api/qt/stock/get"
            f"?secid={secid}&invt=2&fltt=1"
            "&fields=f43,f44,f45,f46,f47,f48,f50,f57,f58,f60,f8,f10,f168,f169,f170")
    data = _eastmoney_get_json(path, timeout=timeout)
    d = (data or {}).get("data") or {}
    if not d.get("f57"):
        return None

    def _scaled(v, factor=100.0):
        # fltt=1 时东财返回整数放大值；已是 float 则不缩放
        if v is None or v == "-":
            return None
        try:
            fv = float(v)
        except (TypeError, ValueError):
            return None
        return fv / factor if isinstance(v, int) else fv

    return {
        "code": d.get("f57"),
        "name": d.get("f58"),
        "price": _scaled(d.get("f43")),
        "prev_close": _scaled(d.get("f60")),
        "change_pct": _scaled(d.get("f170")),
        "volume_ratio": _scaled(d.get("f10")),
        "turnover": _scaled(d.get("f8")) or _scaled(d.get("f168")),
        "amount": float(d["f48"]) if d.get("f48") not in (None, "-") else None,
        "source": "eastmoney",
    }


def fetch_quote_tencent(code, timeout=10):
    """腾讯行情备源（GBK）。v_sh600000="1~名称~代码~现价~昨收~今开~...~"。

    常用字段位：3 现价 / 4 昨收 / 31 涨跌 / 32 涨跌% / 37 成交额(万) /
    38 换手率 / 49 量比（不同行情版本位号可能漂移，解析失败置 None）。
    """
    _, full = normalize_symbol(code)
    url = f"https://qt.gtimg.cn/q={full}"
    text = _http_get(url, encoding="gbk", timeout=timeout)
    if "=" not in text:
        return None
    payload = text.split("=", 1)[1].strip().strip(';').strip('"')
    parts = payload.split("~")
    if len(parts) < 40:
        return None

    def _f(idx):
        try:
            return float(parts[idx])
        except (IndexError, ValueError):
            return None

    price, prev = _f(3), _f(4)
    change_pct = _f(32)
    if change_pct is None and price is not None and prev:
        change_pct = (price - prev) / prev * 100.0
    amount_wan = _f(37)
    return {
        "code": parts[2] if len(parts) > 2 else code,
        "name": parts[1] if len(parts) > 1 else None,
        "price": price,
        "prev_close": prev,
        "change_pct": change_pct,
        "volume_ratio": _f(49),
        "turnover": _f(38),
        "amount": amount_wan * 1e4 if amount_wan is not None else None,
        "source": "tencent",
    }


def fetch_quote(code, timeout=10):
    """主源东财，失败/缺字段自动降级腾讯。返回 quote dict 或 None。"""
    try:
        q = fetch_quote_eastmoney(code, timeout=timeout)
        if q and q.get("volume_ratio") is not None:
            return q
    except Exception:
        pass
    try:
        return fetch_quote_tencent(code, timeout=timeout)
    except Exception:
        return None


def fetch_capital_flow(code, timeout=10):
    """东财分时资金流（当日累计）。返回主力/超大单/大单净流入（元）。

    网络/接口异常时返回 None（资金面降级为缺失，不阻断行情评估）。
    """
    secid, _ = normalize_symbol(code)
    path = ("/api/qt/stock/fflow/kline/get"
            f"?lmt=0&klt=1&secid={secid}"
            "&fields1=f1,f2,f3,f7"
            "&fields2=f51,f52,f53,f54,f55,f56")
    data = _eastmoney_get_json(path, timeout=timeout)
    klines = ((data or {}).get("data") or {}).get("klines") or []
    if not klines:
        return None
    # 最后一行即当日最新累计：time,主力净流入,小单,中单,大单,超大单
    last = klines[-1].split(",")
    try:
        return {
            "time": last[0],
            "main_net_in": float(last[1]),
            "small_net_in": float(last[2]),
            "mid_net_in": float(last[3]),
            "big_net_in": float(last[4]),
            "super_net_in": float(last[5]),
            "source": "eastmoney",
        }
    except (IndexError, ValueError):
        return None


# ============================================================================
# 监控编排层
# ============================================================================


def monitor(codes, thresholds=None, hist_turnout_map=None,
            quote_fetcher=None, flow_fetcher=None):
    """批量监控。quote_fetcher/flow_fetcher 可注入用于测试。"""
    quote_fetcher = quote_fetcher or fetch_quote
    flow_fetcher = flow_fetcher or fetch_capital_flow
    hist_turnout_map = hist_turnout_map or {}
    results = []
    for code in codes:
        quote = None
        try:
            quote = quote_fetcher(code)
        except Exception:
            quote = None
        if not quote:
            results.append({
                "code": str(code), "error": "行情获取失败（网络/代码无效）",
            })
            continue
        flow = None
        try:
            flow = flow_fetcher(code)
        except Exception:
            flow = None
        results.append(evaluate(
            quote, flow,
            hist_turnout=hist_turnout_map.get(str(code)),
            th=thresholds,
        ))
    return results


def format_report_text(results):
    """渲染人类可读监控报告。"""
    level_cn = {"strong": "🔴 强烈异动", "alert": "🟠 异动",
                "watch": "🟡 关注", "normal": "🟢 正常"}
    lines = [f"📊 行情异动监控报告（{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}）",
             "=" * 46]
    for r in results:
        if "error" in r:
            lines.append(f"❌ {r['code']}：{r['error']}")
            continue
        s = r["scores"]
        # 停牌/未开盘时 price/change_pct 可能为 None（v1.7：此前直接格式化导致 TypeError 崩溃）
        price_txt = f"{r['price']}" if r.get("price") is not None else "—"
        cp = r.get("change_pct")
        change_txt = f"{cp:+.2f}%" if cp is not None else "—"
        lines.append(
            f"\n{level_cn.get(r['level'], r['level'])} {r['name']}（{r['code']}）"
            f"  现价 {price_txt}  涨跌 {change_txt}  综合分 {s['composite']}"
        )
        lines.append(f"  · {r['volume_ratio_desc']}"
                     f"｜评分 {s['volume_ratio']}")
        lines.append(f"  · {r['turnover_desc']}"
                     f"｜评分 {s['turnover']}")
        flow = r.get("capital_flow") or {}
        main_in = flow.get("main_net_in")
        if main_in is None:
            lines.append(f"  · 资金流：{r.get('capital_flow_error') or '未获取'}"
                         f"｜评分 {s['capital_flow']}")
        else:
            wan = main_in / 1e4
            direction = "净流入" if main_in >= 0 else "净流出"
            lines.append(f"  · 主力资金{direction} {abs(wan):,.0f} 万元"
                         f"（超大单 {flow.get('super_net_in', 0) / 1e4:,.0f} 万 / "
                         f"大单 {flow.get('big_net_in', 0) / 1e4:,.0f} 万）"
                         f"｜评分 {s['capital_flow']}")
        for sig in r["signals"]:
            lines.append(f"  ⚑ {sig}")
    alerts = [r for r in results if r.get("is_alert")]
    lines.append("\n" + "-" * 46)
    if alerts:
        lines.append(f"⚠️ 共 {len(alerts)} 只触发异动告警："
                     + "、".join(f"{r['name']}({r['code']})" for r in alerts))
        lines.append("💡 可将本报告通过邮件/企微发送（复用本 skill Phase 2/5 发送通道），"
                     "或配置定时任务周期运行。")
    else:
        lines.append("✅ 无个股触发异动告警。")
    return "\n".join(lines)


def load_watchlist(path):
    """读取 watchlist.json：{"codes": ["600000"], "hist_turnout": {"600000": 2.1},
    "thresholds": {...}}"""
    p = Path(path)
    if not p.exists():
        return {"codes": [], "hist_turnout": {}, "thresholds": None}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return {
            "codes": data.get("codes", []),
            "hist_turnout": data.get("hist_turnout", {}),
            "thresholds": data.get("thresholds"),
        }
    except (json.JSONDecodeError, OSError):
        return {"codes": [], "hist_turnout": {}, "thresholds": None}


def save_watchlist(path, codes, hist_turnout=None, thresholds=None):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {"codes": list(codes),
               "hist_turnout": hist_turnout or {},
               "thresholds": thresholds}
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    return str(p)


def append_alerts(path, results):
    """把触发告警的结果追加写入 JSONL（供后续复盘/通知）。返回写入条数。"""
    alerts = [r for r in results if r.get("is_alert")]
    if not alerts:
        return 0
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8", newline="\n") as f:
        for r in alerts:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return len(alerts)


# ============================================================================
# CLI
# ============================================================================


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="A 股量比/换手率/资金流异动监控（量化综合评分）")
    parser.add_argument("--watch", help="股票代码，逗号分隔（如 600000,000001）")
    parser.add_argument("--watchlist", help="watchlist.json 路径")
    parser.add_argument("--save-watchlist", action="store_true",
                        help="把 --watch 的代码保存为 watchlist.json"
                             "（未指定 --watchlist 时默认 ./market-monitor/watchlist.json）")
    parser.add_argument("--thresholds", help="阈值 JSON 字符串（覆盖默认）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--alerts", help="告警 JSONL 落盘路径")
    args = parser.parse_args(argv)

    codes = []
    hist_map = {}
    thresholds = None
    if args.watchlist:
        wl = load_watchlist(args.watchlist)
        codes = wl["codes"]
        hist_map = wl["hist_turnout"]
        thresholds = wl["thresholds"]
    if args.watch:
        codes = [c.strip() for c in args.watch.split(",") if c.strip()]
    if args.thresholds:
        try:
            thresholds = {**(thresholds or {}), **json.loads(args.thresholds)}
        except json.JSONDecodeError:
            print(json.dumps({"error": "--thresholds 不是合法 JSON"},
                             ensure_ascii=False))
            return 2
    if not codes:
        print(json.dumps({"error": "请用 --watch 或 --watchlist 指定股票代码"},
                         ensure_ascii=False))
        return 2

    def _info(msg):
        # v1.7：--json 模式下提示语走 stderr，保证 stdout 是纯 JSON 帧
        print(msg, file=sys.stderr if args.json else sys.stdout)

    if args.save_watchlist:
        # v1.6.1：未配 --watchlist 时用默认路径，不再静默跳过
        wl_path = args.watchlist or str(Path("market-monitor") / "watchlist.json")
        save_watchlist(wl_path, codes, hist_map, thresholds)
        _info(f"（watchlist 已保存至 {wl_path}）")

    results = monitor(codes, thresholds=thresholds, hist_turnout_map=hist_map)

    if args.alerts:
        n = append_alerts(args.alerts, results)
        if n:
            _info(f"（{n} 条告警已追加写入 {args.alerts}）")

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        print(format_report_text(results))
    # 有告警退出码 1（便于定时任务判定）。v1.7 修复：单只行情失败不再短路，
    # 否则其余股票的告警会被退出码漏报
    return 1 if any(r.get("is_alert") for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
