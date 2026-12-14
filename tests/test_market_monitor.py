#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""market_monitor.py 回归测试（v1.5 新增）

覆盖：
- 量化算法层：量比/换手率分档与评分、资金面评分、综合加权、量价信号
- evaluate 完整评估（含资金缺失降级）
- normalize_symbol 市场前缀路由
- monitor 编排（fake fetcher 注入，不依赖网络）
- watchlist / alerts JSONL 持久化（tmp_path）
- CLI 参数与退出码
"""
from __future__ import annotations

import json
import sys

import pytest

import market_monitor as mm


# ============================================================================
# 分档与评分（纯函数）
# ============================================================================


class TestClassifyVolumeRatio:
    def test_extreme(self):
        assert mm.classify_volume_ratio(5.2)[0] == "extreme"

    def test_active(self):
        assert mm.classify_volume_ratio(3.5)[0] == "active"

    def test_watch(self):
        assert mm.classify_volume_ratio(2.4)[0] == "watch"

    def test_normal(self):
        assert mm.classify_volume_ratio(1.1)[0] == "normal"

    def test_none_unknown(self):
        assert mm.classify_volume_ratio(None)[0] == "unknown"

    def test_custom_thresholds(self):
        assert mm.classify_volume_ratio(1.6, {"vr_watch": 1.5})[0] == "watch"


class TestClassifyTurnover:
    def test_extreme(self):
        assert mm.classify_turnover(16.0)[0] == "extreme"

    def test_active(self):
        assert mm.classify_turnover(8.5)[0] == "active"

    def test_watch(self):
        assert mm.classify_turnover(4.2)[0] == "watch"

    def test_normal(self):
        assert mm.classify_turnover(1.8)[0] == "normal"

    def test_cold(self):
        assert mm.classify_turnover(0.5)[0] == "cold"

    def test_cold_line_configurable(self):
        # 大盘蓝筹换手普遍偏低，冷清线应可下调（0.5% 不再判冷清）
        assert mm.classify_turnover(0.5, {"to_cold": 0.3})[0] == "normal"

    def test_none_unknown(self):
        assert mm.classify_turnover(None)[0] == "unknown"


class TestScoreVolumeRatio:
    def test_below_one_zero(self):
        assert mm.score_volume_ratio(0.8) == 0.0

    def test_none_zero(self):
        assert mm.score_volume_ratio(None) == 0.0

    def test_extreme_full(self):
        assert mm.score_volume_ratio(5.0) == pytest.approx(100.0)

    def test_cap_at_100(self):
        assert mm.score_volume_ratio(20.0) == 100.0

    def test_mid_linear(self):
        # (3-1)/(5-1)*100 = 50
        assert mm.score_volume_ratio(3.0) == pytest.approx(50.0)


class TestScoreTurnover:
    def test_none_zero(self):
        assert mm.score_turnover(None) == 0.0

    def test_absolute_scale(self):
        assert mm.score_turnover(15.0) == pytest.approx(100.0)
        assert mm.score_turnover(7.5) == pytest.approx(50.0)

    def test_relative_hist_2x_floor(self):
        # 换手 4% 绝对分 26.7，但为历史均值 2 倍 → 相对分 60 生效
        assert mm.score_turnover(4.0, hist_avg=2.0) == pytest.approx(60.0)

    def test_relative_hist_3x_full(self):
        assert mm.score_turnover(6.0, hist_avg=2.0) == pytest.approx(100.0)

    def test_hist_zero_ignored(self):
        assert mm.score_turnover(3.0, hist_avg=0) == pytest.approx(20.0)


class TestScoreCapitalFlow:
    def test_none_zero(self):
        assert mm.score_capital_flow(None)[0] == 0.0
        assert mm.score_capital_flow(None)[1] == "unknown"

    def test_inflow_direction(self):
        score, direction, err = mm.score_capital_flow(5e7)
        assert direction == "inflow"
        assert err is None
        assert score == pytest.approx(80.0)  # 恰为 flow_big → 80 分

    def test_outflow_direction(self):
        _, direction, _ = mm.score_capital_flow(-1.0)
        assert direction == "outflow"

    def test_flat(self):
        _, direction, _ = mm.score_capital_flow(0.0)
        assert direction == "flat"

    def test_ratio_bonus(self):
        # 净流入 3000 万（48 分）+ 占成交额 12%（+20）= 68
        score, _, _ = mm.score_capital_flow(3e7, amount=2.5e8)
        assert score == pytest.approx(68.0)

    def test_cap_100(self):
        score, _, _ = mm.score_capital_flow(5e9, amount=1e9)
        assert score == 100.0


class TestComposite:
    def test_weights(self):
        # 100*0.30 + 100*0.25 + 100*0.45 = 100
        assert mm.composite_score(100, 100, 100) == pytest.approx(100.0)
        # 只有资金面拉满 → 45
        assert mm.composite_score(0, 0, 100) == pytest.approx(45.0)

    def test_levels(self):
        assert mm.composite_level(80) == "strong"
        assert mm.composite_level(55) == "alert"
        assert mm.composite_level(35) == "watch"
        assert mm.composite_level(10) == "normal"


class TestVolumeDirectionSignal:
    def test_bullish(self):
        assert mm.volume_direction_signal(2.5, 3.0) == "bullish_volume"

    def test_bearish(self):
        assert mm.volume_direction_signal(2.5, -3.0) == "bearish_volume"

    def test_calm(self):
        assert mm.volume_direction_signal(1.2, 5.0) == "calm"

    def test_unknown(self):
        assert mm.volume_direction_signal(None, 1.0) == "unknown"


# ============================================================================
# evaluate 完整评估
# ============================================================================


def _hot_quote():
    return {
        "code": "600000", "name": "浦发银行", "price": 10.5,
        "change_pct": 5.2, "volume_ratio": 3.5,
        "turnover": 8.0, "amount": 5e8,
    }


class TestEvaluate:
    def test_full_with_flow(self):
        flow = {"main_net_in": 8e7, "super_net_in": 5e7, "big_net_in": 3e7}
        r = mm.evaluate(_hot_quote(), flow)
        assert r["level"] in ("alert", "strong")
        assert r["is_alert"] is True
        assert r["volume_ratio_level"] == "active"
        assert r["turnover_level"] == "active"
        assert r["capital_flow_direction"] == "inflow"
        assert "放量上攻：量价配合偏多" in r["signals"]
        assert "主力大额净流入" in r["signals"]
        assert r["scores"]["composite"] == (
            round(mm.composite_score(r["scores"]["volume_ratio"],
                                     r["scores"]["turnover"],
                                     r["scores"]["capital_flow"]), 1)
        )

    def test_cold_stock_normal(self):
        quote = {"code": "600001", "name": "冷清股", "price": 5.0,
                 "change_pct": 0.1, "volume_ratio": 0.8,
                 "turnover": 0.6, "amount": 1e7}
        r = mm.evaluate(quote, {"main_net_in": -1e3})
        assert r["level"] == "normal"
        assert r["is_alert"] is False
        assert r["signals"] == []

    def test_flow_missing_degrades(self):
        r = mm.evaluate(_hot_quote(), None)
        assert r["capital_flow_direction"] == "unknown"
        assert r["scores"]["capital_flow"] == 0.0
        # 仍能出综合分（量比+换手贡献）
        assert r["scores"]["composite"] > 0

    def test_bearish_volume_signal(self):
        q = _hot_quote()
        q["change_pct"] = -4.0
        r = mm.evaluate(q, None)
        assert "放量下跌：警惕资金出逃" in r["signals"]


# ============================================================================
# 代码规范化与采集辅助
# ============================================================================


class TestNormalizeSymbol:
    def test_sh(self):
        assert mm.normalize_symbol("600000") == ("1.600000", "sh600000")

    def test_sz(self):
        assert mm.normalize_symbol("000001") == ("0.000001", "sz000001")

    def test_cyb(self):
        assert mm.normalize_symbol("300750") == ("0.300750", "sz300750")

    def test_kcb(self):
        assert mm.normalize_symbol("688981") == ("1.688981", "sh688981")

    def test_with_prefix(self):
        assert mm.normalize_symbol("sh600000") == ("1.600000", "sh600000")
        assert mm.normalize_symbol("SZ000001") == ("0.000001", "sz000001")

    def test_bj(self):
        assert mm.normalize_symbol("830799")[0] == "0.830799"


class TestFetcherResilience:
    """采集层容错：网络异常必须降级返回 None，不得抛异常。"""

    def test_capital_flow_network_error_returns_none(self, monkeypatch):
        def boom(url, timeout=10, retries=2):
            raise ConnectionError("Remote end closed connection")

        monkeypatch.setattr(mm, "_http_get_json", boom)
        assert mm.fetch_capital_flow("300750") is None

    def test_eastmoney_quote_network_error_returns_none(self, monkeypatch):
        def boom(url, timeout=10, retries=2):
            raise ConnectionError("network down")

        monkeypatch.setattr(mm, "_http_get_json", boom)
        assert mm.fetch_quote_eastmoney("600000") is None

    def test_http_get_json_retries_then_raises(self, monkeypatch):
        calls = {"n": 0}

        def flaky(url, encoding="utf-8", timeout=10):
            calls["n"] += 1
            if calls["n"] < 3:
                raise ConnectionError("transient")
            return '{"ok": true}'

        monkeypatch.setattr(mm, "_http_get", flaky)
        monkeypatch.setattr(mm.time, "sleep", lambda s: None)
        assert mm._http_get_json("http://x") == {"ok": True}
        assert calls["n"] == 3  # 前两次失败，第三次成功


# ============================================================================
# monitor 编排（fake fetcher）
# ============================================================================


class TestMonitor:
    def test_success_with_flow(self):
        def fake_quote(code):
            return _hot_quote()

        def fake_flow(code):
            return {"main_net_in": 6e7, "super_net_in": 4e7, "big_net_in": 2e7}

        results = mm.monitor(["600000"], quote_fetcher=fake_quote,
                             flow_fetcher=fake_flow)
        assert len(results) == 1
        assert results[0]["code"] == "600000"
        assert results[0]["is_alert"] is True

    def test_quote_failure_returns_error_entry(self):
        results = mm.monitor(["999999"], quote_fetcher=lambda c: None,
                             flow_fetcher=lambda c: None)
        assert "error" in results[0]

    def test_fetcher_exception_caught(self):
        def boom(code):
            raise RuntimeError("network down")

        results = mm.monitor(["600000"], quote_fetcher=boom,
                             flow_fetcher=boom)
        assert "error" in results[0]

    def test_flow_exception_degrades_but_evaluates(self):
        def boom(code):
            raise RuntimeError("flow api down")

        results = mm.monitor(["600000"], quote_fetcher=lambda c: _hot_quote(),
                             flow_fetcher=boom)
        assert "error" not in results[0]
        assert results[0]["capital_flow_direction"] == "unknown"

    def test_hist_turnout_map_applied(self):
        quote = {"code": "600001", "name": "X", "price": 5.0,
                 "change_pct": 1.0, "volume_ratio": 1.2,
                 "turnover": 4.0, "amount": 1e8}
        r_low = mm.monitor(["600001"], quote_fetcher=lambda c: quote,
                           flow_fetcher=lambda c: None)[0]
        r_high = mm.monitor(["600001"], quote_fetcher=lambda c: quote,
                            flow_fetcher=lambda c: None,
                            hist_turnout_map={"600001": 1.0})[0]
        # 历史均值 1% 时换手 4% = 4 倍 → 相对分更高
        assert r_high["scores"]["turnover"] > r_low["scores"]["turnover"]


# ============================================================================
# 报告渲染与持久化
# ============================================================================


class TestReportAndPersistence:
    def test_report_text_contains_key_items(self):
        results = mm.monitor(["600000"],
                             quote_fetcher=lambda c: _hot_quote(),
                             flow_fetcher=lambda c: {"main_net_in": 8e7,
                                                     "super_net_in": 5e7,
                                                     "big_net_in": 3e7})
        text = mm.format_report_text(results)
        assert "行情异动监控报告" in text
        assert "浦发银行" in text
        assert "主力资金净流入" in text
        assert "触发异动告警" in text

    def test_report_text_handles_error_entry(self):
        text = mm.format_report_text([{"code": "999", "error": "行情获取失败"}])
        assert "❌ 999" in text

    def test_report_text_no_alert(self):
        quote = {"code": "600001", "name": "冷清股", "price": 5.0,
                 "change_pct": 0.0, "volume_ratio": 0.9,
                 "turnover": 0.5, "amount": 1e7}
        results = mm.monitor(["600001"], quote_fetcher=lambda c: quote,
                             flow_fetcher=lambda c: None)
        text = mm.format_report_text(results)
        assert "无个股触发异动告警" in text

    def test_watchlist_roundtrip(self, tmp_path):
        wl_path = tmp_path / "watchlist.json"
        mm.save_watchlist(wl_path, ["600000", "000001"],
                          hist_turnout={"600000": 2.1},
                          thresholds={"alert_score": 60})
        wl = mm.load_watchlist(wl_path)
        assert wl["codes"] == ["600000", "000001"]
        assert wl["hist_turnout"]["600000"] == 2.1
        assert wl["thresholds"]["alert_score"] == 60

    def test_load_watchlist_missing_or_broken(self, tmp_path):
        assert mm.load_watchlist(tmp_path / "none.json")["codes"] == []
        bad = tmp_path / "bad.json"
        bad.write_text("{oops", encoding="utf-8")
        assert mm.load_watchlist(bad)["codes"] == []

    def test_append_alerts_jsonl(self, tmp_path):
        alerts_path = tmp_path / "alerts.jsonl"
        results = mm.monitor(["600000"],
                             quote_fetcher=lambda c: _hot_quote(),
                             flow_fetcher=lambda c: {"main_net_in": 8e7})
        n = mm.append_alerts(alerts_path, results)
        assert n >= 1
        lines = alerts_path.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == n
        assert json.loads(lines[0])["code"] == "600000"
        # 再追加一次 → 行数累加
        assert mm.append_alerts(alerts_path, results) == n
        assert len(alerts_path.read_text(encoding="utf-8").strip().splitlines()) == 2 * n

    def test_append_alerts_no_alert_zero(self, tmp_path):
        quote = {"code": "600001", "name": "冷清股", "price": 5.0,
                 "change_pct": 0.0, "volume_ratio": 0.9,
                 "turnover": 0.5, "amount": 1e7}
        results = mm.monitor(["600001"], quote_fetcher=lambda c: quote,
                             flow_fetcher=lambda c: None)
        assert mm.append_alerts(tmp_path / "a.jsonl", results) == 0


# ============================================================================
# CLI
# ============================================================================


class TestCli:
    def test_no_codes_returns_2(self, capsys):
        rc = mm.main([])
        assert rc == 2
        assert "error" in capsys.readouterr().out

    def test_bad_thresholds_returns_2(self, capsys):
        rc = mm.main(["--watch", "600000", "--thresholds", "{bad"])
        assert rc == 2
        assert "合法 JSON" in capsys.readouterr().out

    def test_watch_json_exit_1_on_alert(self, monkeypatch, capsys):
        monkeypatch.setattr(mm, "fetch_quote", lambda c: _hot_quote())
        monkeypatch.setattr(mm, "fetch_capital_flow",
                            lambda c: {"main_net_in": 8e7})
        rc = mm.main(["--watch", "600000", "--json"])
        assert rc == 1  # 触发告警
        out = json.loads(capsys.readouterr().out)
        assert out[0]["is_alert"] is True

    def test_watch_normal_exit_0(self, monkeypatch):
        quote = {"code": "600001", "name": "冷清股", "price": 5.0,
                 "change_pct": 0.0, "volume_ratio": 0.9,
                 "turnover": 0.5, "amount": 1e7}
        monkeypatch.setattr(mm, "fetch_quote", lambda c: quote)
        monkeypatch.setattr(mm, "fetch_capital_flow", lambda c: None)
        assert mm.main(["--watch", "600001"]) == 0

    def test_watchlist_flow(self, monkeypatch, tmp_path):
        wl_path = tmp_path / "wl.json"
        mm.save_watchlist(wl_path, ["600000"])
        monkeypatch.setattr(mm, "fetch_quote", lambda c: _hot_quote())
        # 资金面权重 45%，缺失时综合分不足以触发告警，故 mock 大额净流入
        monkeypatch.setattr(mm, "fetch_capital_flow",
                            lambda c: {"main_net_in": 8e7})
        alerts = tmp_path / "alerts.jsonl"
        rc = mm.main(["--watchlist", str(wl_path),
                      "--alerts", str(alerts), "--json"])
        assert rc == 1
        assert alerts.exists()
