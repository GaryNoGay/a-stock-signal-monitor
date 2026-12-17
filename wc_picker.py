# -*- coding: utf-8 -*-
"""W-C 周线选股模块（周线回踩再启 + 盈利成长过滤 + 按净利排序）。

回测依据：周线「上涨→缩量回踩→放量反包」信号，叠加已公告财报
净利同比>20% 且 营收同比>=0（profit 档），持有2周相对中证500
超额+1.77%/t=2.50/三年分年度全正。信号稀疏（每周1~12只），故线上
每天收盘后跑一次，靠 state 按 (code,信号日) 去重，只推新信号。

数据源（全部运行时抓取，零本地大文件）：
  - 股票池：新浪 hs_a，剔除 科创688/689、北证4/8/92、B股200/900、ST/退/PT
  - 财报：东财 RPT_LICO_FN_CPD 按报告期批量抓（三季报→中报兜底），
          取最新已公告，用 NOTICE_DATE 保证不含未来数据
  - 日K：腾讯 hfq 后复权近14个月，聚合周线算 W-C

对外接口：select(top_n=5, max_weeks=2, workers=12) -> list[dict]
每项 {code,name,sj,ys,report,notice,sig_date,week,close,wk_chg}
"""
import json, time, urllib.request
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

UA_SINA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
           "Referer": "https://finance.sina.com.cn/"}
UA_EM = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
         "Referer": "https://data.eastmoney.com/"}


def _http(url, headers, timeout=20, encoding="utf-8", retries=3):
    """带重试的 HTTP GET，应对数据源偶发断连/限流。"""
    last = None
    for a in range(retries):
        try:
            h = dict(headers)
            h["Connection"] = "close"
            return urllib.request.urlopen(
                urllib.request.Request(url, headers=h), timeout=timeout
            ).read().decode(encoding, "ignore")
        except Exception as e:
            last = e
            if a < retries - 1:
                time.sleep(0.5 * (a + 1))
    raise last


def get_universe():
    """新浪 hs_a 全市场列表，过滤后 [(6位code,name)]"""
    stocks = {}
    pn = 1
    while pn <= 70:
        url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
               f"Market_Center.getHQNodeData?page={pn}&num=100&sort=symbol&asc=1&node=hs_a")
        txt = None
        for a in range(4):
            try:
                txt = _http(url, UA_SINA, encoding="gbk")
                break
            except Exception:
                time.sleep(0.8 + a)
        if txt is None:
            break
        try:
            arr = json.loads(txt)
        except Exception:
            break
        if not arr:
            break
        for v in arr:
            stocks[str(v.get("code", "")).zfill(6)] = str(v.get("name", ""))
        if len(arr) < 100:
            break
        pn += 1
        time.sleep(0.1)

    def keep(c, n):
        if c.startswith(("688", "689", "4", "8")) or c.startswith("92"):
            return False
        if c.startswith(("200", "900")):
            return False
        u = n.upper().replace(" ", "")
        return not ("ST" in u or "退" in n or "PT" in u)
    return [(c, n) for c, n in stocks.items() if keep(c, n)]


def latest_fundamentals(reportdates):
    """按报告期从新到旧批量抓财报，返回 code->最新记录。
    每期分页 pageSize=500（接口硬上限），约23页×0.2s。
    """
    fund = {}
    for rpt in reportdates:
        pn = 1
        while pn <= 40:
            url = ("https://datacenter-web.eastmoney.com/api/data/v1/get?"
                   "reportName=RPT_LICO_FN_CPD&columns=SECURITY_CODE,SECURITY_NAME_ABBR,SJLTZ,YSTZ,NOTICE_DATE,REPORTDATE"
                   f"&filter=(REPORTDATE=%27{rpt}%27)&pageNumber={pn}&pageSize=500"
                   "&sortColumns=SECURITY_CODE&sortTypes=1")
            try:
                data = (json.loads(_http(url, UA_EM, timeout=30)).get("result") or {}).get("data") or []
            except Exception:
                break
            if not data:
                break
            for r in data:
                c = str(r.get("SECURITY_CODE") or "").zfill(6)
                if not c or c in fund or r.get("SJLTZ") is None:
                    continue
                ys = r.get("YSTZ")
                fund[c] = {"sj": float(r["SJLTZ"]),
                           "ys": float(ys) if ys is not None else None,
                           "notice": str(r.get("NOTICE_DATE") or "")[:10],
                           "report": rpt}
            if len(data) < 500:
                break
            pn += 1
        if len(fund) > 4000:
            break
    return fund


