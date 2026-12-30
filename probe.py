#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Find a field that tells tokenized-stock contracts apart from crypto on Gate futures."""
import json
import urllib.request

UA = {"User-Agent": "probe/4.0", "Accept": "application/json"}


def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    b = get("https://api.gateio.ws/api/v4/futures/usdt/contracts/BTC_USDT")
    s = get("https://api.gateio.ws/api/v4/futures/usdt/contracts/SOXL_USDT")
    keys = sorted(set(b) | set(s))
    print("%-28s %-40s %-40s" % ("key", "BTC_USDT", "SOXL_USDT"))
    for k in keys:
        bv, sv = b.get(k), s.get(k)
        if isinstance(bv, (dict, list)):
            bv = json.dumps(bv)[:38]
        if isinstance(sv, (dict, list)):
            sv = json.dumps(sv)[:38]
        mark = "  <<<" if str(bv) != str(sv) else ""
        print("%-28s %-40s %-40s%s" % (k, str(bv)[:40], str(sv)[:40], mark))
    print("=== tickers sample")
    for t in get("https://api.gateio.ws/api/v4/futures/usdt/tickers"):
        if t.get("contract") in ("BTC_USDT", "SOXL_USDT", "MAGMA_USDT"):
            print(t.get("contract"), json.dumps(t)[:400])


if __name__ == "__main__":
    main()
