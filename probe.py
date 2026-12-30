#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Focused probe: can the runner get real Binance futures data through fapi1, or spot via vision?"""
import urllib.error
import urllib.request


def get(name, url, limit=200):
    req = urllib.request.Request(url, headers={"User-Agent": "probe/2.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            body = r.read(limit).decode("utf-8", "replace").replace("\n", " ")
            print("%-30s OK   HTTP %s  %s" % (name, r.status, body[:limit]))
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read(200).decode("utf-8", "replace").replace("\n", " ")
        except Exception:
            pass
        print("%-30s FAIL HTTP %s  %s" % (name, e.code, body[:160]))
    except Exception as e:
        print("%-30s FAIL %s" % (name, e))


TARGETS = [
    ("fapi1 ping", "https://fapi1.binance.com/fapi/v1/ping"),
    ("fapi1 time", "https://fapi1.binance.com/fapi/v1/time"),
    ("fapi1 ticker BTCUSDT", "https://fapi1.binance.com/fapi/v1/ticker/24hr?symbol=BTCUSDT"),
    ("fapi1 klines BTC 15m", "https://fapi1.binance.com/fapi/v1/klines?symbol=BTCUSDT&interval=15m&limit=3"),
    ("fapi1 premiumIndex BTC", "https://fapi1.binance.com/fapi/v1/premiumIndex?symbol=BTCUSDT"),
    ("fapi1 ticker MAGMAUSDT", "https://fapi1.binance.com/fapi/v1/ticker/24hr?symbol=MAGMAUSDT"),
    ("fapi1 klines MAGMA 15m", "https://fapi1.binance.com/fapi/v1/klines?symbol=MAGMAUSDT&interval=15m&limit=3"),
    ("vision klines BTC 15m", "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=15m&limit=3"),
    ("vision ticker MAGMA", "https://data-api.binance.vision/api/v3/ticker/24hr?symbol=MAGMAUSDT"),
    ("vision klines MAGMA 15m", "https://data-api.binance.vision/api/v3/klines?symbol=MAGMAUSDT&interval=15m&limit=3"),
    ("okx swap MAGMA", "https://www.okx.com/api/v5/market/ticker?instId=MAGMA-USDT-SWAP"),
    ("gate futures MAGMA", "https://api.gateio.ws/api/v4/futures/usdt/tickers?contract=MAGMA_USDT"),
    ("mexc futures MAGMA", "https://contract.mexc.com/api/v1/contract/ticker?symbol=MAGMA_USDT"),
]


def main():
    for name, url in TARGETS:
        get(name, url)


if __name__ == "__main__":
    main()
