#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""监控清单短线多维打分模块（近两周视角），供日报/周报/月报在末尾追加。

短线维度（满分100）：
  1) 两周动量 25：近10日/近5日涨幅
  2) 均线结构 20：站上MA5/10/20、多头排列、MA20走平向上
  3) 量价配合 20：5日量比、涨放量/跌缩量、最新日量能
  4) MACD动能 15：金叉/零轴上/红柱放大
  5) 价格位置 20：距20日高点、距20日低点、近5日加速
  过热扣分：RSI14过高或严重偏离MA20（防追高）。
评级：≥75 短线强势 / 45-74 中性偏强 / <45 弱势。
数据源：腾讯前复权日K，ETF回退不复权。仅诊断，不改线上配置。

对外接口：
  score_watchlist(watch, verbose=print) -> list[dict]  按总分降序
  remove_candidates(results) -> list[dict]             建议移除（弱势档）
  format_report_lines(results, removed, top_n) -> list[str]  钉钉文字版行
  build_payload_sections(results, removed, top_n, cell) -> list[dict]  报告图片 section
  cell 参数为 stock_monitor._cell，避免反向 import。
"""
import json, time, urllib.request
from datetime import datetime, timedelta

try:
    from zoneinfo import ZoneInfo
    CST = ZoneInfo("Asia/Shanghai")
except Exception:
    import datetime as _dt
    CST = _dt.timezone(_dt.timedelta(hours=8))


def _fetch_day(code, end_date=None):
    """腾讯前复权日K，近约320根；ETF/新券回退不复权。"""
    end = end_date or datetime.now(CST).strftime("%Y-%m-%d")
    start = (datetime.now(CST) - timedelta(days=400)).strftime("%Y-%m-%d")
    url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
           f"?param={code},day,{start},{end},320,qfq")
    for a in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            raw = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
            node = json.loads(raw)["data"][code]
            rows = node.get("qfqday") or node.get("hfqday") or node.get("day") or []
            out = []
            for r in rows:
                if len(r) < 6:
                    continue
                out.append({"date": r[0], "o": float(r[1]), "c": float(r[2]),
                            "h": float(r[3]), "l": float(r[4]), "v": float(r[5])})
            return out
        except Exception:
            time.sleep(0.6 + a)
    return []


def _ma(vals, n, i):
    if i + 1 < n:
        return None
    return sum(vals[i - n + 1:i + 1]) / n


def _ema(vals, n):
    k = 2 / (n + 1)
    e = vals[0]
    out = [e]
    for v in vals[1:]:
        e = v * k + e * (1 - k)
        out.append(e)
    return out


def _macd(closes):
    e12, e26 = _ema(closes, 12), _ema(closes, 26)
    dif = [a - b for a, b in zip(e12, e26)]
    dea = _ema(dif, 9)
    hist = [(a - b) * 2 for a, b in zip(dif, dea)]
    return dif, dea, hist


def _rsi(closes, n=14):
    if len(closes) < n + 1:
        return 50
    gains = losses = 0.0
    for j in range(-n, 0):
        d = closes[j] - closes[j - 1]
        gains += max(d, 0); losses += max(-d, 0)
    ag, al = gains / n, losses / n
    if al == 0:
        return 100
    return 100 - 100 / (1 + ag / al)


def _clip(x, lo=0, hi=100):
    return max(lo, min(hi, x))


def score_one(code, name, rows):
    n = len(rows)
    if n < 15:
        return {"code": code, "name": name, "total": -1, "level": "数据不足",
                "detail": {}, "penalty": 0, "ret10": 0, "vr": 0, "rsi": 0,
                "date": rows[-1]["date"] if rows else "", "pros": [f"仅{n}根K线"],
                "cons": [], "px": 0}
    c = [r["c"] for r in rows]
    h = [r["h"] for r in rows]
    low = [r["l"] for r in rows]
    v = [r["v"] for r in rows]
    i = n - 1
    px = c[i]

    k20 = 20 if n >= 25 else max(10, int(n * 0.5))
    k10 = 10 if n >= 12 else max(5, int(n * 0.3))
    ma5 = _ma(c, 5, i); ma10 = _ma(c, k10, i); ma20 = _ma(c, k20, i)
    ma20_prev = _ma(c, k20, i - 5) if i - 5 >= 0 else ma20

    ret5 = px / c[i - 5] - 1 if i >= 5 else 0
    ret10 = px / c[i - k10] - 1 if i >= k10 else 0
    ret20 = px / c[i - min(20, n - 1)] - 1

    v5 = sum(v[-5:]) / 5
    v20 = sum(v[-k20:]) / k20
    vr = v5 / v20 if v20 else 1
    upv, dnv = [], []
    for j in range(n - k10, n):
        if j <= 0:
            continue
        if c[j] > c[j - 1]:
            upv.append(v[j])
        elif c[j] < c[j - 1]:
            dnv.append(v[j])
    udr = (sum(upv) / len(upv)) / (sum(dnv) / len(dnv)) if upv and dnv else 1
    vlast = v[-1] / v5 if v5 else 1

    dif, dea, hist = _macd(c)
    dif0, dea0, hist0 = dif[i], dea[i], hist[i]
    hist_up = hist[i] > hist[i - 1] > hist[i - 2] if i >= 2 else False

    hi20 = max(h[-k20:]); low20 = min(low[-k20:])
    pos_hi = px / hi20 - 1
    pos_lo = px / low20 - 1
    rsi = _rsi(c)
    dev20 = px / ma20 - 1 if ma20 else 0

    detail = {}
    s = 0
    for th, pt in [(0.15, 25), (0.10, 21), (0.05, 16), (0.02, 12), (0, 8), (-0.05, 4), (-0.10, 1)]:
        if ret10 >= th:
            s = pt; break
    s += 3 if ret5 > 0.05 else (1 if ret5 > 0 else 0)
    detail["动量"] = _clip(s, 0, 25)

    s = 0
    if px > ma5: s += 4
    if px > ma10: s += 4
    if px > ma20: s += 4
    if ma5 > ma10: s += 3
    if ma10 > ma20: s += 3
    if ma20 > ma20_prev: s += 2
    detail["均线"] = _clip(s, 0, 20)

    s = 0
    s += 8 if vr >= 1.5 else (6 if vr >= 1.2 else (4 if vr >= 1.0 else (2 if vr >= 0.8 else 0)))
    s += 7 if udr >= 1.3 else (5 if udr >= 1.1 else (3 if udr >= 0.9 else 1))
    s += 5 if vlast >= 1.1 else (3 if vlast >= 0.9 else 1)
    detail["量价"] = _clip(s, 0, 20)

    s = 0
    if dif0 > dea0: s += 5
    if dif0 > 0 and dea0 > 0: s += 4
    elif dif0 > 0: s += 2
    if hist0 > 0: s += 3
    if hist_up: s += 3
    detail["MACD"] = _clip(s, 0, 15)

    s = 0
    s += 10 if pos_hi >= -0.02 else (8 if pos_hi >= -0.05 else (5 if pos_hi >= -0.10 else (2 if pos_hi >= -0.15 else 0)))
    s += 5 if ret5 > ret20 * 0.5 and ret5 > 0 else (2 if ret5 > 0 else 0)
    s += 5 if pos_lo >= 0.08 else (3 if pos_lo >= 0.03 else 1)
    detail["位置"] = _clip(s, 0, 20)

    penalty = 0
    tags = []
    if rsi >= 80:
        penalty += 4; tags.append(f"RSI偏高{rsi:.0f}")
    elif rsi >= 72:
        penalty += 2; tags.append(f"RSI偏高{rsi:.0f}")
    if dev20 >= 0.15:
        penalty += 3; tags.append(f"偏离MA20+{dev20*100:.0f}%")
    penalty = min(penalty, 7)

    total = round(sum(detail.values()) - penalty, 1)
    level = "短线强势" if total >= 75 else ("中性偏强" if total >= 45 else "弱势")

    pros, cons = [], []
    if ret10 >= 0.10: pros.append(f"两周+{ret10*100:.0f}%")
    if vr >= 1.2: pros.append(f"放量{vr:.1f}倍")
    if dif0 > dea0 and dif0 > 0: pros.append("零轴上金叉")
    if pos_hi >= -0.03: pros.append("逼近20日高点")
    if ma5 > ma10 > ma20: pros.append("多头排列")
    if ret10 <= 0: cons.append(f"两周{ret10*100:.0f}%")
    if vr < 0.85: cons.append(f"缩量{vr:.1f}倍")
    if dif0 < 0 and dea0 < 0: cons.append("零轴下")
    if px < ma20: cons.append("破MA20")
    if pos_hi <= -0.20: cons.append(f"距高点{pos_hi*100:.0f}%")
    cons += tags

    return {"code": code, "name": name, "date": rows[-1]["date"],
            "px": round(px, 3), "ret10": round(ret10 * 100, 1),
            "ret5": round(ret5 * 100, 1), "ret20": round(ret20 * 100, 1),
            "vr": round(vr, 2), "pos_hi": round(pos_hi * 100, 1),
            "rsi": round(rsi), "detail": detail, "penalty": penalty,
            "total": total, "level": level, "pros": pros, "cons": cons}


def score_watchlist(watch, verbose=None):
    """watch: [(code, name), ...] 或 [{'code','name'}, ...]；返回按总分降序的 list。"""
    pairs = []
    for w in watch:
        if isinstance(w, dict):
            pairs.append((w.get("code", ""), w.get("name", w.get("code", ""))))
        elif isinstance(w, (tuple, list)) and len(w) >= 2:
            pairs.append((w[0], w[1]))
    results = []
    for code, name in pairs:
        rows = _fetch_day(code)
        r = score_one(code, name, rows)
        results.append(r)
        if verbose:
            verbose(f"  {name}: {r['total']} {r['level']} 两周{r['ret10']}%")
        time.sleep(0.15)
    results.sort(key=lambda x: x.get("total", -1), reverse=True)
    return results


def remove_candidates(results):
    """建议移除：弱势档（<45），按分数升序，附主要理由。"""
    out = []
    for r in results:
        if r.get("total", 0) < 45:
            reason = "、".join(r.get("cons", [])[:3]) or "短线动量/量价均弱"
            out.append({"name": r["name"], "code": r["code"],
                        "total": r["total"], "reason": reason})
    return out


def format_report_lines(results, removed, top_n=8):
    """钉钉文字版：短线评分表 + 建议移除（markdown 引用块模拟表格）。"""
    if not results:
        return []
    shown = min(top_n, len(results)) if top_n > 0 else len(results)
    scope = (f"全部{len(results)}只排名" if shown >= len(results)
             else f"前{shown}名（共{len(results)}只）")
    lines = [f"#### 监控股短线评分·{scope}（近两周·满分100）",
             "> 维度：动量25/均线20/量价20/MACD15/位置20，过热扣分（防追高）"]
    lines.append("> 排名│标的│总分│两周│量比│评级")
    for idx, r in enumerate(results[:top_n], 1):
        mark = "🔴" if r["level"] == "短线强势" else ("🟡" if r["level"] == "中性偏强" else "⚪")
        lines.append(f"> {idx}│{r['name']}│**{r['total']}**│{r['ret10']:+}%│{r['vr']:.2f}│{mark}{r['level']}")
    if len(results) > top_n:
        tail = "、".join(f"{r['name']}{r['total']}" for r in results[top_n:])
        lines.append(f"> 其余：{tail}")
    if removed:
        lines.append("")
        lines.append("#### 建议移除（短线维度·弱势<45）")
        for x in removed:
            lines.append(f"> - {x['name']}（{x['total']}分）：{x['reason']}")
    else:
        lines.append("> 建议移除：无（无弱势标的）")
    return lines


def build_payload_sections(results, removed, top_n=8, cell=None):
    """报告图片 section（追加到 payload['sections'] 末尾）。cell=stock_monitor._cell。"""
    if not results:
        return []
    c = cell or (lambda t, col="gray", b=False: {"t": str(t), "c": col, "b": bool(b)})
    rows = [[c("排名", "gray", True), c("标的", "gray", True), c("总分", "gray", True),
             c("两周", "gray", True), c("量比", "gray", True), c("评级", "gray", True)]]
    for idx, r in enumerate(results[:top_n], 1):
        col = "red" if r["level"] == "短线强势" else ("gray" if r["level"] == "中性偏强" else "green")
        rows.append([c(idx), c(r["name"]), c(r["total"], col, True),
                     c(f"{r['ret10']:+}%", "red" if r["ret10"] >= 0 else "green"),
                     c(f"{r['vr']:.2f}"), c(r["level"], col)])
    shown = min(top_n, len(results)) if top_n > 0 else len(results)
    scope = (f"全部{len(results)}只排名" if shown >= len(results)
             else f"前{shown}名（共{len(results)}只）")
    secs = [{"kind": "table", "title": f"监控股短线评分·{scope}（满分100）",
             "cols": 6, "rows": rows}]
    note = ["维度：动量25/均线20/量价20/MACD15/位置20，过热扣分防追高",
            "评级：强势≥75 · 中性45-74 · 弱势<45（红=强势/涨，绿=弱势/跌）"]
    if removed:
        note.append("建议移除（弱势<45）：" + "、".join(
            f"{x['name']}({x['total']}分,{x['reason']})" for x in removed))
    else:
        note.append("建议移除：无")
    secs.append({"kind": "note", "title": "短线评分口径与建议", "lines": note})
    return secs


if __name__ == "__main__":
    import os
    WATCH = []
    wf = os.path.join(os.path.dirname(os.path.abspath(__file__)), "watchlist.txt")
    try:
        with open(wf, "r", encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if not ln or ln.startswith("#"):
                    continue
                p = [x.strip() for x in ln.split(",")]
                if len(p) >= 2 and p[0]:
                    WATCH.append((p[0], p[1]))
    except OSError:
        pass
    res = score_watchlist(WATCH, verbose=print)
    rm = remove_candidates(res)
    json.dump(res, open("shortterm_score.json", "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("\n=== 建议移除 ===")
    for x in rm:
        print(f"  {x['name']} {x['total']}分: {x['reason']}")
