#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Check which market-data endpoints are reachable from the runner (geo-block diagnosis)."""
import json
import urllib.error
import urllib.request

TARGETS = [
    ("binance-fapi-ping", "GET", "https://fapi.binance.com/fapi/v1/ping", None),
    ("binance-fapi-ticker", "GET", "https://fapi.binance.com/fapi/v1/ticker/24hr?symbol=BTCUSDT", None),
    ("binance-fapi1", "GET", "https://fapi1.binance.com/fapi/v1/ping", None),
    ("binance-spot-vision", "GET", "https://data-api.binance.vision/api/v3/ping", None),
    ("binance-us", "GET", "https://api.binance.us/api/v3/ping", None),
    ("coingecko", "GET", "https://api.coingecko.com/api/v3/ping", None),
    ("hyperliquid", "POST", "https://api.hyperliquid.xyz/info", {"type": "meta"}),
    ("okx", "GET", "https://www.okx.com/api/v5/public/time", None),
    ("bybit", "GET", "https://api.bybit.com/v5/market/time", None),
    ("gate", "GET", "https://api.gateio.ws/api/v4/spot/time", None),
    ("mexc", "GET", "https://api.mexc.com/api/v3/time", None),
    ("bitget", "GET", "https://api.bitget.com/api/v2/public/time", None),
    ("kucoin", "GET", "https://api.kucoin.com/api/v1/timestamp", None),
    ("kraken-futures", "GET", "https://futures.kraken.com/derivatives/api/v3/instruments", None),
]


def main():
    for name, method, url, payload in TARGETS:
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"User-Agent": "probe/1.0", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                body = r.read(160).decode("utf-8", "replace").replace("\n", " ")
                print("%-22s OK   HTTP %s  %s" % (name, r.status, body[:120]))
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read(200).decode("utf-8", "replace").replace("\n", " ")
            except Exception:
                pass
            print("%-22s FAIL HTTP %s  %s" % (name, e.code, body[:160]))
        except Exception as e:
            print("%-22s FAIL %s" % (name, e))


if __name__ == "__main__":
    main()
