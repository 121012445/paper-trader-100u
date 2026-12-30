#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Second-level risk watcher for the 100U paper trader.

Entries stay on the 15m close logic in bot.py; this loop adds fast risk control:
  * every fast_poll_seconds: ticker check on open positions -> SL/TP hit at tick level
  * emergency exit when price moves >= emergency_drop_pct against the position inside emergency_window_sec
  * emergency exits pay emergency_slippage_rate instead of the normal slippage
  * entries are blocked by bot.open_position while paused (3 consecutive losses -> 1h) or day-halted (daily loss limit)

Designed to run inside a long GitHub Actions job (6h runner limit); --max-hours keeps it under that limit.
"""
import os
import subprocess
import sys
import time
import traceback

import bot


def git_commit_push():
    branch = os.environ.get("GITHUB_REF_NAME") or "main"
    try:
        subprocess.run(["git", "config", "user.name", "paper-trader-bot"], check=False, timeout=30)
        subprocess.run(["git", "config", "user.email", "paper-trader-bot@users.noreply.github.com"], check=False, timeout=30)
        subprocess.run(["git", "add", "state", "report.md"], check=False, timeout=30)
        if subprocess.run(["git", "diff", "--cached", "--quiet"], timeout=30).returncode == 0:
            return
        subprocess.run(["git", "commit", "-m", "state: %s UTC" % bot.utc(bot.now_ms())], check=False, timeout=60)
        subprocess.run(["git", "pull", "--rebase", "--autostash", "origin", branch], check=False, timeout=90)
        subprocess.run(["git", "push", "origin", "HEAD:%s" % branch], check=False, timeout=90)
    except Exception as e:
        print("git commit/push failed:", repr(e))


def fast_risk_check(state, cfg, now):
    """Tick-level stop/take-profit + 1-minute emergency exit. Returns True if anything changed."""
    if not state["positions"]:
        return False
    changed = False
    win_ms = int(float(cfg.get("emergency_window_sec", 60)) * 1000)
    for pos in list(state["positions"]):
        sym = pos["symbol"]
        try:
            rows = bot.gate_get("/futures/usdt/tickers", {"contract": sym})
            p = float(rows[0]["last"])
        except Exception as e:
            print("ticker failed %s: %s" % (sym, e))
            continue
        if p <= 0:
            continue
        pos["last"] = p
        state["mark"][sym] = p
        changed = True

        hist = state.setdefault("price_hist", {}).setdefault(sym, [])
        hist.append([now, p])
        hist[:] = [x for x in hist if now - x[0] <= win_ms]

        hit = fill = None
        if pos["side"] == "LONG":
            if p <= pos["stop"]:
                hit, fill = "SL", (p if p < pos["stop"] * 0.995 else pos["stop"])
            elif p >= pos["tp"]:
                hit, fill = "TP", pos["tp"]
        else:
            if p >= pos["stop"]:
                hit, fill = "SL", (p if p > pos["stop"] * 1.005 else pos["stop"])
            elif p <= pos["tp"]:
                hit, fill = "TP", pos["tp"]
        if hit:
            bot.close_position(state, cfg, pos, fill, hit, now)
            state.get("price_hist", {}).pop(sym, None)
            bot.write_report(state, cfg)
            print("fast %s %s %s @ %.6f" % (hit, sym, pos["side"], fill))
            continue

        if len(hist) >= 2 and (now - hist[0][0]) >= 20000:
            ref = hist[0][1]
            adv = (ref - p) / ref if pos["side"] == "LONG" else (p - ref) / ref
            if adv >= float(cfg.get("emergency_drop_pct", 2.0)) / 100.0:
                slip = float(cfg.get("emergency_slippage_rate", 0.005))
                bot.close_position(state, cfg, pos, p, "EMERG", now, slip=slip)
                state.get("price_hist", {}).pop(sym, None)
                bot.write_report(state, cfg)
                print("EMERG %s %s adverse=%.2f%% in %.0fs @ %.6f" % (
                    sym, pos["side"], adv * 100.0, (now - hist[0][0]) / 1000.0, p))
    return changed


def main():
    max_hours = 5.6
    if "--max-hours" in sys.argv:
        max_hours = float(sys.argv[sys.argv.index("--max-hours") + 1])
    cfg = bot.load_config()
    now = bot.now_ms()
    state = bot.load_state()
    if state is None:
        state = bot.new_state(cfg, now)
        print("new 100U run started %s UTC, deadline %s UTC" % (bot.utc(now), bot.utc(state["deadline"])))
    if state.get("finished"):
        bot.write_report(state, cfg)
        print("run already finished at %s" % bot.utc(state["deadline"]))
        return
    end_ms = now + int(max_hours * 3600 * 1000)
    print("watch start %s UTC, segment until %s UTC, deadline %s UTC" % (
        bot.utc(now), bot.utc(end_ms), bot.utc(state["deadline"])))

    bar_every = int(float(cfg.get("bar_tick_seconds", 180)) * 1000)
    commit_every = int(float(cfg.get("commit_seconds", 120)) * 1000)
    poll = float(cfg.get("fast_poll_seconds", 10))
    last_bar = 0
    last_commit = 0
    while True:
        now = bot.now_ms()
        if now >= end_ms or state.get("finished"):
            break
        changed = False
        try:
            if now - last_bar >= bar_every:
                bot.tick(state, cfg, now)
                last_bar = now
                changed = True
            else:
                changed = fast_risk_check(state, cfg, now)
        except Exception:
            print("loop error:")
            traceback.print_exc()
            time.sleep(5)
            continue
        if changed:
            bot.save_state(state)
        if changed and (now - last_commit >= commit_every):
            git_commit_push()
            last_commit = now
        time.sleep(poll)
    bot.save_state(state)
    bot.write_report(state, cfg)
    git_commit_push()
    print("watch segment done at %s UTC; equity=%.4f trades=%d open=%d finished=%s" % (
        bot.utc(bot.now_ms()), bot.account_equity(state), len(state["trades"]),
        len(state["positions"]), state.get("finished")))


if __name__ == "__main__":
    main()
