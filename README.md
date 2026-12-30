# Paper Trader 100U

100 USDT 模拟盘,用**真实永续行情**自动交易 24 小时,不接账户、不下真单。
行情源:Gate.io USDT 永续(币安 API 对 GitHub 服务器返回 451 封锁,同一币种 MAGMA_USDT)。
由 GitHub Actions 每 5 分钟跑一次,结果写入 `report.md`、`state/trades.csv`、`state/equity.csv`。

## 规则

- 账户:100 USDT,5x 逐仓(名义价值上限 100 USDT/笔,保证金上限 20 USDT/笔)
- 单笔风险:当前权益的 2%,按 1.5×ATR 止损反推数量
- 最多同时 3 笔;币种池:24h 成交额前 25 的 USDT 永续 + MAGMAUSDT
- 周期:15m K 线,收盘确认后成交;抓取间隔 5 分钟,漏跑的 K 线会自动补处理
- 信号:EMA20/EMA60 趋势 + 回踩 EMA20 顺势入场(多头 RSI 45–75,空头 RSI 25–55)
- 出场:止损 1.5×ATR,止盈 3×ATR(2R);浮盈达 1R 后止损移到保本;32 根 K 线(8 小时)时间止损
- 成本:手续费按合约实际 taker 费率(约 0.075%/边),滑点 0.02%/边,资金费按合约当前费率在其结算时点(4h/8h)计入
- 同一根 K 线同时触及止损和止盈时按先止损处理
- 24 小时到期后全部按最新价平仓并停止开仓

## 文件

- `bot.py` 主程序(仅用 Python 标准库);`python bot.py --selftest` 可离线自检
- `probe.py` 检查 runner 能连到哪些行情源(诊断地区封锁)
- `.github/workflows/paper-trader.yml` 定时任务(每 5 分钟 + 手动触发)
- `state/` 运行状态与成交记录,`report.md` 每轮刷新的成绩单

## 结束这次测试

24 小时到点后脚本自动停止交易。要彻底关掉定时任务,删掉 `paper-trader.yml` 里的 `schedule` 段或整个 workflow 即可。