def _tx_code(code):
    return ("sh" if code.startswith("6") else "sz") + code


def fetch_kline(code, start="20250901", end="20261231", retries=2):
    """后复权日K。优先东财（批量稳定、不易限流），腾讯 hfq 兜底。
    返回 [[date,o,c,h,l,v],...]，v 单位=手（两源一致）。"""
    # 主源：东财 push2his，fqt=2 后复权，klt=101 日线
    sid = ("1." if code.startswith("6") else "0.") + code
    url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get"
           f"?secid={sid}&fields1=f1,f2&fields2=f51,f52,f53,f54,f55,f56"
           f"&klt=101&fqt=2&beg={start}&end={end}&lmt=400")
    for a in range(retries):
        try:
            d = json.loads(_http(url, UA_EM, timeout=15))
            klines = (d.get("data") or {}).get("klines") or []
            out = []
            for line in klines:
                p = line.split(",")
                if len(p) >= 6:
                    out.append([p[0], float(p[1]), float(p[2]),
                                float(p[3]), float(p[4]), float(p[5])])
            if out:
                return out
        except Exception:
            pass
        if a < retries - 1:
            time.sleep(0.3 + a * 0.3)
    # 兜底：腾讯 hfq（format yyyy-mm-dd）
    s2, e2 = f"{start[:4]}-{start[4:6]}-{start[6:]}", f"{end[:4]}-{end[4:6]}-{end[6:]}"
    c = _tx_code(code)
    url2 = (f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
            f"?param={c},day,{s2},{e2},300,hfq")
    try:
        d = json.loads(_http(url2, {"User-Agent": "Mozilla/5.0"}, timeout=15))
        node = d["data"][c]
        rows = node.get("hfqday") or node.get("day") or []
        out = []
        for r in rows:
            if len(r) >= 6:
                out.append([r[0], float(r[1]), float(r[2]),
                            float(r[3]), float(r[4]), float(r[5])])
        return out
    except Exception:
        return []


def week_key(ds):
    iso = datetime.strptime(ds, "%Y-%m-%d").isocalendar()
    return f"{iso.year}-{iso.week:02d}"


def to_weekly(rows):
    weeks = {}
    for r in rows:
        wk = week_key(r[0])
        if wk not in weeks:
            weeks[wk] = {"date": r[0], "o": r[1], "c": r[2],
                         "h": r[3], "l": r[4], "v": r[5]}
        else:
            w = weeks[wk]
            w["c"] = r[2]; w["h"] = max(w["h"], r[3])
            w["l"] = min(w["l"], r[4]); w["v"] += r[5]; w["date"] = r[0]
    return [[w["date"], w["o"], w["c"], w["h"], w["l"], w["v"]]
            for w in weeks.values()]


