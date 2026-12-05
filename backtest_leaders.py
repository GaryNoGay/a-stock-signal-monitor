#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""板块龙头选股口径回测：纯涨幅前5 vs 四因子打分前5 vs 分层前5。

数据源：东方财富板块成分股榜（当前成分）+ 东财日K（push2his，前复权）。
注意：成分股用当前名单，存在幸存者偏差；成交额/换手/市值用日K成交量与当前市值按比例
反推的代理值，不是历史真实值，结果只用于比较三种口径的相对优劣，不是收益承诺。
"""
import json
import math
import time
from collections import defaultdict

import stock_monitor as sm
import stock_picker as sp

sm.LEVEL_ALERT = False
sm.SECTOR_LEADER_N = 5
sm.SECTOR_LEADER_MODE = "score"

BARS = 150
MAX_STOCKS_PER_SECTOR = 22
SECTORS = 2
STEP = 3
FORWARD = 5


def sector_list():
    try:
        rows = sm.fetch_sector_ranks()
    except Exception as e:
        print("板块榜抓取失败", e)
        return []
    return [(r[0], r[1]) for r in rows[:12]]


def constituents(sector_code):
    url = sm.SECTOR_LEADERS_URL.format(code=sector_code, n=200)
    for attempt in range(3):
        try:
            raw = sm._http_get(url, timeout=15)
            diff = ((json.loads(raw.decode("utf-8", "ignore")).get("data") or {}).get("diff")) or []
            break
        except Exception:
            if attempt == 2:
                return []
            time.sleep(0.8 * (attempt + 1))
    out = []
    for x in diff:
        code = str(x.get("f12") or "").strip()
        name = str(x.get("f14") or "").strip()
        if code and name and not sm._is_excluded_leader(code, name):
            mv = sm._num(x.get("f20"))
            out.append((code, name, mv or 0.0, sm._num(x.get("f6")) or 0.0))
    out.sort(key=lambda x: x[3], reverse=True)
    return out[:MAX_STOCKS_PER_SECTOR]


def fetch_series(code):
    bars = sp.fetch_daily(code, count=BARS)
    bars = [b for b in bars if b.get("c") and b.get("h") and b.get("l") and b.get("v")]
    return bars[-BARS:]


def build_features(series, cur_mv, i):
    """把历史某一天的行情翻译成线上打分函数需要的字段（代理口径）。"""
    b = series[i]
    p = b["c"]
    prev = series[i - 1]["c"]
    pct = (p / prev - 1) * 100 if prev else 0.0
    amount = b["v"] * 100 * p                       # 东财成交量单位：手
    vols = [x["v"] for x in series[max(0, i - 20):i + 1]]
    avg20 = sum(vols) / max(1, len(vols)) or 1
    avg5 = sum(vols[-5:]) / min(5, len(vols)) or 1
    turn = b["v"] / avg20 * 5.0                     # 换手代理，非真实换手率
    ratio = b["v"] / avg5                           # 量比代理
    mv = cur_mv * p / series[-1]["c"]               # 市值按价格比例反推
    chg60 = (p / series[i - 60]["c"] - 1) * 100 if i >= 60 else 0.0
    span = b["h"] - b["l"]
    pos = (p - b["l"]) / span * 100 if span > 0 else 50.0
    return {"f2": p, "f3": pct, "f6": amount, "f8": turn, "f10": ratio,
            "f20": mv, "f24": chg60, "f15": b["h"], "f16": b["l"],
            "f17": b["o"], "f18": prev, "close": p}


def eligible(d):
    return (d["f6"] >= 1e8 and 5e9 <= d["f20"] <= 2e11
            and 1 <= d["f8"] <= 20)


def pick(feats, mode):
    cands = [{"name": c, "code": c, "_": d}
             for c, d in feats.items() if eligible(d)]
    if len(cands) < 5:
        return []
    if mode == "pct":
        cands.sort(key=lambda x: x["_"]["f3"], reverse=True)
        return [c["code"] for c in cands[:5]]
    if mode == "score":
        return [x[2] for x in sm._score_sector_leaders(cands)]
    if mode == "revert":
        # 对照：强势股回调低吸（当日下跌但60日仍强、成交额居前）
        pool = [c for c in cands if c["_"]["f24"] > 0 and c["_"]["f3"] < 0]
        pool.sort(key=lambda c: (c["_"]["f3"], -c["_"]["f6"]))
        return [c["code"] for c in pool[:5]]
    # layered：情绪龙头2 + 容量中军2 + 弹性补涨1；从全部合格票里分类挑，
    # 而不是只在综合分前5里贴标签（否则与 score 完全等价）。
    ranked = sm._score_sector_leaders(cands)
    used = set()
    leader = [x[2] for x in ranked if x[5] == "情绪龙头"][:2]
    used.update(leader)
    rest = [c for c in cands if c["code"] not in used]
    mid = sorted([c for c in rest if c["_"]["f20"] >= 2e10],
                 key=lambda c: c["_"]["f20"] + c["_"]["f6"] / 1e7, reverse=True)[:2]
    used.update(c["code"] for c in mid)
    rest = [c for c in rest if c["code"] not in used]
    bounce = sorted([c for c in rest if c["_"]["f24"] < 30],
                    key=lambda c: c["_"]["f24"])[:1]
    used.update(c["code"] for c in bounce)
    out = leader + [c["code"] for c in mid] + [c["code"] for c in bounce]
    for item in ranked:
        if len(out) >= 5:
            break
        if item[2] not in used:
            out.append(item[2])
            used.add(item[2])
    return out[:5]


def run():
    result = defaultdict(list)
    # 成分股多的行业板块做兜底：板块涨幅榜接口偶发失败，且当日涨幅榜前列多是
    # 成分很少的细分板块，不适合做横截面打分（样本不足5只就没法比较三种口径）。
    fallback = [("BK1036", "半导体"), ("BK0473", "证券Ⅱ"), ("BK0475", "银行Ⅱ"),
                ("BK0438", "食品饮料"), ("BK1203", "非银金融"), ("BK1210", "交通运输")]
    pairs = sector_list()[:40] + fallback
    seen, picked_sectors = set(), []
    for sec_code, sec_name in pairs:
        if sec_code in seen:
            continue
        seen.add(sec_code)
        mem = constituents(sec_code)
        if len(mem) >= 25:
            picked_sectors.append((sec_code, sec_name, mem))
            if len(picked_sectors) >= SECTORS:
                break
    if not picked_sectors:
        print("没有成分股足够多的板块，回测终止", flush=True)
        return
    print("回测板块：", [(c, n, len(m)) for c, n, m in picked_sectors], flush=True)
    for sec_code, sec_name, members in picked_sectors:
        print(f"{sec_name} 候选 {len(members)} 只，开始取日K…", flush=True)
        series, mv = {}, {}
        for code, name, cur_mv, _ in members:
            try:
                bars = fetch_series(code)
            except Exception:
                bars = []
            if len(bars) >= 80:
                series[code] = bars
                mv[code] = cur_mv
            time.sleep(0.05)
        if len(series) < 15:
            print(f"{sec_name} 有效样本不足，跳过", flush=True)
            continue
        # 用共同交易日对齐（取最长序列的日期）
        base = max(series.values(), key=len)
        dates = [b["date"] for b in base]
        idx = {code: {b["date"]: i for i, b in enumerate(bar)} for code, bar in series.items()}
        print(f"  {sec_name} 有效日K {len(series)} 只，基准日期 {len(dates)} 天", flush=True)
        for pos in range(65, len(dates) - FORWARD - 1, STEP):
            day = dates[pos]
            feats, fwd = {}, {}
            for code, bars in series.items():
                i = idx[code].get(day)
                j = idx[code].get(dates[pos + FORWARD])
                if i is None or j is None or i < 60:
                    continue
                d = build_features(bars, mv[code], i)
                feats[code] = d
                fwd[code] = (bars[j]["c"] / bars[i]["c"] - 1) * 100
            if len(feats) < 12:
                continue
            if day == dates[65]:
                print(f"  {sec_name} 样本日 {day}：合格候选 "
                      f"{sum(1 for d in feats.values() if eligible(d))}/{len(feats)}", flush=True)
            bench = sum(fwd[c] for c in feats) / len(feats)
            for mode in ("pct", "score", "layered", "revert"):
                codes = pick(feats, mode)
                if len(codes) < 5:
                    continue
                ret = sum(fwd[c] for c in codes) / len(codes)
                result[mode].append((day, ret - bench, ret, bench))
        print(f"{sec_name} 完成，累计样本 "
              + "/".join(f"{m}:{len(v)}" for m, v in result.items()), flush=True)

    summary = {}
    for mode, rows in result.items():
        ex = [r[1] for r in rows]
        if not ex:
            continue
        cum, peak, mdd = 0.0, 0.0, 0.0
        for v in ex:
            cum += v
            peak = max(peak, cum)
            mdd = min(mdd, cum - peak)
        summary[mode] = {
            "events": len(ex),
            "avg_excess_5d_pct": round(sum(ex) / len(ex), 3),
            "win_rate_pct": round(100.0 * sum(1 for v in ex if v > 0) / len(ex), 1),
            "avg_basket_pct": round(sum(r[2] for r in rows) / len(rows), 3),
            "avg_benchmark_pct": round(sum(r[3] for r in rows) / len(rows), 3),
            "cum_excess_pct": round(cum, 2),
            "max_drawdown_of_excess_pct": round(mdd, 2),
        }
    print("BACKTEST_RESULT_JSON=" + json.dumps(summary, ensure_ascii=False), flush=True)
    print("回测口径：当前成分股名单 + 前复权日K；成交额/换手/市值为代理值；"
          "t日收盘选股、t+5收盘卖出、等权；基准为同板块全部合格成分股等权。", flush=True)


if __name__ == "__main__":
    run()
