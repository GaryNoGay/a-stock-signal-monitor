#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
通达信「日线级别突破 + 突破回踩」选股公式的 Python 复现
========================================================
把用户提供的日线选股公式逐只、逐 bar 重算，扫全市场后输出当日命中股票。
纯 Python 3 标准库，无第三方依赖。

公式复现（严格按通达信语义）
----------------------------
  前高20   = REF(HHV(H,20),1)        截至昨日的前 20 根日线最高价
  放量      = V > MA(V,20)*1.5
  突破条件 = C > 前高20 AND 放量
  突破位   = VALUEWHEN(突破条件, 前高20)  最近一次突破日的前高20
  突破天数 = BARSLAST(突破条件)           距最近一次突破的 bar 数（当日=0）
  回踩条件 = 1<=突破天数<=5 AND L<=突破位*1.01
             AND C>=突破位 AND C>MA(C,20)
  选股      = (突破条件 OR 回踩条件) AND 非ST AND 非688 AND 非8 开头

新增过滤（用户 2026-11-20 要求）
--------------------------------
  流通市值 50 亿 ~ 2000 亿（东财 f21，单位元，50e8 <= f21 <= 2000e8）
  剔除连续三年亏损：2023 / 2024 / 2025 三个年报归母净利润均 < 0

数据接口（公开、无鉴权）
------------------------
  东财 clist     全市场代码/名称/流通市值（分页，100 只/页）
  东财 datacenter 年报归母净利润（按报告期批量，500 条/页）
  腾讯 ifzq.gtimg.cn m1→day  120 根日 K 线（20 线程并发）

盘中语义说明
------------
  日 K 线末根是当日实时值（已验证与快照一致）。14:30 运行时「收盘价 C」
  仍是浮动最新价，故"收盘突破"实为"当前价突破"，盘中可能突破后回落。
