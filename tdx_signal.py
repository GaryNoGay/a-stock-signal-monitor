#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
通达信「分时买卖提示」指标的 Python 复现（1 分钟周期）
=====================================================
把用户提供的分时副图公式逐根重算，输出买卖信号。纯标准库，无第三方依赖。

设计要点（与通达信屏幕显示的关系）
----------------------------------
1) 周期固定 1 分钟。公式里的 EMA(LOW,36) / EMA(HIGH,30) / LLV(L,55) /
   HHV(H,55) 因此是 36 / 30 / 55 个「分钟」，不是天。
2) 通达信 EMA(X,N) = SMA(X,N,2) = (2*X + (N-2)*Y') / N，权重是 2/N，
   **不是** 常见金融 EMA 的 2/(N+1)。这里严格按通达信实现，否则数值对不上。
3) DYNAINFO(3)/(5)/(6) = 昨收 / 当日最高 / 当日最低。通达信在历史 K 线上
   也返回「当前」值（未来函数），所以历史箭头会随行情重绘、无法回测。
   云端要检测「自上次运行以来新出现的信号」，必须使用稳定不重绘的序列，
   因此这里按因果方式计算：每根 bar 用「截至该分钟的当日累计高低」+ 昨收
   构造 中线1。信号一旦出现就不会被后续行情抹掉，才能可靠去重、不漏报。
4) 只取行情接口能给的 320 根跨日 1 分钟 K 线，足够 55 根预热。
5) 绘图语句（STICKLINE / DRAWICON / DRAWTEXT / COLOR* / LINETHICK / POINTDOT）
   不参与数值计算；DRAWICON 与 DRAWTEXT 的条件本身就是信号，已逐条实现。

数据源（依次兜底，均为公开行情接口，无鉴权）
  腾讯 ifzq.gtimg.cn  m1      -> 320 根跨日 1 分钟 OHLC（首选）
  新浪 quotes.sina.cn scale=1 -> 320 根跨日 1 分钟 OHLC（字段最规范）
  腾讯 web.ifzq.gtimg.cn 分时  -> 当日每分钟一个价，近似构造 OHLC（降级）

信号清单（买 4 类 + 卖 4 类 + 叠加 2 类）
  买：★买(BB0) / 下单买入(BB) / 准备买入(AA) / 低吸买点
  卖：★卖(DD0) / 下单卖出(DD) / 准备卖出(CC) / 高抛卖点
      过滤：现价距中线1 超过 SELL_NEAR_MID_PCT（默认 0.5%）的卖点丢弃，
            只在强势衰竭（贴近中线）时认可，减少卖飞；设 0 关闭过滤。
          这几类贴中线的卖点在展示层统一叫「黄金卖点」（最高优先级单独推送）。
  分级卖点：普通卖点 = 现价自上而下穿越分时阻力线（上轨 = 日低+P1*0.875），
            不看中线距离、每次穿越都报（按 bar 时间戳去重），合并进普通提醒；
            RESISTANCE_SELL_ENABLED=0 关闭。
  叠加：黄金买点（2026-12-31 起合并原「超强买点」+「黄金买点」）= 任一分时买点
        且通过五重过滤（吸筹 V7>0、价≥MA(C,20)×0.98、量>MA(V,5)×1.2、价<中线1），
        其中叠加底背离（38 分钟新低 + 趋势线拐头）者在 detail 里标注「底背离」，
        未叠加者标注「未形成底背离」，均替换该分钟普通买点避免重复。
        SUPER_TRIPLE_FILTER=0 回退旧口径（吸筹 VAR7 >= 本轮峰值 × 0.4）。
       超强卖点 = 任一分时卖点 且 同一分钟主力出货够强
        （镜像指标见 distribution_values：高价创 38 分钟新高 + 收盘回落力度，
         EMA3 平滑后 >= 本轮峰值 × STRONG_DISTRIB_RATIO，默认 0.4），
        命中时替换该分钟普通卖点，详情保留原卖点名称；同样受中线过滤约束。
  买点过滤：普通买点须低于中线1 至少 BUY_BELOW_MID_PCT（默认 0.5%），
            紧贴中线的买点误报率高（实测涨概率 17% vs 深跌后 79%）。
            在黄金买点判断之后执行，黄金买点不受影响；设 0 关闭过滤。
  灰度降噪：默认隐藏「下单买入」（BB1~BB5 穿档），保留 ★买/准备买入/低吸/黄金；
            HIDE_ORDER_BUY=0 恢复。过滤在黄金升级之后执行，不误伤升级信号。
  kind=cross  上穿类，瞬时出现，按「标的|信号|bar 时间戳」去重
  kind=state  状态类，会连续成立，按「标的|信号|交易日」去重（一天一次）
