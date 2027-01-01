#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Walk-forward backtest of the paper-trader strategy on real Gate.io candles.

It calls bot.py's own signal / entry / exit / accounting functions, so what is
measured here is the same engine that later runs live in paper mode, with the
same maker/taker fee, slippage and funding assumptions.

Usage:
    python backtest.py --tf 15m --days 84 --windows 3 --out backtest_results.md
    python backtest.py --tf 1h  --days 240 --windows 4 --out backtest_results.md
"""
import argparse
import time
from datetime import datetime, timezone

import bot

TF_MS = bot.TF_MS
DAY_MS = 86400 * 1000
WARMUP_BARS = 400
MAX_BACK_BARS = 9000  # Gate serves only the most recent ~10000 candles
TF_MAP = {"15m": 15 * 60 * 1000, "30m": 30 * 60 * 1000, "1h": 3600 * 1000, "4h": 4 * 3600 * 1000}

UNIVERSE = [
    "BTC_USDT", "ETH_USDT", "SOL_USDT", "XRP_USDT", "DOGE_USDT", "ADA_USDT", "AVAX_USDT",
    "LINK_USDT", "LTC_USDT", "BCH_USDT", "DOT_USDT", "UNI_USDT", "NEAR_USDT", "APT_USDT",
    "ARB_USDT", "OP_USDT", "SUI_USDT", "WLD_USDT", "TAO_USDT", "ENA_USDT", "PEPE_USDT",
    "FIL_USDT", "ATOM_USDT", "INJ_USDT",
]

# name -> config overrides on top of config.json
VARIANTS = [
    ("A 市价入场 (v1 基线)", {
        "entry_mode": "market", "trend_filter": False, "cooldown_bars_after_sl": 0,
        "stop_atr": 1.5, "tp_atr": 3.0, "breakeven_lock_r": 0.0, "breakeven_at_r": 1.0}),
    ("B 限价回踩+趋势过滤+冷却", {
        "entry_mode": "limit", "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 1.5, "tp_atr": 3.0, "breakeven_lock_r": 0.0, "breakeven_at_r": 1.0}),
    ("C B + 限价偏深 0.25ATR", {
        "entry_mode": "limit", "entry_limit_atr": 0.25, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 1.5, "tp_atr": 3.0, "breakeven_lock_r": 0.0, "breakeven_at_r": 1.0}),
    ("D B + 止损2.0/止盈4.0", {
        "entry_mode": "limit", "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 2.0, "tp_atr": 4.0, "breakeven_lock_r": 0.0, "breakeven_at_r": 1.0}),
    ("E B 去掉趋势过滤", {
        "entry_mode": "limit", "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": False, "cooldown_bars_after_sl": 8,
        "stop_atr": 1.5, "tp_atr": 3.0, "breakeven_lock_r": 0.0, "breakeven_at_r": 1.0}),
    ("F D + 保本锁 0.2R", {
        "entry_mode": "limit", "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 2.0, "tp_atr": 4.0, "breakeven_lock_r": 0.2, "breakeven_at_r": 1.0}),
    ("G D + 不保本", {
        "entry_mode": "limit", "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 2.0, "tp_atr": 4.0, "breakeven_lock_r": 0.0, "breakeven_at_r": 99.0}),
    ("H 限价+趋势+冷却+追踪止损2.0ATR", {
        "entry_mode": "limit", "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 2.5, "tp_atr": 50.0, "breakeven_at_r": 99.0, "trail_atr": 2.0, "trail_start_r": 1.0}),
    ("I 同H 止损2.0 追踪1.5ATR", {
        "entry_mode": "limit", "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 2.0, "tp_atr": 50.0, "breakeven_at_r": 99.0, "trail_atr": 1.5, "trail_start_r": 1.0}),
    ("J 市价+追踪止损 (对照H)", {
        "entry_mode": "market", "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 2.5, "tp_atr": 50.0, "breakeven_at_r": 99.0, "trail_atr": 2.0, "trail_start_r": 1.0}),
    ("K G + 只做24h波动≥5%的币", {
        "entry_mode": "limit", "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 2.0, "tp_atr": 4.0, "breakeven_lock_r": 0.0, "breakeven_at_r": 99.0,
        "min_abs_change_24h": 5.0}),
    ("L 突破40根+追踪2ATR", {
        "strategy": "breakout", "breakout_bars": 40, "entry_mode": "market",
        "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 2.5, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 2.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0}),
    ("M 突破16根+追踪2ATR", {
        "strategy": "breakout", "breakout_bars": 16, "entry_mode": "market",
        "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 2.5, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 2.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0}),
    ("N 突破96根+追踪2ATR", {
        "strategy": "breakout", "breakout_bars": 96, "entry_mode": "market",
        "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 2.5, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 2.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0}),
    ("O 突破40根 固定3R止盈", {
        "strategy": "breakout", "breakout_bars": 40, "entry_mode": "market",
        "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 1.5, "tp_atr": 4.5, "breakeven_at_r": 99.0,
        "trail_atr": 0.0, "min_abs_change_24h": 0.0}),
    ("P L + 限价回踩入场", {
        "strategy": "breakout", "breakout_bars": 40, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 2.5, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 2.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0}),
    ("Q N + 限价回踩入场", {
        "strategy": "breakout", "breakout_bars": 96, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 2.5, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 2.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0}),
    ("R P + 追踪1.5ATR 只在24h波动≥4%", {
        "strategy": "breakout", "breakout_bars": 40, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 8,
        "stop_atr": 2.5, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 1.5, "trail_start_r": 1.0, "min_abs_change_24h": 4.0}),
]

# 1h suites: fewer trades, bigger moves, cost per trade much smaller relative to ATR
VARIANTS_1H = [
    ("V1 突破48h+止损3ATR+追踪3ATR+限价", {
        "strategy": "breakout", "breakout_bars": 48, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 240,
        "stop_atr": 3.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 3.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
    ("V2 V1 市价入场 (对照)", {
        "strategy": "breakout", "breakout_bars": 48, "entry_mode": "market",
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 240,
        "stop_atr": 3.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 3.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
    ("V3 突破24h+止损2.5+追踪2.5", {
        "strategy": "breakout", "breakout_bars": 24, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 240,
        "stop_atr": 2.5, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 2.5, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
    ("V4 突破96h+止损3+追踪3", {
        "strategy": "breakout", "breakout_bars": 96, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 240,
        "stop_atr": 3.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 3.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
    ("V5 V1 只做多", {
        "strategy": "breakout", "breakout_bars": 48, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 240,
        "stop_atr": 3.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 3.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": True}),
    ("V6 V1 去掉趋势过滤", {
        "strategy": "breakout", "breakout_bars": 48, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": False, "cooldown_bars_after_sl": 12, "time_stop_bars": 240,
        "stop_atr": 3.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 3.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
    ("V7 1h回踩EMA20/60 RSI 止损2.5 止盈5", {
        "strategy": "pullback", "entry_mode": "limit", "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 96,
        "stop_atr": 2.5, "tp_atr": 5.0, "breakeven_at_r": 99.0,
        "trail_atr": 0.0, "min_abs_change_24h": 0.0, "long_only": False}),
]

# 4h suites: classic turtle-style trend following over years of history
VARIANTS_4H = [
    ("W1 4h突破60根+止损3ATR+追踪3ATR", {
        "strategy": "breakout", "breakout_bars": 60, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 180,
        "stop_atr": 3.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 3.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
    ("W2 4h突破120根+止损4+追踪4", {
        "strategy": "breakout", "breakout_bars": 120, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 180,
        "stop_atr": 4.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 4.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
    ("W3 4h突破30根+止损3+追踪3", {
        "strategy": "breakout", "breakout_bars": 30, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 180,
        "stop_atr": 3.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 3.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
    ("W4 W1 市价入场", {
        "strategy": "breakout", "breakout_bars": 60, "entry_mode": "market",
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 180,
        "stop_atr": 3.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 3.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
    ("W5 W1 只做多", {
        "strategy": "breakout", "breakout_bars": 60, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 180,
        "stop_atr": 3.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 3.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": True}),
    ("W6 W1 去掉趋势过滤", {
        "strategy": "breakout", "breakout_bars": 60, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": False, "cooldown_bars_after_sl": 12, "time_stop_bars": 180,
        "stop_atr": 3.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 3.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
    ("X1 W2 去掉时间止损(720根)", {
        "strategy": "breakout", "breakout_bars": 120, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 720,
        "stop_atr": 4.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 4.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
    ("X2 突破240根+止损4+追踪4", {
        "strategy": "breakout", "breakout_bars": 240, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 720,
        "stop_atr": 4.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 4.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
    ("X3 W2 追踪5ATR", {
        "strategy": "breakout", "breakout_bars": 120, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 720,
        "stop_atr": 4.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 5.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
    ("X4 W2 市价入场", {
        "strategy": "breakout", "breakout_bars": 120, "entry_mode": "market",
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 720,
        "stop_atr": 4.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 4.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
    ("X5 W2 去掉趋势过滤", {
        "strategy": "breakout", "breakout_bars": 120, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": False, "cooldown_bars_after_sl": 12, "time_stop_bars": 720,
        "stop_atr": 4.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 4.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
    ("X6 W2 止损5+追踪5", {
        "strategy": "breakout", "breakout_bars": 120, "entry_mode": "limit",
        "entry_limit_atr": 0.0, "entry_valid_bars": 2,
        "trend_filter": True, "cooldown_bars_after_sl": 12, "time_stop_bars": 720,
        "stop_atr": 5.0, "tp_atr": 50.0, "breakeven_at_r": 99.0,
        "trail_atr": 5.0, "trail_start_r": 1.0, "min_abs_change_24h": 0.0, "long_only": False}),
]

SUITES = {"15m": VARIANTS, "30m": VARIANTS_1H, "1h": VARIANTS_1H, "4h": VARIANTS_4H}


def day(ms):
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")


def fetch_history(contract, days, now_s, tf_name="15m"):
    """Closed candles of the given interval, oldest first, walking backwards with `to`.

    Gate only serves the most recent ~10000 candles ("Candlestick too long ago"),
    so the walk stops at MAX_BACK_BARS of TF_MS each.
    """
    start = now_s - days * 86400
    to = now_s
    got = {}
    calls = 0
    while to > start and calls < 40:
        raw = bot.gate_get("/futures/usdt/candlesticks",
                           {"contract": contract, "interval": tf_name, "limit": 1000, "to": to})
        calls += 1
        if not raw:
            break
        oldest = None
        for k in raw:
            t = int(k["t"])
            if t not in got:
                got[t] = {"t": t * 1000, "o": float(k["o"]), "h": float(k["h"]),
                          "l": float(k["l"]), "c": float(k["c"]), "v": float(k.get("v") or 0)}
            if oldest is None or t < oldest:
                oldest = t
        if oldest is None or oldest <= start:
            break
        if now_s - oldest >= MAX_BACK_BARS * (TF_MS // 1000):
            break
        to = oldest - 1
        time.sleep(0.08)
    return [got[t] for t in sorted(got) if t * 1000 + TF_MS <= now_s * 1000]


def run_window(cfg, data, specs, finfos, start_ms, end_ms):
    """Run the bot engine over one window of history, starting from starting_equity."""
    bot.PERSIST = False
    state = bot.new_state(cfg, start_ms)
    state["deadline"] = end_ms + DAY_MS
    arrays = {}
    timeline = {}
    for sym, bars in data.items():
        sel = [b for b in bars if start_ms - WARMUP_BARS * TF_MS <= b["t"] <= end_ms]
        if len(sel) < WARMUP_BARS + 50:
            continue
        arr = bot.build_arrays(sel, cfg)
        arrays[sym] = arr
        for i, b in enumerate(sel):
            if start_ms <= b["t"] <= end_ms:
                timeline.setdefault(b["t"], []).append((sym, i))
    peak = float(cfg["starting_equity"])
    max_dd = 0.0
    for t in sorted(timeline):
        for sym, i in timeline[t]:
            arr = arrays[sym]
            b = arr["bars"][i]
            allow = (b["t"] + TF_MS) <= end_ms
            bot.process_bar(state, cfg, sym, arr, i, specs[sym], finfos[sym], allow)
        eq = bot.account_equity(state)
        if eq > peak:
            peak = eq
        dd = (peak - eq) / peak * 100.0 if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd
    for pos in list(state["positions"]):
        mark = state["mark"].get(pos["symbol"], pos.get("last", pos["entry"]))
        bot.close_position(state, cfg, pos, mark, "FINAL", end_ms)
    state["pending"] = []
    return state, max_dd


def summarize(state, cfg, max_dd):
    trades = state["trades"]
    start = float(cfg["starting_equity"])
    eq = bot.account_equity(state)
    wins = [t for t in trades if t["net"] > 0]
    losses = [t for t in trades if t["net"] <= 0]
    gw = sum(t["net"] for t in wins)
    gl = -sum(t["net"] for t in losses)
    n = len(trades)
    return {
        "n": n,
        "win": sum(t["net"] for t in wins),
        "loss": gl,
        "wr": (100.0 * len(wins) / n) if n else 0.0,
        "ret": (eq / start - 1.0) * 100.0,
        "net": sum(t["net"] for t in trades),
        "fees": state["fees_total"],
        "funding": state["funding_total"],
        "pf": (gw / gl) if gl > 0 else (999.0 if gw > 0 else 0.0),
        "exp": (sum(t["net"] for t in trades) / n) if n else 0.0,
        "avg_r": (sum(t["r_multiple"] for t in trades) / n) if n else 0.0,
        "dd": max_dd,
    }


def main():
    global TF_MS
    ap = argparse.ArgumentParser()
    ap.add_argument("--tf", default="15m", choices=sorted(TF_MAP))
    ap.add_argument("--days", type=int, default=84)
    ap.add_argument("--windows", type=int, default=3)
    ap.add_argument("--out", default="backtest_results.md")
    args = ap.parse_args()

    TF_MS = TF_MAP[args.tf]
    bot.TF_MS = TF_MS
    warmup_days = int(WARMUP_BARS * TF_MS / DAY_MS) + 2
    variants = SUITES.get(args.tf, VARIANTS)

    now_s = int(time.time())
    now_ms = now_s * 1000
    win_len = (args.days // args.windows) * DAY_MS

    contracts = bot.fetch_contracts()
    specs = {s: bot.contract_spec(contracts[s]) for s in UNIVERSE if s in contracts}
    data = {}
    for sym in sorted(specs):
        try:
            bars = fetch_history(sym, args.days + warmup_days, now_s, args.tf)
        except Exception as e:
            print("fetch failed %s: %s" % (sym, e))
            continue
        if len(bars) >= WARMUP_BARS + 500:
            data[sym] = bars
            print("loaded %s: %d bars (%s .. %s)" % (sym, len(bars), day(bars[0]["t"]), day(bars[-1]["t"])))
        else:
            print("skip %s: only %d bars" % (sym, len(bars)))
    print("symbols with data: %d" % len(data))
    if len(data) < 5:
        raise SystemExit("not enough history")
    finfos = {s: {"rate": 0.0001, "interval_ms": 8 * 3600 * 1000, "next_apply_ms": now_ms - args.days * DAY_MS}
              for s in data}

    windows = []
    for w in range(args.windows):
        end_ms = now_ms - w * win_len
        start_ms = end_ms - win_len
        windows.append((start_ms, end_ms))
    windows.reverse()

    base_cfg = bot.load_config()
    results = []
    for name, over in variants:
        cfg = dict(base_cfg)
        cfg.update(over)
        cells = []
        for (s, e) in windows:
            st, dd = run_window(cfg, data, specs, finfos, s, e)
            cells.append(summarize(st, cfg, dd))
            print("%s | %s..%s | trades=%d ret=%.2f%%" % (name, day(s), day(e), cells[-1]["n"], cells[-1]["ret"]))
        results.append((name, cells))

    L = []
    L.append("# 回测结果 (Gate.io 真实 %s 历史)" % args.tf)
    L.append("")
    L.append("- 币种池: %d 个 USDT 永续 (%s)" % (len(data), ", ".join(sorted(data))))
    L.append("- 区间: %s ~ %s, 切成 %d 个 %d 天窗口, 每个窗口独立从 %.0f USDT 起跑" % (
        day(windows[0][0]), day(windows[-1][1]), len(windows), args.days // args.windows, base_cfg["starting_equity"]))
    L.append("- 引擎: 直接调用 bot.py 的信号/开平仓/记账代码; 周期 %s; 市价按 taker 0.075%% + 滑点 0.02%%, 限价成交按 maker -0.01%%, 资金费 0.01%%/8h" % args.tf)
    L.append("- 注意: 固定币种池、不含币安上币事件、不模拟盘口深度; 用来比较变体相对优劣, 不是收益承诺")
    L.append("")
    L.append("## 各窗口明细")
    L.append("")
    L.append("| 变体 | 窗口 | 笔数 | 胜率 | 收益% | 净盈亏 | 手续费 | PF | 期望/笔 | 均R | 最大回撤% |")
    L.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for name, cells in results:
        for (s, e), c in zip(windows, cells):
            L.append("| %s | %s~%s | %d | %.1f%% | %.2f%% | %.2f | %.2f | %.2f | %.3f | %.3f | %.2f%% |" % (
                name, day(s), day(e), c["n"], c["wr"], c["ret"], c["net"], c["fees"], c["pf"], c["exp"], c["avg_r"], c["dd"]))
    L.append("")
    L.append("## 汇总 (所有窗口合计)")
    L.append("")
    L.append("| 变体 | 总笔数 | 胜率 | 净盈亏 | 期望/笔 | 均R | PF | 平均窗口收益 | 最差窗口收益 | 最大回撤% |")
    L.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for name, cells in results:
        n = sum(c["n"] for c in cells)
        gw = sum(max(0.0, c["win"]) for c in cells)
        gl = sum(max(0.0, c["loss"]) for c in cells)
        pf = (gw / gl) if gl > 0 else (999.0 if gw > 0 else 0.0)
        net = sum(c["net"] for c in cells)
        exp = (net / n) if n else 0.0
        avg_r = (sum(c["avg_r"] * c["n"] for c in cells) / n) if n else 0.0
        wr = (sum(c["wr"] * c["n"] for c in cells) / n) if n else 0.0
        rets = [c["ret"] for c in cells]
        L.append("| %s | %d | %.1f%% | %.2f | %.3f | %.3f | %.2f | %.2f%% | %.2f%% | %.2f%% |" % (
            name, n, wr, net, exp, avg_r, pf,
            sum(rets) / len(rets), min(rets), max(c["dd"] for c in cells)))
    L.append("")
    L.append("> 资金费按固定 0.01%/8h 估算; 限价单假设价格穿价即成交 (无需排队), 成交当根 K 线触及止损按先止损算。")
    txt = "\n".join(L) + "\n"
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(txt)
    print(txt)


if __name__ == "__main__":
    main()