"""

import os
import json
import math
import time
import random
import urllib.request
import urllib.error
import concurrent.futures
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

# 流通市值区间（元）
MIN_FLOAT_MV = 50_0000_0000      # 50 亿
MAX_FLOAT_MV = 2000_0000_0000    # 2000 亿

def _env_num(name, default, cast=float):
    """容空读取数值环境变量。GitHub Actions 未配的 Secret 会注入空字符串，
    此时 os.getenv(key, default) 不会用默认值，float('') 会崩溃，故显式判空。
    """
    v = os.getenv(name, "")
    if v is None or str(v).strip() == "":
        return default
    try:
        return cast(v)
    except (TypeError, ValueError):
        return default


# 集合竞价选股参数（可用环境变量覆盖；调度开关在 stock_monitor.py）
# 策略核心：高开幅度适中 + 竞价放量 + 真金白银，排除一字板/过热
AUCTION_RISE_MIN = _env_num("AUCTION_RISE_MIN", 2.0)                # 竞价高开下限 %
AUCTION_RISE_MAX = _env_num("AUCTION_RISE_MAX", 7.0)                # 竞价高开上限 %（排除一字板/过热）
AUCTION_VOL_RATIO_MIN = _env_num("AUCTION_VOL_RATIO_MIN", 1.5)      # 量比下限
AUCTION_AMOUNT_MIN = _env_num("AUCTION_AMOUNT_MIN", 1000.0)         # 竞价额下限（万元）
AUCTION_TOP_N = _env_num("AUCTION_TOP_N", 5, cast=int)              # 最多推送只数

# 14:30 选股的 RPS（相对价格强度）排序：默认开启，按过去 N 日涨幅的横截面百分位排名取前几只
# 回测结论（2025-09~2026-12，4368只，次日买入持有5日）：
#   30日周期在强市(+0.23%)/弱市(+0.14%)都稳定为正，是短线最稳的回看窗口；
#   20日反而最差(强市+0.05%/弱市-0.11%)，50日偏中线、短线失效；10日强市强但弱市转负。
#   故默认由 50 改为 30（短线口径）。想恢复中线用 RPS_PERIOD=50。
RPS_ENABLED = os.getenv("RPS_ENABLED", "1").strip() != "0"
RPS_PERIOD = _env_num("RPS_PERIOD", 30, cast=int)      # RPS 回看交易日数（默认30日≈1.5个月，短线实测最优）
RPS_TOP_N = _env_num("RPS_TOP_N", 5, cast=int)         # 按 RPS 取前 N 只（默认5）
RPS_MIN = _env_num("RPS_MIN", 0.0)                     # RPS 最低门槛（0=不设，仅排序取前N）

# 14:30 选股第二组：RPS 排名上升最快（当前 RPS − N 个交易日前的 RPS）
# 与上面的 RPS 排序复用同一批日 K，不额外请求；按排名跃升幅度取前几只
RPS_RISE_ENABLED = os.getenv("RPS_RISE_ENABLED", "0").strip() == "1"   # 默认关闭（2026-12-02，用户要求暂关）
RPS_RISE_LOOKBACK = _env_num("RPS_RISE_LOOKBACK", 5, cast=int)  # 对比几个交易日前，默认5
RPS_RISE_MIN = _env_num("RPS_RISE_MIN", 20.0)          # RPS 至少上升多少位，默认20
RPS_RISE_TOP_N = _env_num("RPS_RISE_TOP_N", 5, cast=int)       # 取跃升最快前 N 只

# 14:30 选股第三组：RPS 强势但不过热的「次强区间」（原前10名 2026-12-01 改造）
# 回测：最顶尖的票（RPS≥95）反而跑不过次强那批，故只选 RPS 落在 [MIN, MAX) 的股票。
# 默认区间 79~94：低于79不够强，≥95视为过热剔除。区间内按 RPS 降序取前 N 只。
# 复用同一批日 K 涨幅数据，不额外发请求。
RPS_LEADER_ENABLED = os.getenv("RPS_LEADER_ENABLED", "0").strip() == "1"   # 默认关闭（2026-12-02，用户要求暂关）
RPS_LEADER_N = _env_num("RPS_LEADER_N", 5, cast=int)           # 区间内最多取几只，默认5（与另外两组一致）
RPS_BAND_MIN = _env_num("RPS_BAND_MIN", 79, cast=int)          # 区间下限（含）
RPS_BAND_MAX = _env_num("RPS_BAND_MAX", 95, cast=int)          # 区间上限（不含），≥95 算过热

# 连续三年亏损使用的年报报告期
REPORT_DATES = ("2025-12-31", "2024-12-31", "2023-12-31")

KLINE_COUNT = 120          # 日 K 线根数（>=20 预热 + 5 回踩窗口足够）
WORKERS = 20               # 并发线程数（东财实测稳定，20 线程全市场约 11-20 秒）


def log(msg):
    print(f"[{datetime.now(CST):%H:%M:%S}] {msg}", flush=True)


def http_get(url, referer=None, timeout=20):
    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as f:
        return f.read()


# ---------------------------------------------------------------------------
# 通达信公式函数（逐 bar 因果，无未来函数）
# ---------------------------------------------------------------------------

def ma(xs, n):
    """MA(X,N)：含当前的 N 根简单均值，不足 N 根返回 None"""
    out = []
    s = 0.0
    for i, x in enumerate(xs):
        s += x
        if i >= n:
            s -= xs[i - n]
        out.append(s / n if i >= n - 1 else None)
    return out


def hhv(xs, n):
    """HHV(X,N)：含当前的 N 根最高"""
    out = []
    for i in range(len(xs)):
        w = xs[max(0, i - n + 1):i + 1]
        out.append(max(w) if w else None)
    return out


def ref(xs, n):
    """REF(X,N)：N 根前的值，越界 None"""
    return [xs[i - n] if i - n >= 0 else None for i in range(len(xs))]


# ---------------------------------------------------------------------------
# 数据获取
# ---------------------------------------------------------------------------

def _fetch_universe_page(pn, retries=4):
    """拉一页全市场列表（并发用）。带指数退避重试，防东财临时断连/限流。"""
    url = ("https://push2.eastmoney.com/api/qt/clist/get"
           f"?pn={pn}&pz=100&po=1&np=1&fltt=2&invt=2&fid=f12"
           "&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
           "&fields=f12,f14,f21")
    for i in range(retries):
        try:
            d = json.loads(http_get(url, "https://quote.eastmoney.com/", timeout=15))
            return (d.get("data") or {}).get("diff") or []
        except Exception:
            if i < retries - 1:
                time.sleep(0.6 * (2 ** i) + random.random() * 0.3)
    return []


def fetch_universe():
    """全市场 A 股列表 + 流通市值，返回 (全部标的, 各步骤计数)。
    57 页用线程池并发拉取（云端顺序拉要 104 秒，并发约 6 秒）。
    """
    def fetch_once():
        out = []
        # clist 接口对高并发敏感：降到 8 线程 + 每页退避重试，避免整批被断连返回空
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            futures = {ex.submit(_fetch_universe_page, pn): pn for pn in range(1, 61)}
            for fut in concurrent.futures.as_completed(futures):
                try:
                    diff = fut.result()
                except Exception:
                    continue
                for x in diff:
                    code = str(x.get("f12") or "")
                    name = str(x.get("f14") or "")
                    mv = x.get("f21")
                    mv = float(mv) if isinstance(mv, (int, float)) else None
                    market = "sh" if code.startswith("6") else "sz"
                    out.append({"code": market + code, "plain": code,
                                "name": name, "float_mv": mv})
        return out

    rows = fetch_once()
    # 整体兜底：正常应有 5000+ 只，若明显偏少说明整批被限流，冷却后再抓一轮
    if len(rows) < 2000:
        log(f"全市场首轮只抓到 {len(rows)} 只，疑似限流，冷却 5 秒重试…")
        time.sleep(5)
        rows2 = fetch_once()
        if len(rows2) > len(rows):
            rows = rows2
    # 并发后按代码排序，保证结果稳定
    rows.sort(key=lambda r: r["code"])
    total = len(rows)

    #  formula 的过滤：ST / 科创 688 / 北证 8 开头
    kept = [r for r in rows
            if "ST" not in r["name"].upper()
            and not r["plain"].startswith("688")
            and not r["plain"].startswith("8")]
    after_formula = len(kept)

    #  新增：流通市值 50 亿 ~ 2000 亿
    kept = [r for r in kept
            if r["float_mv"] is not None
            and MIN_FLOAT_MV <= r["float_mv"] <= MAX_FLOAT_MV]
    after_mv = len(kept)
    return kept, {"total": total, "after_formula": after_formula, "after_mv": after_mv}


def _fetch_profit_page(args):
    """拉某一报告期的一页归母净利润"""
    date, pn = args
    url = ("https://datacenter-web.eastmoney.com/api/data/v1/get"
           "?reportName=RPT_LICO_FN_CPD"
           "&columns=SECURITY_CODE,SECURITY_NAME_ABBR,REPORTDATE,PARENT_NETPROFIT"
           f"&filter=(REPORTDATE%3D%27{date}%27)"
           f"&pageNumber={pn}&pageSize=500"
           "&sortColumns=SECURITY_CODE&sortTypes=1&source=WEB&client=WEB")
    d = json.loads(http_get(url, "https://data.eastmoney.com/"))
    res = d.get("result") or {}
    return date, res.get("pages") or 0, res.get("data") or []


def fetch_loss_set():
    """连续三年（2023/2024/2025 年报）归母净利润均 < 0 的普通代码集合"""
    tasks = [(date, pn) for date in REPORT_DATES for pn in range(1, 30)]
    by_year = {date: {} for date in REPORT_DATES}
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for date, pages, data in ex.map(_fetch_profit_page, tasks):
            for x in data:
                code = str(x.get("SECURITY_CODE") or "")
                profit = x.get("PARENT_NETPROFIT")
                if code and isinstance(profit, (int, float)):
                    by_year[date][code] = float(profit)
    sets = [{c for c, p in by_year[d].items() if p < 0} for d in REPORT_DATES]
    loss = sets[0] & sets[1] & sets[2]     # 三年都在亏损集合 = 连续三年亏损
    return loss, {d: len(by_year[d]) for d in REPORT_DATES}


def fetch_daily(code, count=KLINE_COUNT, retries=2):
    """取日 K 线，返回 [{date,o,c,h,l,v}, ...]。
    多源兜底 + 失败重试，最终失败返回 []，不抛异常中断全局扫描。
      源1：东财 push2his（高频下最稳，20 线程全市场约 11-20 秒）
      源2：腾讯 web.ifzq.gtimg.cn（qfq 日线）
    """
    plain = code[2:] if code[:2] in ("sh", "sz") else code
    secid = ("1." if plain.startswith("6") else "0.") + plain
    em_url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get"
              f"?secid={secid}&fields1=f1,f2"
              "&fields2=f51,f52,f53,f54,f55,f56&klt=101&fqt=1"
              f"&end=20500101&lmt={count}")
    tx_url = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
              f"?param={code},day,,,{count},qfq")

    def parse_em(d):
        kl = (d.get("data") or {}).get("klines") or []
        bars = []
        for row in kl:
            p = row.split(",")
            try:
                # 东财 klines: 日期,开,收,高,低,成交量,...
                bars.append({"date": p[0], "o": float(p[1]), "c": float(p[2]),
                             "h": float(p[3]), "l": float(p[4]), "v": float(p[5])})
            except (ValueError, IndexError):
                continue
        return bars

    def parse_tx(d):
        node = (d.get("data") or {}).get(code) or {}
        arr = node.get("qfqday") or node.get("day") or []
        bars = []
        for row in arr:
            try:
                bars.append({"date": row[0], "o": float(row[1]), "c": float(row[2]),
                             "h": float(row[3]), "l": float(row[4]), "v": float(row[5])})
            except (ValueError, IndexError, TypeError):
                continue
        return bars

    for attempt in range(retries):
        for url, ref, parser in ((em_url, "https://quote.eastmoney.com/", parse_em),
                                 (tx_url, None, parse_tx)):
            try:
                d = json.loads(http_get(url, ref))
                bars = parser(d)
                if bars:
                    return bars
            except urllib.error.HTTPError as e:
                if e.code not in (429, 500, 501, 502, 503, 504):
                    continue
            except Exception:
                continue
        if attempt < retries - 1:
            time.sleep(0.15 * (attempt + 1))
    return []


# ---------------------------------------------------------------------------
# 公式判定
# ---------------------------------------------------------------------------

def evaluate(bars):
    """对一只股票的日线序列判定最新一根是否命中选股条件。
    返回 dict（signal/price/level/...）或 None。
    """
    n = len(bars)
    if n < 25:
        return None
    H = [b["h"] for b in bars]
    L = [b["l"] for b in bars]
    C = [b["c"] for b in bars]
    V = [b["v"] for b in bars]

    pre_high = ref(hhv(H, 20), 1)      # REF(HHV(H,20),1)：不含当日
    ma_v = ma(V, 20)
    ma_c = ma(C, 20)

    breakout = []
    for i in range(n):
        ph, mv = pre_high[i], ma_v[i]
        breakout.append(bool(ph is not None and mv is not None
                             and C[i] > ph and V[i] > mv * 1.5))

    # VALUEWHEN(突破条件, 前高20) 与 BARSLAST(突破条件)
    level = None
    last_j = None
    level_last = None
    days_last = None
    for i in range(n):
        if breakout[i]:
            level = pre_high[i]
            last_j = i
        level_last = level
        days_last = (i - last_j) if last_j is not None else None

    i = n - 1
    today = bars[i]["date"]
    # 突破：当日 C 突破前高且放量
    if breakout[i]:
        return {"signal": "突破", "date": today, "price": C[i],
                "level": pre_high[i], "vol_ratio": V[i] / ma_v[i],
                "days": 0}
    # 回踩：1~5 天前突破，今日最低回踩到突破位附近、收盘站稳且 20 日线上
    d, lv = days_last, level_last
    if (d is not None and 1 <= d <= 5 and lv is not None and ma_c[i] is not None
            and L[i] <= lv * 1.01 and C[i] >= lv and C[i] > ma_c[i]):
        return {"signal": "回踩", "date": today, "price": C[i],
                "level": lv, "days": d, "vol_ratio": V[i] / ma_v[i] if ma_v[i] else None,
                "ma20": ma_c[i]}
    return None


def change_over(bars, period, offset=0):
    """截至倒数第 (offset+1) 根、往前 period 根的涨幅（%）。
    offset=0 即当前最新一段涨幅（RPS 当前值）；offset>0 用于算「N 个交易日前」的 RPS。
    数据不足返回 None。
    """
    if len(bars) <= period + offset:
        return None
    base = bars[-1 - offset - period]["c"]
    last = bars[-1 - offset]["c"]
    if not base or base <= 0:
        return None
    return (last / base - 1) * 100


def _worker(stock):
    """单只扫描；返回 (命中dict或None, 当前涨幅, N日前涨幅, 最新价)。
    两种涨幅对每只票都算（供 RPS 排名 / RPS 跃升用），异常吞掉不影响全市场。"""
    try:
        bars = fetch_daily(stock["code"])
        need_chg = RPS_ENABLED or RPS_RISE_ENABLED or RPS_LEADER_ENABLED
        chg = change_over(bars, RPS_PERIOD) if need_chg else None
        prev = change_over(bars, RPS_PERIOD, RPS_RISE_LOOKBACK) if RPS_RISE_ENABLED else None
        price = bars[-1]["c"] if bars else None
        hit = evaluate(bars)
        if hit:
            hit = dict(stock, **hit)   # 并入 code/name/price 等基础信息
            hit["_chg"] = chg
            return hit, chg, prev, price
        return None, chg, prev, price
    except Exception as e:
        log(f"扫描 {stock['code']} 异常：{type(e).__name__}: {e}")
    return None, None, None, None


def pick(limit=None):
    """主流程：返回 (命中列表, 统计信息)"""
    stats = {}
    universe, counts = fetch_universe()
    stats.update(counts)
    log(f"全市场 {counts['total']} 只 → 公式过滤后 {counts['after_formula']} → "
        f"市值 50~2000 亿后 {counts['after_mv']} 只")

    loss, year_counts = fetch_loss_set()
    stats["loss_all"] = len(loss)
    loss_in_universe = sum(1 for r in universe if r["plain"] in loss)
    stats["loss"] = loss_in_universe
    log(f"连续三年亏损名单（全库含退市/新三板）{len(loss)} 只，"
        f"其中在 A 股待选池内 {loss_in_universe} 只")
    log(f"各年报记录数 {year_counts}（含非 A 股，仅用于构造亏损名单）")

    before = len(universe)
    universe = [r for r in universe if r["plain"] not in loss]
    stats["after_loss"] = len(universe)
    log(f"市值过滤后 {before} 只 → 剔除连续三年亏损后 {len(universe)} 只")

    if limit:
        universe = universe[:limit]

    hits = []
    all_changes = []    # 全池每只票的当前区间涨幅，供 RPS 横截面排名
    all_prev = []       # 全池每只票的 N 日前区间涨幅，供历史 RPS 横截面排名
    rise_rows = []      # 每只票 (code, name, price, 当前涨幅, N日前涨幅)，供 RPS 跃升排名
    leader_rows = []    # 全池每只票的 (code, name, price, 当前涨幅)，供 RPS 前N名横截面排名
    no_bar = 0          # 真正取不到 K 线的（数据源问题）
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futures = {ex.submit(_worker, s): s for s in universe}
        for fut in concurrent.futures.as_completed(futures):
            stock = futures[fut]
            try:
                hit, chg, prev, price = fut.result()
            except Exception as e:
                hit, chg, prev, price = None, None, None, None
                no_bar += 1
                log(f"任务异常：{type(e).__name__}: {e}")
            if (RPS_ENABLED or RPS_LEADER_ENABLED) and chg is not None:
                all_changes.append(chg)
            if RPS_LEADER_ENABLED and chg is not None:
                leader_rows.append({"code": stock["code"], "name": stock["name"],
                                    "price": price, "chg": chg})
            if RPS_RISE_ENABLED and chg is not None and prev is not None:
                all_prev.append(prev)
                rise_rows.append({"code": stock["code"], "name": stock["name"],
                                  "price": price, "chg": chg, "prev": prev})
            if hit:
                hits.append(hit)
    stats["no_bar"] = no_bar
    log(f"扫描完成：{len(universe)} 只，命中 {len(hits)} 只"
        + (f"（{no_bar} 只取数异常）" if no_bar else ""))

    # RPS：把每只命中票的区间涨幅，换算成它在全池里的百分位（0~100，越高越强）
    if RPS_ENABLED and all_changes:
        all_changes.sort()
        m = len(all_changes)
        import bisect
        for h in hits:
            chg = h.pop("_chg", None)
            if chg is None:
                h["rps"] = None
            else:
                # 百分位 = 涨幅低于等于自己的股票占比，取 1~99（欧奈尔口径）
                rank = bisect.bisect_right(all_changes, chg)
                h["rps"] = max(1, min(99, round(rank / m * 100)))
        # 按 RPS 降序（无 RPS 的排最后），过滤门槛，取前 N
        hits.sort(key=lambda h: (-1 if h.get("rps") is None else h["rps"]), reverse=True)
        if RPS_MIN > 0:
            hits = [h for h in hits if h.get("rps") is not None and h["rps"] >= RPS_MIN]
        before = len(hits)
        hits = hits[:RPS_TOP_N]
        stats.update(rps_pool=m, rps_before=before, rps_after=len(hits))
        log(f"RPS 排序（基于 {m} 只票过去 {RPS_PERIOD} 日涨幅百分位）："
            f"{before} 只 → 取前 {len(hits)} 只"
            + (f"（门槛 RPS≥{RPS_MIN:g}）" if RPS_MIN > 0 else ""))
    else:
        for h in hits:
            h.pop("_chg", None)
            h["rps"] = None

    # RPS 跃升：在同一批股票上，分别算「当前 RPS」和「N 个交易日前的 RPS」，
    # 差值 = 相对强度排名的上升位数。取上升最快的前 N 只。
    # 两次排名都用 rise_rows 这个同一池子，保证可比；不增加任何网络请求。
    rise_hits = []
    if RPS_RISE_ENABLED and len(rise_rows) >= 100:
        import bisect
        cur_sorted = sorted(r["chg"] for r in rise_rows)
        prev_sorted = sorted(r["prev"] for r in rise_rows)
        m = len(rise_rows)
        for r in rise_rows:
            rps_now = max(1, min(99, round(bisect.bisect_right(cur_sorted, r["chg"]) / m * 100)))
            rps_prev = max(1, min(99, round(bisect.bisect_right(prev_sorted, r["prev"]) / m * 100)))
            r["rise"] = rps_now - rps_prev
            r["rps_now"] = rps_now
            r["rps_prev"] = rps_prev
        cands = [r for r in rise_rows if r["rise"] >= RPS_RISE_MIN and r.get("price")]
        cands.sort(key=lambda r: r["rise"], reverse=True)
        before = len(cands)
        rise_hits = cands[:RPS_RISE_TOP_N]
        stats.update(rise_pool=m, rise_before=before, rise_after=len(rise_hits),
                     rise_lookback=RPS_RISE_LOOKBACK)
        log(f"RPS 跃升（对比 {RPS_RISE_LOOKBACK} 个交易日前，{m} 只票 × 两次百分位）："
            f"{before} 只上升≥{RPS_RISE_MIN:g}位 → 取前 {len(rise_hits)} 只")
    stats["rise_hits"] = rise_hits

    # RPS 强势区间（原前N名改造）：同一池子、同一批涨幅，算每只票的区间涨幅百分位，
    # 只留 RPS 落在 [RPS_BAND_MIN, RPS_BAND_MAX) 的「次强」票（剔除 ≥95 的过热票），
    # 区间内按 RPS 升序取最低的 N 只（用户要求：不要区间里分数最高的，要刚过线的次强票）。
    # 不要求突破/回踩命中，不增加网络请求。
    leader_hits = []
    if RPS_LEADER_ENABLED and len(leader_rows) >= 100:
        import bisect
        chg_sorted = sorted(r["chg"] for r in leader_rows)
        m = len(leader_rows)
        for r in leader_rows:
            r["rps"] = max(1, min(99, round(bisect.bisect_right(chg_sorted, r["chg"]) / m * 100)))
            r["rank"] = m - bisect.bisect_right(chg_sorted, r["chg"]) + 1
            r["pool"] = m
        in_band = [r for r in leader_rows
                   if r.get("price") and RPS_BAND_MIN <= r["rps"] < RPS_BAND_MAX]
        in_band.sort(key=lambda r: (r["rps"], r["chg"]))   # 升序：取区间内分数最低的 N 只
        leader_hits = in_band[:RPS_LEADER_N]
        stats.update(rps_leader_pool=m, rps_leader_after=len(leader_hits),
                     rps_band_min=RPS_BAND_MIN, rps_band_max=RPS_BAND_MAX,
                     rps_band_candidates=len(in_band))
        log(f"RPS 强势区间 [{RPS_BAND_MIN},{RPS_BAND_MAX})（{m} 只票过去 {RPS_PERIOD} 日涨幅百分位）："
            f"区间内 {len(in_band)} 只 → 取分数最低的 {len(leader_hits)} 只")
    stats["rps_leader_hits"] = leader_hits
    return hits, stats


def _fetch_auction_page(pn, retries=4):
    """拉一页集合竞价快照（含今开/昨收/量比/成交额）。
    东财 clist 高并发容易被临时断连，带指数退避重试。
    """
    url = ("https://push2.eastmoney.com/api/qt/clist/get"
           f"?pn={pn}&pz=100&po=1&np=1&fltt=2&invt=2&fid=f6"
           "&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
           "&fields=f12,f14,f2,f3,f5,f6,f10,f17,f18,f21")
    for i in range(retries):
        try:
            d = json.loads(http_get(url, "https://quote.eastmoney.com/", timeout=15))
            return (d.get("data") or {}).get("diff") or []
        except Exception:
            if i < retries - 1:
                time.sleep(0.6 * (2 ** i) + random.random() * 0.3)
    return []


def pick_auction():
    """早盘集合竞价选股：高开幅度适中 + 竞价放量 + 成交额足够。

    竞价时点说明（9:25-9:30）：
      9:25 集合竞价撮合出「今开价」(f17)，f2 现价此刻=今开，f6 成交额=竞价额，
      f10 量比=竞价量比（相对过去5日同期）。9:30 开盘后这些值迅速变化，
      因此本函数只在 AUCTION_TIME 附近那轮调用，抓到的就是竞价快照。

    筛选链（全部可在环境变量调）：
      1) 全市场 A 股，剔除 ST / 退市 / 科创688 / 北证8开头
      2) 流通市值 50~2000 亿
      3) 竞价高开 AUCTION_RISE_MIN%~AUCTION_RISE_MAX%（排除低开与一字板过热）
      4) 量比 >= AUCTION_VOL_RATIO_MIN（竞价放量）
      5) 竞价成交额 >= AUCTION_AMOUNT_MIN 万元（真金白银，防小单虚拉）
      6) 按竞价额降序取前 AUCTION_TOP_N 只

    返回 (命中列表, 统计)。异常逐页吞掉，不影响其它功能。
    """
    rows = []
    # 竞价接口限流敏感：并发降到 8（日线选股用的是另一个域名，不受影响）
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        futures = {ex.submit(_fetch_auction_page, pn): pn for pn in range(1, 61)}
        for fut in concurrent.futures.as_completed(futures):
            try:
                diff = fut.result()
            except Exception:
                continue
            for x in diff:
                code = str(x.get("f12") or "")
                name = str(x.get("f14") or "")
                def num(k):
                    v = x.get(k)
                    return float(v) if isinstance(v, (int, float)) else None
                rows.append({
                    "code": ("sh" if code.startswith("6") else "sz") + code,
                    "plain": code, "name": name,
                    "open": num("f17"), "prev": num("f18"),
                    "price": num("f2"), "chg": num("f3"),
                    "vol": num("f5"), "amount": num("f6"),
                    "vol_ratio": num("f10"), "float_mv": num("f21"),
                })
    stats = {"total": len(rows)}

    # 1) 基础过滤：ST / 退市 / 科创 / 北证
    kept = [r for r in rows
            if "ST" not in r["name"].upper()
            and "退" not in r["name"]
            and not r["plain"].startswith("688")
            and not r["plain"].startswith("8")]
    stats["after_formula"] = len(kept)

    # 2) 流通市值 50~2000 亿
    kept = [r for r in kept
            if r["float_mv"] is not None
            and MIN_FLOAT_MV <= r["float_mv"] <= MAX_FLOAT_MV]
    stats["after_mv"] = len(kept)

    # 3) 竞价高开幅度（用今开/昨收算，9:25 定格不受盘中波动影响）
    def rise(r):
        if r["open"] and r["prev"] and r["prev"] > 0:
            return (r["open"] / r["prev"] - 1) * 100
        return None
    kept = [r for r in kept
            if rise(r) is not None and AUCTION_RISE_MIN <= rise(r) <= AUCTION_RISE_MAX]
    stats["after_rise"] = len(kept)

    # 4) 量比放量
    kept = [r for r in kept
            if r["vol_ratio"] is not None and r["vol_ratio"] >= AUCTION_VOL_RATIO_MIN]
    stats["after_ratio"] = len(kept)

    # 5) 竞价成交额（万元）
    kept = [r for r in kept
            if r["amount"] is not None and r["amount"] / 1e4 >= AUCTION_AMOUNT_MIN]
    stats["after_amount"] = len(kept)

    # 补齐展示字段并排序：竞价额大的在前（资金最认可）
    for r in kept:
        r["auction_rise"] = round(rise(r), 2)
        r["amount_wan"] = round(r["amount"] / 1e4)
        r["mv_yi"] = round(r["float_mv"] / 1e8)
    kept.sort(key=lambda r: r["amount"], reverse=True)
    return kept[:AUCTION_TOP_N], stats


if __name__ == "__main__":
    import sys, time
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    t0 = time.time()
    hits, stats = pick(limit)
    print(f"\n耗时 {time.time()-t0:.1f}s | 统计 {stats}")
    for h in hits[:50]:
        print(f"  {h['signal']} {h['name']}({h['code']}) 现价{h['price']:.2f} "
              f"突破位{h['level']:.2f} 距突破{h['days']}天")
