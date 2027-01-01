# Paper Trader 100U

100 USDT 模拟盘,用**真实永续行情**自动交易 24 小时,不接账户、不下真单。
行情源:Gate.io USDT 永续(币安 API 对 GitHub 服务器返回 451 封锁,同一币种 MAGMA_USDT)。
由 GitHub Actions 每 5 分钟跑一次,结果写入 `report.md`、`state/trades.csv`、`state/equity.csv`。

## 规则

- 账户:100 USDT,5x 逐仓(名义价值上限 100 USDT/笔,保证金上限 20 USDT/笔)
- 单笔风险:当前权益的 2%,按 1.5×ATR 止损反推数量
- 最多同时 3 笔;币种池:24h 成交额前 25 的 USDT 永续 + MAGMAUSDT
- 周期:15m K 线,收盘确认后成交;抓取间隔 5 分钟,漏跑的 K 线会自动补处理
- 信号:EMA20/EMA60 趋势 + 回踩 EMA20 顺势入场(多头 RSI 45–75,空头 RSI 25–55);只在 15m EMA200 同侧做单(趋势过滤)
- 入场:信号 K 线收盘后挂限价单(价格 = 收盘价 ± `entry_limit_atr`×ATR),挂 `entry_valid_bars` 根 K 线不成交就撤单;限价成交按 maker 费率,享受 -0.01% 返佣
- 出场:止损 1.5×ATR,止盈 3×ATR(2R);浮盈达 1R 后止损移到保本(可加 `breakeven_lock_r` 锁住部分利润);32 根 K 线(8 小时)时间止损
- 冷却:止损/急跌平仓后同一币种 `cooldown_bars_after_sl` 根 K 线内不再开仓(默认 8 根 = 2 小时)
- 成本:手续费按合约实际 taker 费率(约 0.075%/边),滑点 0.02%/边,资金费按合约当前费率在其结算时点(4h/8h)计入
- 同一根 K 线同时触及止损和止盈时按先止损处理
- 24 小时到期后全部按最新价平仓并停止开仓

## 风控(秒级)

- 每 10 秒拉一次持仓合约最新价,触及止损/止盈立即按价成交(不等 15 分钟收盘)
- 1 分钟内逆向波动 ≥2% 触发紧急平仓,按 0.5% 滑点计入
- 连续 3 笔亏损 → 暂停开新仓 1 小时
- 当日(UTC)亏损达到 5 USDT → 当日停止开新仓
- 同一币种不加仓、不补仓

## 文件

- `bot.py` 主程序(仅用 Python 标准库);`python bot.py --selftest` 可离线自检
- `backtest.py` 用 bot.py 同一套引擎在 Gate.io 真实 15m 历史上做多窗口回测,比较策略变体
- `backtest_results.md` 回测结果(由 `backtest.yml` 每次跑完自动更新)
- `watch.py` 秒级风控循环 + 每 3 分钟补一次 15m K 线处理,约每 2 分钟提交状态
- `probe.py` 检查 runner 能连到哪些行情源(诊断地区封锁)
- `.github/workflows/watch.yml` 由 5 个 5.6 小时的任务串成约 28 小时的连续看盘
- `.github/workflows/backtest.yml` 推送代码时自动跑回测并把结果提交回来
- `state/` 运行状态与成交记录(每次保存都从 state.json 整体重写,避免 rebase 冲突),`report.md` 每轮刷新的成绩单

## 结束这次测试

24 小时到点后脚本自动停止交易。要彻底关掉定时任务,删掉 `paper-trader.yml` 里的 `schedule` 段或整个 workflow 即可。