"""

import json
import os
import re
import urllib.request
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")


def _env_flag(name, default=True):
    """读开关：空串（GitHub 未配 Secret）用默认值；只有显式 0 才关闭。"""
    v = os.getenv(name, "")
    if v is None or str(v).strip() == "":
        return default
    return str(v).strip() != "0"


def _env_float(name, default):
    """读浮点配置：空串（未配 Secret）或非数字时用默认值。"""
    v = os.getenv(name, "")
    try:
        return float(str(v).strip()) if v is not None and str(v).strip() != "" else default
    except (TypeError, ValueError):
        return default


# 中线1 系数：支撑 = L1 + P1*0.5/8，阻力 = L1 + P1*7/8，
# 中线1 = (支撑+阻力)/2 = L1 + P1 * (0.0625 + 0.875)/2 = L1 + P1*0.46875
MID_COEF = 0.46875

# 超强买点口径开关（默认开=对齐通达信五重过滤+黄金买点；设 0 回退旧「吸筹强度」口径）
SUPER_TRIPLE_FILTER = _env_flag("SUPER_TRIPLE_FILTER", True)
TRIPLE_VOL_RATIO = _env_float("TRIPLE_VOL_RATIO", 1.2)  # 量能过滤：V > MA(V,5) * 此倍数
TRIPLE_MA_CLOSE = 20      # 趋势过滤：C > MA(C,N) * TRIPLE_TREND_RATIO
# 趋势过滤系数：通达信原式 C>MA(C,20)（系数1.0）在1分钟周期下与「买点在超卖低位」
# 天然互斥（买点处 C/MA20 普遍≈0.99），照搬会让超强买点几乎永不触发。
# 默认放宽到 0.98（买点仍须接近MA20、不追高），实测德福今日多出1个有效信号；
# 设 1.0 = 严格照通达信公式；设 0 = 关闭趋势过滤。
TRIPLE_TREND_RATIO = _env_float("TRIPLE_TREND_RATIO", 0.98)
TRIPLE_MA_VOL = 5         # 量能过滤均线周期
TRIPLE_FILTER_BARS = 15   # 超强/黄金买点 FILTER 去重周期
TRIPLE_DIVERGE_BARS = 38  # 底背离 LLV(LOW,N) 周期
TRIPLE_G_Z = 8            # 低吸买点的 Z:=8（G<Z 且趋势线<Z）


def log(msg):
    print(f"[{datetime.now(CST):%H:%M:%S}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# SECTION: 通达信公式函数
# ---------------------------------------------------------------------------

def sma(xs, n, m):
    """通达信 SMA(X,N,M)：Y = (M*X + (N-M)*REF(Y,1)) / N，初值 Y=X[0]"""
    out = []
    y = None
    for x in xs:
        if x is None:
            out.append(None)
            continue
        y = x if y is None else (m * x + (n - m) * y) / n
        out.append(y)
    return out


def ema(xs, n):
    """通达信 EMA(X,N) = SMA(X,N,2)"""
    return sma(xs, n, 2)


def ref(xs, n):
    """REF(X,N)：N 根前的值，越界返回 None"""
    return [xs[i - n] if i - n >= 0 else None for i in range(len(xs))]


def llv(xs, n):
    """LLV(X,N)：含当前在内的 N 根最低"""
    out = []
    for i in range(len(xs)):
        w = [x for x in xs[max(0, i - n + 1):i + 1] if x is not None]
        out.append(min(w) if w else None)
    return out


def hhv(xs, n):
    """HHV(X,N)：含当前在内的 N 根最高"""
    out = []
    for i in range(len(xs)):
        w = [x for x in xs[max(0, i - n + 1):i + 1] if x is not None]
        out.append(max(w) if w else None)
    return out


def cross(a, b, n):
    """CROSS(A,B)：A 上穿 B。a / b 可为常数或等长序列。

    通达信语义：REF(A,1) <= REF(B,1) AND A > B。
    CROSS(89, 趋势线) 这类写法即「趋势线从 >=89 跌破 89」，本实现同样适用。
    """
    seq_a = [a] * n if not isinstance(a, (list, tuple)) else a
    seq_b = [b] * n if not isinstance(b, (list, tuple)) else b
    out = []
    for i in range(n):
        if i == 0:
            out.append(False)
            continue
        x0, x1 = seq_a[i - 1], seq_a[i]
        y0, y1 = seq_b[i - 1], seq_b[i]
        if None in (x0, x1, y0, y1):
            out.append(False)
            continue
        out.append(bool(x0 <= y0 and x1 > y1))
    return out


def filter_sig(xs, n):
    """FILTER(X,N)：X 成立后，其后 N 根强制不成立"""
    out = [False] * len(xs)
    block_until = -1
    for i, x in enumerate(xs):
        if i <= block_until:
            continue
        if x:
            out[i] = True
            block_until = i + n
    return out


def _lt(a, b, default=False):
    return default if a is None or b is None else a < b


def _gt(a, b, default=False):
    return default if a is None or b is None else a > b


# ---------------------------------------------------------------------------
# SECTION: 行情数据
# ---------------------------------------------------------------------------

def _f(v):
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def _http_get(url, timeout=10, extra_headers=None):
    headers = {"User-Agent": UA}
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _tencent_m1(code, count=320):
    """腾讯 1 分钟 K 线：字段顺序 [时间, 开, 收, 高, 低, 量, ...]"""
    url = ("https://ifzq.gtimg.cn/appstock/app/kline/mkline"
           "?param=%s,m1,,%d" % (code, count))
    d = json.loads(_http_get(url).decode("utf-8", "ignore"))
    arr = (d.get("data", {}).get(code, {}).get("m1") or [])
    bars = []
    for row in arr:
        if len(row) < 5:
            continue
        ts = str(row[0]).strip()
        if len(ts) != 12 or not ts.isdigit():
            continue
        o, c, h, l = _f(row[1]), _f(row[2]), _f(row[3]), _f(row[4])
        if None in (o, c, h, l):
            continue
        vol = _f(row[5]) if len(row) > 5 else None  # 手数；缺失置 0
        bars.append({"ts": ts, "date": ts[:8],
                     "open": o, "high": h, "low": l, "close": c,
                     "vol": vol if vol is not None else 0.0})
    return bars


def _sina_m1(code, count=320):
    """新浪 1 分钟 K 线：标准 OHLC JSONP，需带 Referer"""
    url = ("https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_x=/"
           "CN_MarketDataService.getKLineData?symbol=%s&scale=1&ma=no&datalen=%d"
           % (code, count))
    raw = _http_get(url, extra_headers={
        "Referer": "https://finance.sina.com.cn"
    }).decode("utf-8", "ignore")
    m = re.search(r"=\(\[(.*)\]\);", raw, re.S)
    if not m:
        return []
    arr = json.loads("[" + m.group(1) + "]")
    bars = []
    for it in arr:
        ts = re.sub(r"\D", "", str(it.get("day", "")))[:12]
        if len(ts) != 12:
            continue
        o, h = _f(it.get("open")), _f(it.get("high"))
        l, c = _f(it.get("low")), _f(it.get("close"))
        if None in (o, c, h, l):
            continue
        vol = _f(it.get("volume"))  # 股数，除以100换算成手数，与腾讯口径对齐
        bars.append({"ts": ts, "date": ts[:8],
                     "open": o, "high": h, "low": l, "close": c,
                     "vol": (vol / 100.0) if vol is not None else 0.0})
    return bars


def _tencent_minute_approx(code, count=320):
    """降级源：腾讯分时走势（当日每分钟一个价），近似构造 OHLC。

    只有当日数据、且没有分钟内真实高低，精度低于前两个源，仅用于
    两个 K 线源都不可用时保证链路不中断。
    """
    url = "https://web.ifzq.gtimg.cn/appstock/app/minute/query?code=%s" % code
    d = json.loads(_http_get(url).decode("utf-8", "ignore"))
    node = d.get("data", {}).get(code, {}).get("data", {})
    rows = node.get("data") or []
    date = re.sub(r"\D", "", str(node.get("date") or ""))[:8]
    if len(date) != 8:
        date = datetime.now(CST).strftime("%Y%m%d")
    bars = []
    prev = None
    for row in rows:
        parts = str(row).split()
        if len(parts) < 2:
            continue
        hhmm, price = parts[0], _f(parts[1])
        if len(hhmm) != 4 or price is None:
            continue
        o = prev if prev is not None else price
        bars.append({"ts": date + hhmm, "date": date,
                     "open": o, "close": price,
                     "high": max(o, price), "low": min(o, price),
                     "vol": 0.0})  # 分时近似源无量，量能过滤将不触发（安全降级）
        prev = price
    return bars[-count:]


def fetch_bars(code, count=320):
    """依次尝试三个源，返回 (bars, 源名称)。至少 80 根才认为可用（55 根预热 + 余量）"""
    for fn, label in ((_tencent_m1, "腾讯1分钟K线"),
                      (_sina_m1, "新浪1分钟K线"),
                      (_tencent_minute_approx, "腾讯分时(近似)")):
        try:
            bars = fn(code, count)
            if len(bars) >= 80:
                bars.sort(key=lambda b: b["ts"])
                return bars, label
            log(f"{label} 数据不足（{len(bars)} 根），尝试下一个源")
        except Exception as e:
            log(f"{label} 获取失败：{type(e).__name__}: {e}")
    return [], "无"


# ---------------------------------------------------------------------------
# SECTION: 指标与信号
# ---------------------------------------------------------------------------

def midline_series(bars):
    """逐 bar 复现 中线1（因果版，信号不会随后续行情重绘）。

    H1 = MAX(昨收, 当日截至当前累计最高)
    L1 = MIN(昨收, 当日截至当前累计最低)
    P1 = H1 - L1
    中线1 = (支撑 + 阻力)/2 = L1 + P1 * 0.46875
    """
    days = {}
    for b in bars:
        days.setdefault(b["date"], []).append(b)
    day_list = sorted(days)
    prev_close = {}
    for i, day in enumerate(day_list):
        prev_close[day] = (days[day_list[i - 1]][-1]["close"]
                           if i > 0 else days[day][0]["open"])

    out = []
    cur_day = None
    cum_h = cum_l = None
    for b in bars:
        if b["date"] != cur_day:
            cur_day = b["date"]
            cum_h, cum_l = b["high"], b["low"]
        else:
            cum_h, cum_l = max(cum_h, b["high"]), min(cum_l, b["low"])
        pc = prev_close[cur_day]
        h1, l1 = max(pc, cum_h), min(pc, cum_l)
        out.append(l1 + (h1 - l1) * MID_COEF)
    return out


def resistance_series(bars):
    """逐 bar 因果「阻力线」= 分时主图上轨 = L1 + P1*0.875（红线）。

    与 midline_series 完全同源：H1=MAX(昨收,当日累计最高)、L1=MIN(昨收,当日累计最低)、
    P1=H1-L1。系数 0.875 对应主图公式「上轨:=日低+P1*0.875」。无未来函数。
    """
    days = {}
    for b in bars:
        days.setdefault(b["date"], []).append(b)
    day_list = sorted(days)
    prev_close = {}
    for i, day in enumerate(day_list):
        prev_close[day] = (days[day_list[i - 1]][-1]["close"]
                           if i > 0 else days[day][0]["open"])

    out = []
    cur_day = None
    cum_h = cum_l = None
    for b in bars:
        if b["date"] != cur_day:
            cur_day = b["date"]
            cum_h, cum_l = b["high"], b["low"]
        else:
            cum_h, cum_l = max(cum_h, b["high"]), min(cum_l, b["low"])
        pc = prev_close[cur_day]
        h1, l1 = max(pc, cum_h), min(pc, cum_l)
        out.append(l1 + (h1 - l1) * 0.875)
    return out


# 超强买点的吸筹强度门槛：VAR7 >= 该股本轮K线峰值 × 此比例。
# 用相对值而非绝对数值，是因为不同股票的 VAR7 量级能差一倍以上（实测生益峰值约31、
# 德福约66），固定数值会导致有的股票几乎全命中、有的几乎不命中。0.4 实测三只均约
# 4~5 次/天。想更宽松调低（如 0.3），想更严格调高（如 0.5）。
STRONG_ABSORB_RATIO = 0.4

# 超强卖点的出货强度门槛：VAR7 >= 该股本轮K线峰值 × 此比例。
# 与买点保持同一相对口径（不同股票量级差异大，不能用绝对值）。
# 实测 13 只票 320 根分钟线：比例 0.4 时 51 个卖点中 22 个升级，
# 升级样本 15 分钟后平均 -0.38%、上涨占比 9%（全部卖点为 -0.24% / 16%）。
# 想更宽松调低，想更严格调高。
STRONG_DISTRIB_RATIO = 0.4

# 卖点过滤：只有「现价距中线1不超过此百分比」时才认可卖出信号。
# 原公式要求 C>中线1 才报卖点，导致股价远离中线（仍在强势区）时也反复喊卖，
# 实测这类卖点之后 15 分钟反而上涨（真跌仅约 1 成，与随机时点无异）。
# 现价贴近中线 = 强势已经衰竭，此时卖出信号才有意义。
# 实测（5 只股票）：不过滤真跌率 10%，阈值 1.0% 时保留约 6%、真跌率升到 23%。
# 2026-12-08 生产口径复核：1.0% 时超额 -0.001%(t=-0.02)，0.5% 时 n=97、
# 胜52.6%、超额 +0.094%(t=1.44)，故默认改 0.5。设 1.0 回退旧行为，设 0 关闭过滤。
SELL_NEAR_MID_PCT = _env_float("SELL_NEAR_MID_PCT", 0.5)

# 普通卖点（跌破阻力线）：分时主图上的阻力线=上轨=L1+(H1-L1)*0.875，
# 与中线1 同源、同一套当日累计高低构造，因果无未来函数。
# 触发：现价 close 自上而下穿越上轨（前一根 close>=上轨、当前 close<上轨）。
# 不看中线距离、每次穿越都报（按 bar 时间戳去重），在展示层并入普通提醒。
# 设 0 关闭（回退到只有中线卖点）。
RESISTANCE_SELL_ENABLED = _env_flag("RESISTANCE_SELL_ENABLED", True)

# 买点过滤：普通买点要求「现价低于中线1 至少此百分比」才认可。
# 原公式只要求 C<中线1（贴着中线也算），实测紧贴中线（-0.5%~0）的买点
# 15 分钟后平均跌 0.19%、上涨占比仅 17%；而低于中线 0.5% 以上的买点
# 15 分钟平均涨 0.71%、上涨占比 79%。差距显著，故加此过滤减少误报。
# 注意：超强买点不受此过滤影响（已有吸筹强度叠加作为独立筛选）。
# 实测（5 只股票）：★买 12→2、下单买入 31→11、低吸 11→7、准备买入 10→1，
# 保留下来的样本 15 分钟平均涨幅全部转正。设 0 关闭过滤。
BUY_BELOW_MID_PCT = 0.5

# 灰度降噪：默认隐藏「下单买入」（BB1~BB5 上穿档位），保留 ★买/准备买入/低吸/超强/黄金。
# 生产 analyze() 口径 5 日样本：「下单买入」n=111、超额 -0.214%（t=-4.38），是买点主要拖累。
# 设 0 恢复旧行为（继续推送下单买入）。
HIDE_ORDER_BUY = _env_flag("HIDE_ORDER_BUY", True)


def absorb_values(bars):
    """通达信「主力吸货 / 主力吸筹」指标的 Python 复现（1 分钟周期）。

    原公式（逐句对应，不含绘图语句）：
      VAR1:=REF(LOW,1);
      VAR2:=SMA(ABS(LOW-VAR1),3,1)/SMA(MAX(LOW-VAR1,0),3,1)*100;
      VAR3:=EMA(IF(CLOSE*1.2,VAR2*10,VAR2/10),3);
      VAR4:=LLV(LOW,38);
      VAR5:=HHV(VAR3,38);
      VAR6:=IF(LLV(LOW,90),1,0);
      VAR7:=EMA(IF(LOW<=VAR4,(VAR3+VAR5*2)/2,0),3)/618*VAR6;
     主力吸货:=VAR7;  STICKLINE(VAR7,0,VAR7,...) 即 VAR7>0 时画出柱子。

    通达信 IF(X,A,B) 把 X 当布尔用：非 0 即真。
      · CLOSE*1.2 对股票恒 >0，故 VAR3 = EMA(VAR2*10,3)；
      · LLV(LOW,90) 对股票恒 >0，故 VAR6 = 1。
    这里仍按原表达式判一遍，保留忠实度。
    返回与 bars 等长的 VAR7 列表；VAR7>0 视为「有主力吸筹」。
    """
    n = len(bars)
    low = [b["low"] for b in bars]
    close = [b["close"] for b in bars]

    # VAR1 / VAR2：类 RSI 的强度，分母为 0 时按通达信记 0
    var1 = [None] + low[:-1]
    absd, up = [], []
    for i in range(n):
        d = 0.0 if var1[i] is None else low[i] - var1[i]
        absd.append(abs(d))
        up.append(max(d, 0.0))
    sma_abs = sma(absd, 3, 1)
    sma_up = sma(up, 3, 1)
    var2 = []
    for i in range(n):
        den = sma_up[i]
        var2.append(sma_abs[i] / den * 100
                    if den is not None and abs(den) > 1e-12 else 0.0)

    # VAR3:=EMA(IF(CLOSE*1.2,VAR2*10,VAR2/10),3)
    var2x = [v * 10 if (close[i] * 1.2) != 0 else v / 10
             for i, v in enumerate(var2)]
    var3 = ema(var2x, 3)

    # VAR4 / VAR5 / VAR6
    var4 = llv(low, 38)
    var5 = hhv(var3, 38)
    l90 = llv(low, 90)
    var6 = [1.0 if (v is not None and v != 0) else 0.0 for v in l90]

    # VAR7:=EMA(IF(LOW<=VAR4,(VAR3+VAR5*2)/2,0),3)/618*VAR6
    inner = []
    for i in range(n):
        if var4[i] is not None and low[i] <= var4[i]:
            base_val = (var3[i] + var5[i] * 2) / 2 if var5[i] is not None else var3[i] / 2
            inner.append(base_val)
        else:
            inner.append(0.0)
    var7 = ema(inner, 3)
    return [(var7[i] / 618) * var6[i] for i in range(n)]


def distribution_values(bars):
    """「主力出货」强度（主力吸货的镜像），1 分钟周期，与 bars 等长。

    构造思路（吸货是「创新低时有人接」，出货是「创新高时有人抛」）：
      1. 用收盘价回落力度替代吸货公式里的下影力度：
         VAR1:=REF(CLOSE,1);
         VAR2:=SMA(ABS(CLOSE-VAR1),3,1)/SMA(MAX(VAR1-CLOSE,0),3,1)*100;
      2. VAR3:=EMA(VAR2*10,3)（股票 CLOSE*1.2 恒真，同吸货公式）；
      3. VAR4:=HHV(HIGH,38)，VAR5:=HHV(VAR3,38)；
      4. VAR6:=IF(HHV(HIGH,90),1,0)，与吸货的 IF(LLV(LOW,90),1,0) 对称；
      5. VAR7:=EMA(IF(HIGH>=VAR4,(VAR3+VAR5*2)/2,0),3)/618*VAR6。
    即：只在价格冲到近 38 分钟新高、且收盘回落（卖压）明显时给出强度。
    经 EMA 平滑后同样不能看 VAR7>0，须与本轮峰值比较（STRONG_DISTRIB_RATIO）。
    纯 OHLC 计算，不依赖成交量，三路行情源都能算。
    """
    n = len(bars)
    high = [b["high"] for b in bars]
    close = [b["close"] for b in bars]

    # VAR1 / VAR2：收盘回落力度（d<0 即收盘走低时分子放大）
    var1 = [None] + close[:-1]
    absd, down = [], []
    for i in range(n):
        d = 0.0 if var1[i] is None else close[i] - var1[i]
        absd.append(abs(d))
        down.append(max(-d, 0.0))
    sma_abs = sma(absd, 3, 1)
    sma_down = sma(down, 3, 1)
    var2 = []
    for i in range(n):
        den = sma_down[i]
        var2.append(sma_abs[i] / den * 100
                    if den is not None and abs(den) > 1e-12 else 0.0)

    # VAR3:=EMA(VAR2*10,3)（CLOSE*1.2 对股票恒 >0）
    var3 = ema([v * 10 for v in var2], 3)

    # VAR4 / VAR5：近 38 分钟高点与力度峰值
    var4 = hhv(high, 38)
    var5 = hhv(var3, 38)

    # VAR6 / VAR7：与吸货公式完全对称的 90 分钟有效标记
    var6_raw = hhv(high, 90)
    var6 = [1.0 if (v is not None and v != 0) else 0.0 for v in var6_raw]

    # VAR7:=EMA(IF(HIGH>=VAR4,(VAR3+VAR5*2)/2,0),3)/618*VAR6
    inner = []
    for i in range(n):
        if (var4[i] is not None and var5[i] is not None
                and high[i] >= var4[i]):
            inner.append((var3[i] + var5[i] * 2) / 2)
        else:
            inner.append(0.0)
    var7 = ema(inner, 3)
    return [(var7[i] / 618) * var6[i] for i in range(n)]


def _fmt(v, nd=2):
    return "-" if v is None else f"{v:.{nd}f}"


def analyze(bars):
    """逐根重算指标，返回与 bars 等长的列表，每项含 ts / 数值 / signals。

    signals 为 [{"name","side","kind","detail"}]，空表示该 bar 无信号。
    """
    n = len(bars)
    if n < 60:
        return []

    high = [b["high"] for b in bars]
    low = [b["low"] for b in bars]
    close = [b["close"] for b in bars]

    # A:=EMA(LOW,36); B:=EMA(HIGH,30)
    A = ema(low, 36)
    B = ema(high, 30)

    # D:=(EMA(((CLOSE-A)/(B-A))*4,4))*25;  G:=D;  Z:=8
    ratio = []
    for i in range(n):
        den = B[i] - A[i]
        ratio.append((close[i] - A[i]) / den * 4 if abs(den) > 1e-9 else 0.0)
    G = [x * 25 for x in ema(ratio, 4)]

    # V11:=3*SMA(RSV55,5,1)-2*SMA(SMA(RSV55,5,1),3,1); 趋势线:=EMA(V11,3)
    ll, hh = llv(low, 55), hhv(high, 55)
    rsv = []
    for i in range(n):
        den = hh[i] - ll[i]
        rsv.append((close[i] - ll[i]) / den * 100 if abs(den) > 1e-9 else 50.0)
    s1 = sma(rsv, 5, 1)
    s2 = sma(s1, 3, 1)
    v11 = [3 * s1[i] - 2 * s2[i] for i in range(n)]
    trend = ema(v11, 3)

    mid = midline_series(bars)
    resist = resistance_series(bars) if RESISTANCE_SELL_ENABLED else None
    absorb = absorb_values(bars)   # 主力吸筹 VAR7，与 bars 等长
    absorb_peak = max(absorb) if absorb else 0.0
    absorb_line = absorb_peak * STRONG_ABSORB_RATIO  # 强度门槛（相对本轮峰值）
    distrib = distribution_values(bars)   # 主力出货 VAR7，与 bars 等长
    distrib_peak = max(distrib) if distrib else 0.0
    distrib_line = distrib_peak * STRONG_DISTRIB_RATIO

    t1, t2 = ref(trend, 1), ref(trend, 2)
    g1, g2 = ref(G, 1), ref(G, 2)

    c11, c6, c3, c1, c0 = (cross(trend, x, n) for x in (11, 6, 3, 1, 0))
    c89, c94, c97, c99, c100 = (cross(x, trend, n) for x in (89, 94, 97, 99, 100))

    filt_buy = filter_sig([t <= 11 for t in trend], 15)
    filt_sell = filter_sig([t > 89 for t in trend], 15)

    # ===== 黄金买点五重过滤（对齐用户通达信「分时TP」公式）=====
    # 吸货共振:=V7>0; 趋势过滤:=C>MA(C,20); 量能过滤:=V>MA(V,5)*1.2;
    # 位置过滤:=C<中线1; 超强条件:=(BB OR 低吸买点>0) AND 上述四项;
    # 黄金买点:=FILTER(超强条件,15); 底背离子档在 detail 中标注，不再拆成两个信号名。
    # 底背离:=LOW<=LLV(LOW,38) AND 趋势线>REF(趋势线,1)
    # 说明：BB=BB1..BB5（不含 BB0「★买」），低吸买点=G 拐头+G<Z+趋势线<8；
    #      位置由「位置过滤」统一判断，故 BB/低吸 原始条件里不含 C<中线1。
    vols = [b.get("vol", 0.0) or 0.0 for b in bars]
    ma20 = sma(close, TRIPLE_MA_CLOSE, 1)     # MA(C,20)，通达信 MA=SMA(X,N,1)
    ma5vol = sma(vols, TRIPLE_MA_VOL, 1)      # MA(V,5)
    ll38 = llv(low, TRIPLE_DIVERGE_BARS)
    t1s = ref(trend, 1)

    five_cond, gold_cond = [], []
    for i in range(n):
        bb = ((_lt(t1[i], 11) and _gt(t1[i], 6) and c11[i])
              or (_lt(t1[i], 6) and _gt(t1[i], 3) and c6[i])
              or (_lt(t1[i], 3) and _gt(t1[i], 1) and c3[i])
              or (_lt(t1[i], 1) and _gt(t1[i], 0) and c1[i])
              or (_lt(t1[i], 0) and c0[i]))
        dixi = (g1[i] is not None and g2[i] is not None and G[i] > g1[i]
                and g1[i] < g2[i] and G[i] < TRIPLE_G_Z and trend[i] < TRIPLE_G_Z)
        trend_ok = (TRIPLE_TREND_RATIO <= 0
                    or close[i] > ma20[i] * TRIPLE_TREND_RATIO)
        ok = (bb or dixi) and (absorb[i] > 0) and trend_ok \
             and (vols[i] > ma5vol[i] * TRIPLE_VOL_RATIO) and (close[i] < mid[i])
        five_cond.append(bool(ok))
        diverge = (low[i] <= ll38[i]) and (t1s[i] is not None and trend[i] > t1s[i])
        gold_cond.append(bool(ok and diverge))
    super_filtered = filter_sig(five_cond, TRIPLE_FILTER_BARS)
    gold_filtered = filter_sig(gold_cond, TRIPLE_FILTER_BARS)

    out = []
    for i, b in enumerate(bars):
        t, m, c = trend[i], mid[i], close[i]
        signals = []

        def add(name, side, kind, detail):
            signals.append({"name": name, "side": side,
                            "kind": kind, "detail": detail})

        base = f"趋势线 {_fmt(t)}｜现价 {_fmt(c, 3)}｜中线1 {_fmt(m, 3)}"

        buy_start = len(signals)  # 买入段起点，供「黄金买点」升级判断用

        # ---------------- 买入 ----------------
        # BB0:=REF(趋势线,1)<11 AND CROSS(趋势线,11) AND C<中线1  -> ★买
        if _lt(t1[i], 11) and c11[i] and c < m:
            add("★买", "buy", "cross", "趋势线上穿 11，" + base)

        # BB1..BB5 -> BB -> 下单买入(BB=1 AND C<中线1)
        bb1 = _lt(t1[i], 11) and _gt(t1[i], 6) and c11[i]
        bb2 = _lt(t1[i], 6) and _gt(t1[i], 3) and c6[i]
        bb3 = _lt(t1[i], 3) and _gt(t1[i], 1) and c3[i]
        bb4 = _lt(t1[i], 1) and _gt(t1[i], 0) and c1[i]
        bb5 = _lt(t1[i], 0) and c0[i]
        if (bb1 or bb2 or bb3 or bb4 or bb5) and c < m:
            up = next((v for cond, v in ((bb1, 11), (bb2, 6), (bb3, 3),
                                         (bb4, 1), (bb5, 0)) if cond), "-")
            add("下单买入", "buy", "cross", f"趋势线上穿 {up} 档，" + base)

        # AA:=趋势线<11 AND FILTER(趋势线<=11,15) AND C<中线1 -> 准备买入
        if t < 11 and filt_buy[i] and c < m:
            add("准备买入", "buy", "state", "趋势线低于 11（15 分钟内首次），" + base)

        # 低吸买点: G 由降转升 且 G<8 且 趋势线<8
        if (g1[i] is not None and g2[i] is not None and G[i] > g1[i]
                and g1[i] < g2[i] and G[i] < 8 and t < 8):
            add("低吸买点", "buy", "state",
                f"G 拐头向上（{_fmt(g1[i])}→{_fmt(G[i])}）且趋势线<8，" + base)

        # 黄金买点（2026-12-31 起合并原超强买点 + 黄金买点）：
        # 均按五重过滤 + FILTER(...,15) 判定，命中时替换本分钟普通买点避免重复推送。
        # 带底背离者成功率更高，保留在 detail 中不拆成两个信号名；
        # SUPER_TRIPLE_FILTER=0 时回退旧「吸筹 VAR7>=峰值×0.4」口径。
        buy_hits = [s for s in signals[buy_start:] if s["side"] == "buy"]
        if buy_hits:
            orig_names = list(dict.fromkeys(s["name"] for s in buy_hits))
            kind = "state" if any(s["kind"] == "state" for s in buy_hits) else "cross"
            if SUPER_TRIPLE_FILTER:
                if gold_filtered[i]:
                    del signals[buy_start:]
                    add("黄金买点", "buy", kind,
                        f"分时买点（{'、'.join(orig_names)}）通过五重过滤＋底背离 "
                        f"(低点≤38分钟新低 且 趋势线拐头向上)，" + base)
                elif super_filtered[i]:
                    del signals[buy_start:]
                    add("黄金买点", "buy", kind,
                        f"分时买点（{'、'.join(orig_names)}）通过五重过滤（未形成底背离） "
                        f"(吸筹V7>0、价≥{TRIPLE_MA_CLOSE}均线×{TRIPLE_TREND_RATIO}、"
                        f"量>MA5×{TRIPLE_VOL_RATIO}、价<中线1)，" + base)
            elif absorb[i] >= absorb_line and absorb_line > 0:
                del signals[buy_start:]
                add("黄金买点", "buy", kind,
                    f"分时买点（{'、'.join(orig_names)}）叠加主力吸筹放量 "
                    f"VAR7={absorb[i]:.2f}（门槛 {absorb_line:.2f}），" + base)

        # 灰度降噪：隐藏「下单买入」（BB1~BB5），但放在黄金升级之后，
        # 避免把本应升级的普通买点提前删掉。
        if HIDE_ORDER_BUY:
            signals[buy_start:] = [s for s in signals[buy_start:]
                                   if s["name"] != "下单买入"]

        # 普通买点过滤：紧贴中线（跌得不够深）的买点误报率高，丢弃。
        # 放在黄金买点判断之后：命中时普通买点已被替换，
        # 这里按名字排除，保证升级信号不受影响。
        if BUY_BELOW_MID_PCT > 0 and m:
            below_pct = (1 - c / m) * 100  # 现价低于中线的百分比，买点场景下恒为正
            if below_pct < BUY_BELOW_MID_PCT:
                signals[buy_start:] = [s for s in signals[buy_start:]
                                       if s["name"] == "黄金买点"]

        # ---------------- 卖出 ----------------
        # 卖点过滤：现价距中线过远（仍在强势区）时，趋势线高位回落多为洗盘而非真跌，
        # 实测此时卖出后 15 分钟反而上涨。只有贴近中线（强势衰竭）才认可卖点。
        # 统一在生成后拦截，保留各类卖点原公式不变，便于随时关闭过滤（SELL_NEAR_MID_PCT=0）。
        sell_start = len(signals)

        # DD0:=REF(趋势线,1)>89 AND CROSS(89,趋势线) AND C>中线1 -> ★卖
        if _gt(t1[i], 89) and c89[i] and c > m:
            add("★卖", "sell", "cross", "趋势线跌破 89，" + base)

        # DD1..DD5 -> DD -> 下单卖出(DD=1 AND C>中线1)
        dd1 = _gt(t1[i], 89) and _lt(t1[i], 94) and c89[i]
        dd2 = _gt(t1[i], 94) and _lt(t1[i], 97) and c94[i]
        # DD3 修正：原式误写为 >97 AND >99（等价于 >99，漏掉 97~99 区间），
        # 应为 >97 AND <99 —— 趋势线位于 97~99 之间下穿 97 时正常触发下单卖出。
        dd3 = _gt(t1[i], 97) and _lt(t1[i], 99) and c97[i]
        dd4 = _gt(t1[i], 99) and _lt(t1[i], 100) and c99[i]
        dd5 = _gt(t1[i], 100) and c100[i]
        if (dd1 or dd2 or dd3 or dd4 or dd5) and c > m:
            dn = next((v for cond, v in ((dd1, 89), (dd2, 94), (dd3, 97),
                                         (dd4, 99), (dd5, 100)) if cond), "-")
            add("下单卖出", "sell", "cross", f"趋势线跌破 {dn} 档，" + base)

        # CC:=趋势线>89 AND FILTER(趋势线>89,15) AND C>中线1 -> 准备卖出
        if t > 89 and filt_sell[i] and c > m:
            add("准备卖出", "sell", "state", "趋势线高于 89（15 分钟内首次），" + base)

        # 高抛卖点:IF(趋势线>95,50,0)
        if t > 95:
            add("高抛卖点", "sell", "state", "趋势线高于 95，" + base)

        # 超强卖点：任一分时卖点 + 同一分钟主力出货放量（VAR7>=峰值×门槛）→ 升级提示。
        # 与买点对称：出货强度是独立的筛选条件，命中后替换该分钟普通卖点避免重复。
        # 去重节奏取最宽松者（state 优先于 cross）；仍受下方中线过滤约束。
        sell_hits = [s for s in signals[sell_start:] if s["side"] == "sell"]
        if sell_hits and distrib[i] >= distrib_line and distrib_line > 0:
            del signals[sell_start:]
            orig_names = list(dict.fromkeys(s["name"] for s in sell_hits))
            kind = "state" if any(s["kind"] == "state" for s in sell_hits) else "cross"
            add("超强卖点", "sell", kind,
                f"分时卖点（{'、'.join(orig_names)}）叠加主力出货放量 "
                f"VAR7={distrib[i]:.2f}（门槛 {distrib_line:.2f}），" + base)

        # 统一过滤卖点：现价距中线1 超过阈值则丢弃（强势区假卖点）。
        # 用绝对值，因为卖出信号本就要求 C>中线1，即 c/m-1 恒为正。
        if SELL_NEAR_MID_PCT > 0:
            dist_pct = (c / m - 1) * 100 if m else 0.0
            if dist_pct > SELL_NEAR_MID_PCT:
                signals[sell_start:] = [s for s in signals[sell_start:]
                                        if s["side"] != "sell"]

        # 普通卖点：现价自上而下穿越阻力线（上轨），不看中线距离。
        # 独立于上面的中线卖点过滤，放在过滤之后执行，因此不受 SELL_NEAR_MID_PCT 影响。
        # 每次穿越都报，kind=cross 按 bar 时间戳去重（同一根只报一次）。
        if RESISTANCE_SELL_ENABLED and i > 0:
            rp, r = resist[i - 1], resist[i]
            if rp and r and close[i - 1] >= rp and c < r:
                add("普通卖点", "sell", "cross",
                    f"现价跌破阻力线（上轨 {_fmt(r, 3)}），" + base)

        # resist 与「普通卖点（跌破阻力线）」同源同一条上轨，带出供阻力预警复用：
        # 预警判定「现价逼近阻力线但未跌破」时必须用这条线，而不是日线压力位。
        # RESISTANCE_SELL_ENABLED=0 时 resist 为 None，此处容错输出 None。
        out.append({"ts": b["ts"], "date": b["date"],
                    "hhmm": b["ts"][8:10] + ":" + b["ts"][10:12],
                    "close": c, "trend": t, "mid": m, "g": G[i],
                    "resist": (resist[i] if resist else None),
                    "absorb": absorb[i], "distrib": distrib[i],
                    # 量能比 V/MA(V,5)：与超强买点五重过滤、回测量能分档同源，
                    # 供 stock_monitor 的买点软分档使用（零新增请求、不改信号生成）
                    "vol_ratio": (vols[i] / ma5vol[i]
                                  if ma5vol[i] and ma5vol[i] > 0 else None),
                    "signals": signals})
    return out


def scan(code, count=320, realtime_price=None, realtime_hhmm=None):
    """对外入口：返回 (逐 bar 结果列表, 源名称)。

    realtime_price / realtime_hhmm: 盘中实时快照价及当前时刻 HHMM（如 "0945"）。
    仅当最后一根的标签 == realtime_hhmm（即它正是当前分钟、K 线尚未走完）时，
    把它的 close 临时替换为实时价再算指标 —— HTTP K 线用「分钟结束时刻」做标签，
    比通达信分时图（分钟开始时刻）晚一分钟，同一笔成交价错位；覆盖后趋势线
    可贴近通达信屏幕显示。盘后最后一根已收盘、或历史分钟，一律不动。
    只改 close、不改 high/low：抬高 high 会放大 HHV55 分母反压趋势线。
    """
    bars, source = fetch_bars(code, count)
    if not bars:
        return [], source
    if (realtime_price is not None and realtime_hhmm
            and bars[-1]["ts"][8:] == realtime_hhmm):
        try:
            px = float(realtime_price)
            if px > 0:
                bars = [dict(b) for b in bars]   # 浅拷贝，不改源数据
                bars[-1]["close"] = px
        except (TypeError, ValueError):
            pass
    return analyze(bars), source
