#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
100U paper trader on Gate.io USDT perpetual public market data.

Binance's API answers HTTP 451 to GitHub-hosted runners (US region), so the
market feed is Gate.io USDT perpetuals (same coin, e.g. MAGMA_USDT).
No API key, no account, no real orders: every fill is simulated on real
closed 15m candles, with taker fees, slippage and funding included.

Usage:
    python bot.py              # one scheduled tick (idempotent, catches up missed candles)
    python bot.py --selftest   # offline sanity check of the strategy engine
"""
import csv
import json
import math
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.path.join(ROOT, "state")
CONFIG_PATH = os.path.join(ROOT, "config.json")
STATE_PATH = os.path.join(STATE_DIR, "state.json")
TRADES_PATH = os.path.join(STATE_DIR, "trades.csv")
EQUITY_PATH = os.path.join(STATE_DIR, "equity.csv")
REPORT_PATH = os.path.join(ROOT, "report.md")

GATE_BASE = "https://api.gateio.ws/api/v4"
TF_MS = 15 * 60 * 1000
DATA_SOURCE = "Gate.io USDT 永续公共行情 (币安 API 对 GitHub 服务器 451 封锁)"

STABLES = {"USDC", "FDUSD", "TUSD", "BUSD", "USDP", "DAI", "USDE", "PYUSD", "USD1", "XUSD", "EUR", "EURI"}
EXCLUDE_BASES = {"USDC", "FDUSD", "TUSD", "BUSD", "USDP", "DAI", "USDE", "PYUSD", "XAU", "XAG", "XPT", "XPD",
                 "XNG", "WTI", "BRENT", "COPPER", "SPX500", "NAS100", "DJI", "US30", "UK100", "GER40", "HK50",
                 "N225", "BTCDOM", "DEFI", "USDT"}

TRADE_FIELDS = ["symbol", "side", "qty", "entry", "exit", "opened_utc", "closed_utc", "bars",
                "reason", "gross", "fees", "funding", "net", "r_multiple"]

PERSIST = True  # selftest turns this off so fake trades never touch state/*.csv


def utc(ms):
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")


def now_ms():
    return int(time.time() * 1000)


def gate_get(path, params=None, timeout=25):
    q = ("?" + urllib.parse.urlencode(params)) if params else ""
    url = GATE_BASE + path + q
    last = None
    for _ in range(2):
        req = urllib.request.Request(url, headers={"User-Agent": "paper-trader-100u/1.1", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            last = e
            time.sleep(1.0)
    raise RuntimeError("GET %s failed: %s" % (url, last))


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


# --------------------------------------------------------------------------- indicators

def ema_series(vals, n):
    k = 2.0 / (n + 1.0)
    out = []
    for i, v in enumerate(vals):
        out.append(v if i == 0 else v * k + out[-1] * (1.0 - k))
    return out


def rsi_series(closes, n=14):
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    gain = loss = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gain += max(d, 0.0)
        loss += max(-d, 0.0)
    ag, al = gain / n, loss / n
    out[n] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0.0)) / n
        al = (al * (n - 1) + max(-d, 0.0)) / n
        out[i] = 100.0 if al == 0 else 100.0 - 100.0 / (1.0 + ag / al)
    return out


def atr_series(bars, n=14):
    out = [None] * len(bars)
    if len(bars) <= n:
        return out
    trs = [bars[0]["h"] - bars[0]["l"]]
    for i in range(1, len(bars)):
        b, p = bars[i], bars[i - 1]
        trs.append(max(b["h"] - b["l"], abs(b["h"] - p["c"]), abs(b["l"] - p["c"])))
    a = sum(trs[1:n + 1]) / n
    out[n] = a
    for i in range(n + 1, len(bars)):
        a = (a * (n - 1) + trs[i]) / n
        out[i] = a
    return out


def build_arrays(bars, cfg):
    closes = [b["c"] for b in bars]
    return {
        "bars": bars,
        "ema_fast": ema_series(closes, cfg["ema_fast"]),
        "ema_slow": ema_series(closes, cfg["ema_slow"]),
        "rsi": rsi_series(closes, cfg["rsi_period"]),
        "atr": atr_series(bars, cfg["atr_period"]),
    }


# --------------------------------------------------------------------------- state & accounting

def new_state(cfg, t):
    return {
        "started_at": t,
        "deadline": t + int(cfg["run_hours"] * 3600 * 1000),
        "finished": False,
        "balance": float(cfg["starting_equity"]),
        "fees_total": 0.0,
        "funding_total": 0.0,
        "positions": [],
        "trades": [],
        "last_bar": {},
        "mark": {},
        "equity_curve": [],
        "peak_equity": float(cfg["starting_equity"]),
        "max_dd_pct": 0.0,
        "bars_processed": 0,
        "source": DATA_SOURCE,
        "risk": {"consecutive_losses": 0, "pause_until": 0, "day": "", "day_start_equity": float(cfg["starting_equity"]),
                 "day_halted": False, "halt_reason": "", "events": []},
        "price_hist": {},
    }


def load_state():
    if not os.path.exists(STATE_PATH):
        return None
    with open(STATE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_state(state):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, STATE_PATH)


def unrealized(p, mark):
    d = 1.0 if p["side"] == "LONG" else -1.0
    return (mark - p["entry"]) * p["qty"] * d


def used_margin(state):
    return sum(p["margin"] for p in state["positions"])


def account_equity(state):
    eq = state["balance"]
    for p in state["positions"]:
        eq += unrealized(p, p.get("last", p["entry"]))
    return eq


# --------------------------------------------------------------------------- strategy

def signal_at(arrays, i, cfg):
    if i < 5:
        return None
    ef, es, rs, at = arrays["ema_fast"], arrays["ema_slow"], arrays["rsi"], arrays["atr"]
    if ef[i] is None or es[i] is None or es[i - 5] is None or rs[i] is None or at[i] is None or at[i] <= 0:
        return None
    b = arrays["bars"][i]
    up = ef[i] > es[i] and es[i] > es[i - 5]
    dn = ef[i] < es[i] and es[i] < es[i - 5]
    lo, hi = cfg["rsi_long_range"]
    slo, shi = cfg["rsi_short_range"]
    if up and b["l"] <= ef[i] * 1.002 and b["c"] > ef[i] and b["c"] > b["o"] and lo <= rs[i] <= hi:
        return "LONG"
    if dn and b["h"] >= ef[i] * 0.998 and b["c"] < ef[i] and b["c"] < b["o"] and slo <= rs[i] <= shi:
        return "SHORT"
    return None


def open_position(state, cfg, sym, side, close_px, atr_val, bar_t, spec):
    rk = state.get("risk") or {}
    if rk.get("day_halted"):
        return None
    if int(rk.get("pause_until") or 0) > bar_t + TF_MS:
        return None
    equity = account_equity(state)
    if equity <= 0:
        return None
    risk = equity * cfg["risk_per_trade_pct"] / 100.0
    stop_dist = cfg["stop_atr"] * atr_val
    if stop_dist <= 0 or close_px <= 0:
        return None
    slip = cfg["slippage_rate"]
    entry = close_px * (1.0 + slip) if side == "LONG" else close_px * (1.0 - slip)
    tick = spec.get("tick") or 0.0
    if tick > 0:
        entry = round(entry / tick) * tick
    qty_base = risk / stop_dist
    free_margin = max(0.0, equity - used_margin(state))
    cap_notional = min(cfg["max_notional_per_trade"],
                       free_margin * cfg["leverage"],
                       cfg["max_margin_per_trade"] * cfg["leverage"])
    if qty_base * entry > cap_notional:
        qty_base = cap_notional / entry
    mult = spec.get("mult") or 1.0
    contracts = int(math.floor(qty_base / mult + 1e-12))
    max_size = int(spec.get("max_size") or contracts)
    min_size = max(1, int(spec.get("min_size") or 1))
    contracts = min(contracts, max_size)
    if contracts < min_size:
        return None
    qty = contracts * mult
    notional = qty * entry
    if notional < 5.0:
        return None
    stop = entry - stop_dist if side == "LONG" else entry + stop_dist
    tp = entry + cfg["tp_atr"] * atr_val if side == "LONG" else entry - cfg["tp_atr"] * atr_val
    if tick > 0:
        stop = round(stop / tick) * tick
        tp = round(tp / tick) * tick
    fee_rate = spec.get("taker_fee") or cfg["fee_rate"]
    entry_fee = notional * fee_rate
    state["balance"] -= entry_fee
    state["fees_total"] += entry_fee
    pos = {
        "symbol": sym, "side": side, "qty": qty, "contracts": contracts, "entry": entry,
        "stop": stop, "tp": tp, "r_unit": stop_dist, "margin": notional / cfg["leverage"],
        "notional": notional, "opened_at": bar_t, "bars": 0, "be": False, "funding": 0.0,
        "entry_fee": entry_fee, "fee_rate": fee_rate, "last": close_px,
    }
    state["positions"].append(pos)
    return pos


def close_position(state, cfg, pos, px, reason, close_ms, slip=None):
    if slip is None:
        slip = cfg["slippage_rate"]
    if pos["side"] == "LONG":
        exit_px = px * (1.0 - slip)
        gross = (exit_px - pos["entry"]) * pos["qty"]
    else:
        exit_px = px * (1.0 + slip)
        gross = (pos["entry"] - exit_px) * pos["qty"]
    exit_fee = pos["qty"] * exit_px * (pos.get("fee_rate") or cfg["fee_rate"])
    fees = pos["entry_fee"] + exit_fee
    net = gross - fees - pos["funding"]
    state["balance"] += gross - exit_fee - pos["funding"]
    state["fees_total"] += exit_fee
    r_mult = gross / (pos["qty"] * pos["r_unit"]) if pos["qty"] * pos["r_unit"] > 0 else 0.0
    trade = {
        "symbol": pos["symbol"], "side": pos["side"], "qty": round(pos["qty"], 8),
        "entry": round(pos["entry"], 8), "exit": round(exit_px, 8),
        "opened_utc": utc(pos["opened_at"]), "closed_utc": utc(close_ms),
        "bars": pos["bars"], "reason": reason, "gross": round(gross, 6),
        "fees": round(fees, 6), "funding": round(pos["funding"], 6),
        "net": round(net, 6), "r_multiple": round(r_mult, 4),
    }
    state["trades"].append(trade)
    state["positions"].remove(pos)
    risk = state.setdefault("risk", {})
    if net <= 0:
        risk["consecutive_losses"] = int(risk.get("consecutive_losses") or 0) + 1
    else:
        risk["consecutive_losses"] = 0
    max_losses = int(cfg.get("max_consecutive_losses", 3))
    if int(risk.get("consecutive_losses") or 0) >= max_losses:
        pause_h = float(cfg.get("pause_hours", 1))
        risk["pause_until"] = close_ms + int(pause_h * 3600 * 1000)
        risk["consecutive_losses"] = 0
        add_event(state, "连续亏损 %d 笔，暂停开新仓 %.1f 小时" % (max_losses, pause_h), close_ms)
    if reason == "EMERG":
        add_event(state, "%s %s 触发1分钟急跌紧急平仓" % (pos["symbol"], pos["side"]), close_ms)
    append_trade_csv(trade)
    return trade


def add_event(state, text, ts):
    ev = state.setdefault("risk", {}).setdefault("events", [])
    ev.append("%s UTC %s" % (utc(ts), text))
    del ev[:-30]


def update_day_risk(state, cfg, now):
    risk = state.setdefault("risk", {})
    day = datetime.fromtimestamp(now / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
    eq = account_equity(state)
    if risk.get("day") != day:
        risk["day"] = day
        risk["day_start_equity"] = eq
        risk["day_halted"] = False
        risk["halt_reason"] = ""
    dse = float(risk.get("day_start_equity") or eq)
    limit = float(cfg.get("daily_loss_limit_usdt", 5.0))
    if (not risk.get("day_halted")) and eq <= dse - limit:
        risk["day_halted"] = True
        risk["halt_reason"] = "当日亏损 %.2f USDT 达到上限 %.2f，停止开新仓" % (dse - eq, limit)
        add_event(state, risk["halt_reason"], now)
    return risk


def append_trade_csv(trade):
    if not PERSIST:
        return
    os.makedirs(STATE_DIR, exist_ok=True)
    exists = os.path.exists(TRADES_PATH)
    with open(TRADES_PATH, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=TRADE_FIELDS)
        if not exists:
            w.writeheader()
        w.writerow(trade)


def append_equity_csv(t, equity):
    if not PERSIST:
        return
    os.makedirs(STATE_DIR, exist_ok=True)
    exists = os.path.exists(EQUITY_PATH)
    with open(EQUITY_PATH, "a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if not exists:
            w.writerow(["utc", "equity"])
        w.writerow([utc(t), "%.6f" % equity])


# --------------------------------------------------------------------------- bar processing

def funding_cost(pos, bar_open_ms, bar_close_ms, finfo, price):
    interval = int(finfo.get("interval_ms") or 0)
    nxt = int(finfo.get("next_apply_ms") or 0)
    if interval <= 0 or nxt <= 0:
        return 0.0
    ft = nxt - ((nxt - bar_close_ms) // interval) * interval
    if bar_open_ms < ft <= bar_close_ms:
        return pos["qty"] * price * finfo.get("rate", 0.0) * (1.0 if pos["side"] == "LONG" else -1.0)
    return 0.0


def process_bar(state, cfg, sym, arrays, i, spec, finfo, allow_entry):
    b = arrays["bars"][i]
    state["mark"][sym] = b["c"]
    state["bars_processed"] += 1
    pos = next((p for p in state["positions"] if p["symbol"] == sym), None)

    if pos is not None:
        pos["bars"] += 1
        pos["last"] = b["c"]
        exit_px, reason = None, None
        if pos["side"] == "LONG":
            if b["l"] <= pos["stop"]:
                exit_px, reason = pos["stop"], "SL"
            elif b["h"] >= pos["tp"]:
                exit_px, reason = pos["tp"], "TP"
        else:
            if b["h"] >= pos["stop"]:
                exit_px, reason = pos["stop"], "SL"
            elif b["l"] <= pos["tp"]:
                exit_px, reason = pos["tp"], "TP"
        if exit_px is None and pos["bars"] >= cfg["time_stop_bars"]:
            exit_px, reason = b["c"], "TIME"
        fc = funding_cost(pos, b["t"], b["t"] + TF_MS, finfo, b["c"])
        if fc:
            pos["funding"] += fc
            state["funding_total"] += fc
        if exit_px is not None:
            close_position(state, cfg, pos, exit_px, reason, b["t"] + TF_MS)
            pos = None
        elif not pos["be"]:
            r0 = pos["r_unit"]
            if pos["side"] == "LONG" and b["h"] >= pos["entry"] + cfg["breakeven_at_r"] * r0:
                pos["stop"] = max(pos["stop"], pos["entry"])
                pos["be"] = True
            elif pos["side"] == "SHORT" and b["l"] <= pos["entry"] - cfg["breakeven_at_r"] * r0:
                pos["stop"] = min(pos["stop"], pos["entry"])
                pos["be"] = True

    if pos is None and allow_entry and len(state["positions"]) < cfg["max_positions"]:
        side = signal_at(arrays, i, cfg)
        if side is not None:
            open_position(state, cfg, sym, side, b["c"], arrays["atr"][i], b["t"], spec)


def process_symbol(state, cfg, sym, bars, spec, finfo):
    """bars: closed 15m candles, oldest first. Processes every candle newer than last_bar[sym]."""
    if not bars:
        return
    arrays = build_arrays(bars, cfg)
    last = state["last_bar"].get(sym)
    if last is None:
        state["last_bar"][sym] = bars[-1]["t"]
        state["mark"][sym] = bars[-1]["c"]
        return
    for i, b in enumerate(bars):
        if b["t"] <= last:
            continue
        allow_entry = (b["t"] + TF_MS) <= state["deadline"]
        process_bar(state, cfg, sym, arrays, i, spec, finfo, allow_entry)
        state["last_bar"][sym] = b["t"]


# --------------------------------------------------------------------------- selftest

def selftest():
    global PERSIST
    PERSIST = False
    cfg = load_config()
    tf = 15 * 60 * 1000
    rnd = random.Random(7)
    bars = []
    px = 100.0
    t0 = 1700000000000
    for i in range(400):
        drift = 0.003 if i < 200 else -0.003
        o = px
        c = o * (1.0 + drift + rnd.uniform(-0.006, 0.006))
        h = max(o, c) * (1.0 + rnd.uniform(0.001, 0.004))
        l = min(o, c) * (1.0 - rnd.uniform(0.001, 0.004))
        bars.append({"t": t0 + i * tf, "o": o, "h": h, "l": l, "c": c, "v": 1.0})
        px = c
    state = new_state(cfg, t0)
    state["last_bar"]["TEST_USDT"] = bars[0]["t"]
    spec = {"mult": 0.001, "tick": 0.0001, "min_size": 1, "max_size": 1000000}
    finfo = {"rate": 0.0001, "interval_ms": 8 * 3600 * 1000, "next_apply_ms": t0 + 8 * 3600 * 1000}
    arrays = build_arrays(bars, cfg)
    for i in range(1, len(bars)):
        process_bar(state, cfg, "TEST_USDT", arrays, i, spec, finfo, True)
    eq = account_equity(state)
    chk = state["balance"] + sum(unrealized(p, p["last"]) for p in state["positions"])
    assert abs(eq - chk) < 1e-9, "equity identity broken"
    assert state["bars_processed"] == len(bars) - 1
    PERSIST = True
    print("selftest ok: trades=%d open=%d balance=%.4f equity=%.4f" % (
        len(state["trades"]), len(state["positions"]), state["balance"], eq))



# --------------------------------------------------------------------------- market data (Gate.io)

def fetch_tickers():
    return gate_get("/futures/usdt/tickers")


def fetch_contracts():
    out = {}
    for c in gate_get("/futures/usdt/contracts"):
        name = c.get("name")
        if name:
            out[name] = c
    return out


def contract_spec(ci):
    return {
        "mult": float(ci.get("quanto_multiplier") or 1) or 1.0,
        "tick": float(ci.get("order_price_round") or 0) or 0.0,
        "min_size": float(ci.get("order_size_min") or 1),
        "max_size": float(ci.get("order_size_max") or 1e12),
        "leverage_max": float(ci.get("leverage_max") or 10),
        "taker_fee": float(ci.get("taker_fee_rate") or 0.0) or 0.0,
    }


def contract_funding(ci):
    return {
        "rate": float(ci.get("funding_rate") or 0.0),
        "interval_ms": int(float(ci.get("funding_interval") or 28800)) * 1000,
        "next_apply_ms": int(float(ci.get("funding_next_apply") or 0)) * 1000,
    }


def fetch_klines(contract, interval, limit, now):
    raw = gate_get("/futures/usdt/candlesticks", {"contract": contract, "interval": interval, "limit": limit})
    bars = []
    for k in raw:
        t = int(k["t"]) * 1000
        if t + TF_MS > now:  # candle still open
            continue
        bars.append({"t": t, "o": float(k["o"]), "h": float(k["h"]),
                     "l": float(k["l"]), "c": float(k["c"]), "v": float(k.get("v") or 0)})
    bars.sort(key=lambda b: b["t"])
    return bars


def pick_universe(tickers, contracts, cfg):
    rows = []
    for t in tickers:
        c = t.get("contract", "")
        if not c.endswith("_USDT"):
            continue
        base = c[:-5]
        if base in STABLES or base in EXCLUDE_BASES:
            continue
        ci = contracts.get(c)
        if not ci:
            continue
        if ci.get("in_delisting") or ci.get("status") not in (None, "trading") or ci.get("is_pre_market"):
            continue
        if ci.get("contract_type"):  # "stocks" etc. — crypto perps carry an empty contract_type
            continue
        qv = float(t.get("volume_24h_quote") or t.get("volume_24h_settle") or 0)
        if qv < cfg["min_quote_volume_usdt"] and c not in cfg["always_include"]:
            continue
        rows.append((qv, c))
    rows.sort(reverse=True)
    uni = [c for _, c in rows[:cfg["universe_top_n"]]]
    for c in cfg["always_include"]:
        if c not in uni and c in contracts:
            uni.append(c)
    return uni


# --------------------------------------------------------------------------- report

def f2(x, nd=2):
    try:
        return ("%." + str(nd) + "f") % float(x)
    except Exception:
        return str(x)


def write_report(state, cfg):
    trades = state["trades"]
    start = float(cfg["starting_equity"])
    eq = account_equity(state)
    ret_pct = (eq / start - 1.0) * 100.0 if start > 0 else 0.0
    wins = [t for t in trades if t["net"] > 0]
    losses = [t for t in trades if t["net"] <= 0]
    gw = sum(t["net"] for t in wins)
    gl = -sum(t["net"] for t in losses)
    pf = (gw / gl) if gl > 0 else (999.0 if gw > 0 else 0.0)
    wr = (100.0 * len(wins) / len(trades)) if trades else 0.0
    avg_w = (gw / len(wins)) if wins else 0.0
    avg_l = (gl / len(losses)) if losses else 0.0
    realized = sum(t["net"] for t in trades)
    L = []
    L.append("# 100U 模拟盘报告")
    L.append("")
    L.append("- 状态: **%s**" % ("已结束" if state.get("finished") else "运行中"))
    L.append("- 开始 (UTC): %s" % utc(state["started_at"]))
    L.append("- 计划结束 (UTC): %s" % utc(state["deadline"]))
    L.append("- 行情: %s, %dm K线, 仅模拟成交 (无真实下单)" % (state.get("source") or DATA_SOURCE, cfg["timeframe_minutes"]))
    L.append("- 参数: %sx 杠杆, 单笔风险 %.1f%% 权益, 单笔保证金上限 %.0f USDT, 单笔名义上限 %.0f USDT, 最多同时 %d 笔" % (
        cfg["leverage"], cfg["risk_per_trade_pct"], cfg["max_margin_per_trade"], cfg["max_notional_per_trade"], cfg["max_positions"]))
    L.append("")
    L.append("## 账户")
    L.append("")
    L.append("| 项目 | 数值 |")
    L.append("|---|---:|")
    L.append("| 初始资金 | %s USDT |" % f2(start))
    L.append("| 当前权益 | **%s USDT** |" % f2(eq))
    L.append("| 收益率 | **%s%%** |" % f2(ret_pct))
    L.append("| 已平仓净盈亏 | %s USDT |" % f2(realized))
    L.append("| 手续费合计 | %s USDT |" % f2(state["fees_total"]))
    L.append("| 资金费合计 | %s USDT |" % f2(state["funding_total"]))
    L.append("| 最大回撤 | %s%% |" % f2(state.get("max_dd_pct", 0.0)))
    L.append("| 已处理K线 | %d |" % state.get("bars_processed", 0))
    L.append("")
    risk = state.get("risk") or {}
    dse = float(risk.get("day_start_equity") or start)
    L.append("## 风控状态 (秒级监控)")
    L.append("")
    L.append("| 项目 | 状态 |")
    L.append("|---|---|")
    L.append("| 连续亏损计数 | %d / %d |" % (int(risk.get("consecutive_losses") or 0), int(cfg.get("max_consecutive_losses", 3))))
    L.append("| 暂停开新仓至 | %s |" % (utc(risk["pause_until"]) if int(risk.get("pause_until") or 0) > state["started_at"] else "无"))
    L.append("| 当日(UTC %s)起始权益 | %s USDT |" % (risk.get("day") or "-", f2(dse)))
    L.append("| 当日已亏损 | %s USDT (上限 %s) |" % (f2(max(0.0, dse - eq)), f2(cfg.get("daily_loss_limit_usdt", 5.0))))
    L.append("| 当日停开仓 | %s |" % ("是: " + risk.get("halt_reason", "") if risk.get("day_halted") else "否"))
    L.append("| 1分钟逆向波动急跌平仓 | 阈值 %s%%, 紧急滑点 %s%% |" % (f2(cfg.get("emergency_drop_pct", 2.0), 1), f2(float(cfg.get("emergency_slippage_rate", 0.005)) * 100.0, 2)))
    L.append("")
    ev = risk.get("events") or []
    if ev:
        L.append("最近风控事件:")
        for e in ev[-10:]:
            L.append("- %s" % e)
        L.append("")
    L.append("## 当前持仓")
    L.append("")
    if state["positions"]:
        L.append("| 币种 | 方向 | 入场 | 现价 | 止损 | 止盈 | 数量 | 名义 | 浮动盈亏 | 开仓(UTC) |")
        L.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---|")
        for p in state["positions"]:
            upnl = unrealized(p, p.get("last", p["entry"]))
            L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                p["symbol"], p["side"], f2(p["entry"], 6), f2(p.get("last", p["entry"]), 6),
                f2(p["stop"], 6), f2(p["tp"], 6), f2(p["qty"], 4), f2(p["notional"]), f2(upnl), utc(p["opened_at"])))
    else:
        L.append("无")
    L.append("")
    L.append("## 已平仓交易")
    L.append("")
    if trades:
        L.append("| 平仓(UTC) | 币种 | 方向 | 入场 | 出场 | 持有K线 | 原因 | 净盈亏 | R |")
        L.append("|---|---|---|---:|---:|---:|---|---:|---:|")
        for t in trades[-60:]:
            L.append("| %s | %s | %s | %s | %s | %d | %s | %s | %s |" % (
                t["closed_utc"], t["symbol"], t["side"], f2(t["entry"], 6), f2(t["exit"], 6),
                t["bars"], t["reason"], f2(t["net"]), f2(t["r_multiple"])))
    else:
        L.append("暂无")
    L.append("")
    L.append("## 统计")
    L.append("")
    L.append("| 指标 | 数值 |")
    L.append("|---|---:|")
    L.append("| 已平仓笔数 | %d |" % len(trades))
    L.append("| 胜率 | %s%% |" % f2(wr))
    L.append("| 盈利 / 亏损笔数 | %d / %d |" % (len(wins), len(losses)))
    L.append("| 平均盈利 | %s USDT |" % f2(avg_w))
    L.append("| 平均亏损 | %s USDT |" % f2(avg_l))
    L.append("| Profit factor | %s |" % f2(pf))
    L.append("| 期望值/笔 | %s USDT |" % f2((realized / len(trades)) if trades else 0.0))
    L.append("")
    L.append("> 成本: 手续费按合约实际 taker 费率 (约 0.075%%/边, 取不到时用 %.2f%%), 滑点 %.2f%%/边, 资金费按合约当前费率在其结算时点 (4h/8h) 计入。" % (
        cfg["fee_rate"] * 100.0, cfg["slippage_rate"] * 100.0))
    L.append("> 同一根K线同时触及止损和止盈时按先止损处理 (保守)。这不是投资建议。")
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


# --------------------------------------------------------------------------- main tick

def tick(state, cfg, now):
    """One market pass: process closed 15m bars for the universe, finalize at deadline, persist."""
    if state.get("finished"):
        write_report(state, cfg)
        return state
    tickers = fetch_tickers()
    contracts = fetch_contracts()
    universe = pick_universe(tickers, contracts, cfg)
    print("universe(%d): %s" % (len(universe), ", ".join(universe)))

    interval = "%dm" % cfg["timeframe_minutes"]
    syms = list(universe)
    for p in state["positions"]:
        if p["symbol"] not in syms:
            syms.append(p["symbol"])

    for sym in syms:
        ci = contracts.get(sym)
        if not ci:
            continue
        try:
            bars = fetch_klines(sym, interval, 400, now)
        except Exception as e:
            print("klines failed for %s: %s" % (sym, e))
            continue
        process_symbol(state, cfg, sym, bars, contract_spec(ci), contract_funding(ci))

    if now >= state["deadline"] and not state["finished"]:
        for pos in list(state["positions"]):
            mark = state["mark"].get(pos["symbol"], pos.get("last", pos["entry"]))
            close_position(state, cfg, pos, mark, "FINAL", now)
        state["finished"] = True
        print("deadline reached: all positions closed, run finished")

    update_day_risk(state, cfg, now)

    eq = account_equity(state)
    peak = max(state.get("peak_equity", eq), eq)
    state["peak_equity"] = peak
    if peak > 0:
        dd = (peak - eq) / peak * 100.0
        state["max_dd_pct"] = max(state.get("max_dd_pct", 0.0), dd)
    state["equity_curve"].append([now, round(eq, 6)])
    if len(state["equity_curve"]) > 4000:
        state["equity_curve"] = state["equity_curve"][-4000:]

    append_equity_csv(now, eq)
    save_state(state)
    write_report(state, cfg)
    print("tick %s UTC: equity=%.4f trades=%d open=%d" % (utc(now), eq, len(state["trades"]), len(state["positions"])))
    return state


def run():
    cfg = load_config()
    now = now_ms()
    state = load_state()
    if state is None:
        state = new_state(cfg, now)
        print("new 100U run started %s UTC, deadline %s UTC" % (utc(now), utc(state["deadline"])))
    if state.get("finished"):
        write_report(state, cfg)
        print("run finished at %s; nothing to do" % utc(state["deadline"]))
        return
    tick(state, cfg, now)


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        run()