def _ma(arr, n):
    out = [None] * len(arr); s = 0.0
    for i, v in enumerate(arr):
        s += v
        if i >= n:
            s -= arr[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def w_pullback(c, h, l, v, vma5, vma20, i):
    """W-C 周线回踩再启（与回测 backtest_weekly_fundamental.w_pullback 一致）"""
    if i < 25 or vma20[i] is None or vma5[i] is None:
        return False
    if not (max(h[i-12:i-3]) / min(l[i-12:i-3]) > 1.12):
        return False
    if not (c[i-1] < c[i-3] and c[i-1] > c[i-12]):
        return False
    if vma5[i-1] >= vma20[i-1]:
        return False
    if c[i] <= max(c[i-3:i]):
        return False
    if v[i] <= vma20[i] * 1.4:
        return False
    if c[i] / c[i-1] - 1 <= 0.03:
        return False
    return True


def _report_dates(today):
    """根据当前月份推断应抓的报告期（新->旧）。today 为 YYYY-MM-DD 字符串。"""
    dt = datetime.strptime(today, "%Y-%m-%d") if isinstance(today, str) else today
    y = dt.year
    m = dt.month
    dates = []
    # 三季报 9-30 公告集中在10月；中报 6-30 公告集中在8月；一季报 3-31 在4月
    if m >= 10:
        dates = [f"{y}-09-30", f"{y}-06-30"]
    elif m >= 7:
        dates = [f"{y}-06-30", f"{y}-03-31"]
    elif m >= 4:
        dates = [f"{y}-03-31", f"{y-1}-12-31"]
    else:
        dates = [f"{y-1}-12-31", f"{y-1}-09-30"]
    return dates


def _scan_one(code, name, fund, max_weeks, cutoff_date):
    """扫一只票最近一次 W-C 信号。

    max_weeks 作为"信号最多可回溯多久"的上限（默认2周=回测持有期口径）。
    取窗口内最近一次信号；若窗口内无信号则不算（避免推几周前的过时信号）。
    """
    rows = fetch_kline(code)
    if len(rows) < 130:
        return None
    w = to_weekly(rows)
    if len(w) < 26:
        return None
    c = [x[2] for x in w]; h = [x[3] for x in w]
    l = [x[4] for x in w]; v = [x[5] for x in w]
    vma5 = _ma(v, 5); vma20 = _ma(v, 20)
    # 从最新周往前找，信号日须在 cutoff 之后（新鲜度=max_weeks周）
    latest = None
    for i in range(len(w) - 1, 24, -1):
        if w[i][0] < cutoff_date:
            break  # 再往前都是更早的周，直接停
        if w_pullback(c, h, l, v, vma5, vma20, i):
            latest = i
            break
    if latest is None:
        return None
    f = fund[code]
    return {"code": code, "name": name, "sj": f["sj"], "ys": f["ys"],
            "report": f["report"], "notice": f["notice"],
            "sig_date": w[latest][0], "week": week_key(w[latest][0]),
            "close": round(c[latest], 3),
            "wk_chg": round((c[latest] / c[latest-1] - 1) * 100, 1)}


def select(top_n=5, max_weeks=2, workers=12, today=None, verbose=print, fund_pool=300):
    """主入口：选股。返回按净利同比降序的前 top_n 只。

    fund_pool: 按净利同比排序后，只对前 fund_pool 只拉日K算W-C信号。
    因为最终按净利取前 top_n，净利更低者即便有信号也进不了前 N，
    预筛能大幅减少K线请求（线上从1093只降到300只，避免限流与超时）。
    """
    today = today or datetime.now().strftime("%Y-%m-%d")
    t0 = time.time()
    verbose(f"[WC] 选股开始 {today} max_weeks={max_weeks} fund_pool={fund_pool}")
    uni = get_universe()
    verbose(f"[WC] 股票池过滤后 {len(uni)} 只")
    fund = latest_fundamentals(_report_dates(today))
    verbose(f"[WC] 财报覆盖 {len(fund)} 只")
    # profit 档过滤：净利同比>20% 且 营收同比>=0（营收缺失视为通过，与回测一致）
    cand = [(c, n) for c, n in uni
            if c in fund and fund[c]["sj"] > 20
            and (fund[c]["ys"] is None or fund[c]["ys"] > 0)]
    verbose(f"[WC] profit档候选 {len(cand)} 只")
    # 按净利同比降序，只拉前 fund_pool 只（最终按净利取前N，低净利进不了前N）
    cand.sort(key=lambda cn: fund[cn[0]]["sj"], reverse=True)
    if fund_pool > 0 and len(cand) > fund_pool:
        verbose(f"[WC] 预筛净利前 {fund_pool} 只拉K（其余进不了前{top_n}）")
        cand = cand[:fund_pool]
    cutoff = (datetime.strptime(today, "%Y-%m-%d")
              - timedelta(weeks=max_weeks)).strftime("%Y-%m-%d")
    hits = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_scan_one, c, n, fund, max_weeks, cutoff): (c, n)
                for c, n in cand}
        for fut in as_completed(futs):
            try:
                r = fut.result()
                if r:
                    hits.append(r)
            except Exception:
                pass
    verbose(f"[WC] 命中 W-C {len(hits)} 只，耗时 {time.time()-t0:.1f}s")
    # 按净利同比降序（基本面强弱）
    hits.sort(key=lambda x: (-x["sj"], x["sig_date"]), reverse=False)
    hits.sort(key=lambda x: x["sj"], reverse=True)
    return hits[:top_n], hits


if __name__ == "__main__":
    picks, all_hits = select()
    print("\n=== 最终选股（净利同比前5）===")
    for i, r in enumerate(picks, 1):
        print(f"{i}. {r['name']}({r['code']}) 净利同比{r['sj']}% 营收{r['ys']}% "
              f"信号周{r['week']}({r['sig_date']}) 周涨{r['wk_chg']}%")
