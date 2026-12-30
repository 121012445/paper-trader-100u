#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Probe Gate/MEXC futures API shapes so the bot can be rewritten against a reachable source."""
import json
import urllib.request

UA = {"User-Agent": "probe/3.0", "Accept": "application/json"}


def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def main():
    print("=== gate tickers count")
    t = json.loads(get("https://api.gateio.ws/api/v4/futures/usdt/tickers"))
    print("count", len(t))
    print("keys", sorted(t[0].keys()))
    for x in t:
        if x.get("contract") == "MAGMA_USDT":
            print("MAGMA ticker", json.dumps(x)[:600])
    top = sorted(t, key=lambda x: float(x.get("volume_24h_usd") or x.get("volume_24h_quote") or x.get("volume_24h_settle") or 0), reverse=True)[:5]
    for x in top:
        print("top:", x.get("contract"), x.get("volume_24h_usd"), x.get("volume_24h_quote"), x.get("volume_24h_settle"), x.get("last"))

    print("=== gate candles MAGMA_USDT 15m")
    c = json.loads(get("https://api.gateio.ws/api/v4/futures/usdt/candlesticks?contract=MAGMA_USDT&interval=15m&limit=3"))
    print(json.dumps(c)[:600])

    print("=== gate contract MAGMA_USDT")
    ct = json.loads(get("https://api.gateio.ws/api/v4/futures/usdt/contracts/MAGMA_USDT"))
    keep = {k: ct.get(k) for k in ["name", "quanto_multiplier", "order_price_round", "mark_price_round", "funding_rate",
                                    "funding_interval", "funding_next_apply", "last_price", "index_price", "leverage_max",
                                    "in_delisting", "status", "order_size_min", "order_size_max"]}
    print(json.dumps(keep)[:900])

    print("=== gate contracts count + sample")
    allc = json.loads(get("https://api.gateio.ws/api/v4/futures/usdt/contracts"))
    print("count", len(allc), "sample keys", sorted(allc[0].keys())[:40])

    print("=== mexc contract detail MAGMA_USDT")
    try:
        m = json.loads(get("https://contract.mexc.com/api/v1/contract/detail?symbol=MAGMA_USDT"))
        d = m.get("data") or {}
        print(json.dumps({k: d.get(k) for k in ["symbol", "contractSize", "priceScale", "volScale", "amountScale", "maxLeverage", "minVol", "fundingRate"]})[:500])
    except Exception as e:
        print("mexc detail err", e)
    print("=== mexc klines MAGMA_USDT 15m")
    try:
        k = json.loads(get("https://contract.mexc.com/api/v1/contract/kline/MAGMA_USDT?interval=Min15&start=1&end=9999999999"))
        d = k.get("data") or {}
        print("keys", list(d.keys()), "len", len(d.get("close", [])), "tail", [d[x][-2:] for x in ("time", "open", "high", "low", "close") if x in d])
    except Exception as e:
        print("mexc kline err", e)
    print("=== hyperliquid MAGMA listed?")
    try:
        req = urllib.request.Request("https://api.hyperliquid.xyz/info", data=json.dumps({"type": "meta"}).encode(),
                                     headers={"Content-Type": "application/json", "User-Agent": "probe/3.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            meta = json.loads(r.read().decode())
        names = [u["name"] for u in meta.get("universe", [])]
        print("hyperliquid n=", len(names), "MAGMA?", [n for n in names if "MAGMA" in n.upper()])
    except Exception as e:
        print("hyperliquid err", e)


if __name__ == "__main__":
    main()
