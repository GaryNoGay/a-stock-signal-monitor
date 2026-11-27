#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
宙邦转债监控 -> 钉钉机器人推送
================================
运行形态：单次执行（跑一遍就退出），由 GitHub Actions 定时触发
依赖：仅 Python 3 标准库，无需 pip install，省 Actions 运行时长

监控多路信号，合并在同一条钉钉消息里推送：
  1) 价格阈值：仅对 STOCK_RULES 里填了上限/下限的标的生效；当前 5 只股票
     价格阈值均留空，只盯分时信号（宙邦转债已于 2026-11-27 移除）。
  2) 分时买卖提示指标：tdx_signal.py 复现通达信 1 分钟周期副图公式，
     逐根回放 320 根跨日 1 分钟 K 线，检测 ★买 / 下单买入 / 准备买入 /
     低吸买点 / ★卖 / 下单卖出 / 准备卖出 / 高抛卖点，共 8 类信号。
     另叠加通达信「主力吸货 VAR7」：买点出现且同一分钟吸筹放量
     （VAR7 >= 本轮峰值×40%）时升级为「超强买点」，替换该分钟的普通买点，
     避免重复推送。
     云端每 5 分钟被唤醒时补算「自上次运行以来新增的分钟」，不漏信号，
     代价是最多约 5 分钟延迟；详见 tdx_signal.py 与 部署说明.md。

价格规则写在下面的 DEFAULT_RULES 里；如果配置了 STOCK_RULES，则以它为准。

所有敏感配置从环境变量读取（在 GitHub 仓库 Settings -> Secrets and variables
-> Actions 里配置），代码里不出现任何密钥：

  DINGTALK_WEBHOOK   必填  钉钉机器人 Webhook 完整地址
  DINGTALK_SECRET    选填  机器人「加签」密钥（SEC 开头）；用关键词模式则留空
  DINGTALK_KEYWORD   选填  消息里必带的关键词，默认「股价预警」
  STOCK_RULES        选填  监控规则，JSON 或多行文本，格式见 load_rules()；
                           留空时使用 DEFAULT_RULES 的默认规则
  SIGNAL_ENABLED     选填  设为 0 时关闭分时指标信号（价格阈值仍照常监控）
  SIGNAL_CODES       选填  只对这些代码算分时信号，逗号分隔；留空=全部标的
  PICKER_ENABLED     选填  设为 1 开启 14:30 全市场选股（默认关闭）；
                           只在 14:28-14:33 窗口内执行，其它轮次不跑
  PICKER_TIME        选填  选股触发时刻（北京时间 HH:MM），默认 14:30
  PICKER_FORCE       选填  设为 1 时无视时间窗口立即选股（仅调试用）
  STATE_FILE         选填  去重状态文件路径，默认 state.json
  FORCE_RUN          选填  设为 1 时忽略交易时段判断（本地调试用）
"""

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import tdx_signal  # 通达信分时买卖提示指标复现（同目录模块）
import stock_picker  # 通达信日线突破选股（同目录模块）

# SECTION: config
CST = timezone(timedelta(hours=8))  # 东八区，深交所交易时间基准

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")


def env(name, default=""):
    """读取环境变量；未定义或空白（GitHub 未配置的 Secret 会是空串）都用默认值"""
    v = os.environ.get(name)
    if v is None or not v.strip():
        return default
    return v.strip()


WEBHOOK = env("DINGTALK_WEBHOOK")
SECRET = env("DINGTALK_SECRET")
KEYWORD = env("DINGTALK_KEYWORD", "股价预警")

# 默认监控规则（兜底用）：5 只股票，价格阈值留空=只盯分时买卖信号。
# 宙邦转债已于 2026-11-27 从监控中移除。
# 想改价位或加标的，优先在 GitHub Secrets 里覆盖 STOCK_RULES，不必改代码
DEFAULT_RULES = "\n".join([
    "sz002436,兴森科技,,",
    "sh600110,诺德股份,,",
    "sz002463,沪电股份,,",
    "sh600183,生益科技,,",
    "sz301511,德福科技,,",
])
RULES_RAW = env("STOCK_RULES", DEFAULT_RULES)
STATE_FILE = env("STATE_FILE", "state.json")
FORCE_RUN = env("FORCE_RUN") == "1"

# 全市场选股（日线突破+回踩）：默认关闭，仅在 14:30 那轮执行
PICKER_ENABLED = env("PICKER_ENABLED") == "1"
PICKER_TIME = env("PICKER_TIME", "14:30")
PICKER_FORCE = env("PICKER_FORCE") == "1"

# 分时指标信号开关。SIGNAL_CODES 留空表示对 STOCK_RULES 里的所有标的都计算；
# 只想对其中几只算时，填逗号分隔代码，如 "sz123158,sz000001"
SIGNAL_ENABLED = env("SIGNAL_ENABLED", "1") != "0"
SIGNAL_ONLY = {c.strip().lower() for c in env("SIGNAL_CODES").split(",")
               if c.strip()}


def log(msg):
    print(f"[{datetime.now(CST):%H:%M:%S}] {msg}", flush=True)


def _num(v):
    """安全转 float，空值/非法值返回 None"""
    if v is None:
        return None
    try:
        s = str(v).strip()
        if not s:
            return None
        return float(s)
    except (TypeError, ValueError):
        return None


# SECTION: rules
def load_rules(raw):
    """解析监控规则，支持两种写法。

    写法一（JSON 数组，推荐）：
      [
        {"code": "sz123158", "name": "宙邦转债", "high": 210, "low": 160}
      ]
      high = 上限价（现价 >= high 触发）
      low  = 下限价（现价 <= low  触发）
      某一侧不想监控就填 null 或直接省略该字段
      价格单位随标的：可转债是「元/张」，股票是「元/股」

    写法二（多行文本，每行一条，逗号分隔）：
      # 代码,名称,上限价,下限价     留空表示该方向不监控
      sz123158,宙邦转债,210,160

    代码前缀：沪市 sh，深市 sz，北交所 bj
    深市可转债用 12 开头的 6 位代码加 sz 前缀（如 sz123158 宙邦转债），
    与股票共用同一行情接口，最新价同样在下标 3。
    """
    raw = (raw or "").strip()
    if not raw:
        return []

    if raw.startswith("["):
        try:
            items = json.loads(raw)
        except json.JSONDecodeError as e:
            log(f"STOCK_RULES 不是合法 JSON：{e}")
            return []
        out = []
        for it in items:
            if not isinstance(it, dict) or not it.get("code"):
                continue
            code = str(it["code"]).strip().lower()
            out.append({
                "code": code,
                "name": str(it.get("name") or code).strip(),
                "high": _num(it.get("high")),
                "low": _num(it.get("low")),
            })
        return out

    out = []
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split(",")]
        parts += [""] * (4 - len(parts))
        if not parts[0]:
            continue
        out.append({
            "code": parts[0].lower(),
            "name": parts[1] or parts[0],
            "high": _num(parts[2]),
            "low": _num(parts[3]),
        })
    return out


# SECTION: quotes
def _http_get(url, timeout=8, extra_headers=None):
    headers = {"User-Agent": UA}
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def price_tencent(codes):
    """腾讯行情（主源）：一次请求批量取多个标的，返回 {code: price}

    返回文本形如 v_sz123158="51~宙邦转债~123158~177.100~...";
    以 ~ 分隔，下标 3 为最新价（社区公认字段位置，非官方文档）
    可转债与股票字段位置一致，已实测
    """
    url = "https://qt.gtimg.cn/q=" + ",".join(codes)
    raw = _http_get(url).decode("gbk", errors="ignore")
    out = {}
    for chunk in raw.split(";"):
        chunk = chunk.strip()
        if "=" not in chunk:
            continue
        var, _, val = chunk.partition("=")
        code = var.strip().replace("v_", "", 1)
        fields = val.strip().strip('"').split("~")
        if code and len(fields) > 3:
            p = _num(fields[3])
            if p and p > 0:
                out[code] = p
    return out


def price_sina(codes):
    """新浪行情（兜底源）：必须带 Referer，否则返回 403

    返回文本形如 var hq_str_sz123158="宙邦转债,今开,昨收,现价,...";
    以逗号分隔，下标 3 为最新价
    可转债与股票字段位置一致，已实测
    """
    url = "https://hq.sinajs.cn/list=" + ",".join(codes)
    raw = _http_get(url, extra_headers={
        "Referer": "https://finance.sina.com.cn"
    }).decode("gbk", errors="ignore")
    out = {}
    for chunk in raw.split(";"):
        chunk = chunk.strip()
        if "=" not in chunk:
            continue
        var, _, val = chunk.partition("=")
        code = var.strip().replace("var ", "", 1).replace("hq_str_", "", 1)
        fields = val.strip().strip('"').split(",")
        if code and len(fields) > 3:
            p = _num(fields[3])
            if p and p > 0:
                out[code] = p
    return out


def fetch_prices(codes):
    """依次尝试主源和兜底源，返回 ({code: price}, 源名称)"""
    for fn, label in ((price_tencent, "腾讯"), (price_sina, "新浪")):
        try:
            got = fn(codes)
            if got:
                return got, label
            log(f"{label}行情返回空数据，尝试下一个源")
        except Exception as e:
            log(f"{label}行情获取失败：{type(e).__name__}: {e}")
    return {}, "无"


# SECTION: session
def session_state(now):
    """判断当前是否处于深交所交易时段（可转债与股票一致，含集合竞价和收盘缓冲）"""
    if now.weekday() >= 5:
        return False, "周末休市"
    m = now.hour * 60 + now.minute
    if 9 * 60 + 15 <= m <= 11 * 60 + 32:
        return True, "上午盘"
    if 12 * 60 + 55 <= m <= 15 * 60 + 5:
        return True, "下午盘"
    return False, f"非交易时段（{now:%H:%M}）"


# SECTION: state
def load_state():
    """读取去重状态；跨日自动清空触发记录，但保留分时信号回放游标。

    fired      按交易日清空，保证状态类信号每天能重新提醒一次
    sig_cursor 每个标的已处理到的最后一根 1 分钟 K 线时间戳，跨日保留，
               否则隔夜会把昨天已处理过的 bar 又当成新 bar 重复推送
    """
    today = datetime.now(CST).strftime("%Y-%m-%d")
    state = {}
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            state = json.load(f)
    except FileNotFoundError:
        state = {}
    except Exception as e:
        log(f"状态文件读取失败，按空状态处理：{e}")
        state = {}

    cursors = state.get("sig_cursor")
    if state.get("date") != today:
        if state.get("date"):
            log(f"日期滚动 {state.get('date')} -> {today}，清空已触发记录")
        state = {"date": today, "fired": {}, "sig_cursor": cursors or {}}
    state.setdefault("date", today)
    if not isinstance(state.get("sig_cursor"), dict):
        state["sig_cursor"] = {}
    if not isinstance(state.get("fired"), dict):
        state["fired"] = {}
    return state


def save_state(state):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log(f"状态写入失败：{e}")


# SECTION: dingtalk
def send_dingtalk(title, markdown_text):
    """推送 markdown 消息到钉钉群机器人，成功返回 True"""
    if not WEBHOOK:
        log("未配置 DINGTALK_WEBHOOK，跳过推送")
        return False

    url = WEBHOOK
    if SECRET:
        ts = str(round(time.time() * 1000))
        string_to_sign = f"{ts}\n{SECRET}".encode("utf-8")
        digest = hmac.new(SECRET.encode("utf-8"), string_to_sign,
                          hashlib.sha256).digest()
        sign = urllib.parse.quote_plus(base64.b64encode(digest))
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}timestamp={ts}&sign={sign}"

    payload = json.dumps({
        "msgtype": "markdown",
        "markdown": {"title": title, "text": markdown_text},
    }).encode("utf-8")

    req = urllib.request.Request(url, data=payload, headers={
        "Content-Type": "application/json;charset=utf-8",
        "User-Agent": UA,
    })
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read().decode("utf-8")
        result = json.loads(body)
        if result.get("errcode") == 0:
            return True
        log(f"钉钉返回错误：{result}")
        if result.get("errcode") == 310000:
            log("  -> 310000 常见原因：加签密钥错误、服务器时间偏差超 1 小时、"
                "或消息未包含自定义关键词")
    except Exception as e:
        log(f"钉钉推送异常：{type(e).__name__}: {e}")
    return False


# SECTION: tdx signal
def check_tdx_signals(rules, state, now):
    """回放 1 分钟 K 线，检测通达信分时买卖指标信号。

    返回 (hits 文本列表, 待提交的游标 dict, 数据源名)。
    游标不直接写进 state：只有本轮钉钉推送成功（或本轮无待发消息）时，
    main 才会提交它；推送失败则回滚，下一轮重新检查同一批 bar 重试，
    避免「标记已处理却没发出去」造成漏报。
    """
    if not SIGNAL_ENABLED:
        return [], {}, ""

    hits = []
    sources = []
    pending = {}
    fired = state["fired"]
    cursors = state["sig_cursor"]
    today = now.strftime("%Y%m%d")
    cur_hhmm = now.strftime("%H%M")

    for r in rules:
        code = r["code"]
        if SIGNAL_ONLY and code not in SIGNAL_ONLY:
            continue
        try:
            rows, source = tdx_signal.scan(code)
        except Exception as e:
            log(f"{r['name']}({code}) 分时指标计算异常：{type(e).__name__}: {e}")
            continue
        if not rows:
            # 取不到数据就不推进游标，下一轮会自动补算这一段，不漏信号
            log(f"{r['name']}({code})：分钟K线获取失败，本轮跳过且不推进游标")
            continue

        sources.append(source)
        log(f"{r['name']}({code})：{source}，共 {len(rows)} 根分钟线，"
            f"末根 {rows[-1]['hhmm']} 趋势线 {rows[-1]['trend']:.1f}｜"
            f"现价 {rows[-1]['close']:.3f}｜中线1 {rows[-1]['mid']:.3f}")
        # 最后一根若是「当前分钟」，OHLC 尚未走完，把它排除以免信号闪现误报；
        # 盘后运行时最后一根已收盘，则正常纳入。
        settled = (rows[:-1] if len(rows) > 1
                   and rows[-1]["ts"][8:] == cur_hhmm else rows)
        if not settled:
            continue
        cursor = settled[-1]["ts"]
        last_bar = cursors.get(code)
        first_run = not last_bar

        if first_run:
            # 新功能首次上线 / 缓存丢失：只看最后一根已完成的分钟，
            # 避免把当天历史信号一次性全推出来刷屏
            candidates = settled[-1:]
            log(f"{r['name']}({code})：{source}，首次运行，仅检查最后 1 根 {cursor}")
        else:
            candidates = [x for x in settled
                          if x["ts"] > last_bar and x["date"] == today]
            log(f"{r['name']}({code})：{source}，回放 {len(candidates)} 根新分钟"
                f"（游标 {last_bar} → {cursor}）")

        pending[code] = cursor

        picked = []
        for bar in candidates:
            for s in bar["signals"]:
                # cross 类按 bar 时间戳去重（一天可多次出现独立买点）；
                # state 类按交易日去重（连续成立，一天只提醒一次）
                key = (f"{code}|sig|{s['name']}|day" if s["kind"] == "state"
                       else f"{code}|sig|{s['name']}|{bar['ts']}")
                if key in fired:
                    log(f"  -> {bar['hhmm']} {s['name']}（已提醒，跳过）")
                    continue
                fired[key] = bar["hhmm"]
                picked.append((bar, s))
                log(f"  -> 触发：{bar['hhmm']} {s['name']}｜{s['detail']}")

        if not picked:
            continue
        # 买 / 卖分行展示，仍合并进同一条钉钉消息（省额度、避限流）
        for side, label in (("buy", "买入"), ("sell", "卖出")):
            group = [(b, s) for b, s in picked if s["side"] == side]
            if not group:
                continue
            names = list(dict.fromkeys(s["name"] for _, s in group))
            times = sorted({b["hhmm"] for b, _ in group})
            span = times[0] if len(times) == 1 else f"{times[0]}~{times[-1]}"
            last = group[-1][0]
            hits.append(
                f"- **{r['name']}**（{code.upper()}）分时{label}信号 {span}："
                + "、".join(f"`{x}`" for x in names)
                + f"｜最新 {last['hhmm']}：趋势线 {last['trend']:.1f}，"
                  f"现价 {last['close']:.3f}，中线1 {last['mid']:.3f}"
            )
    return hits, pending, "/".join(dict.fromkeys(sources))


# SECTION: 全市场选股（日线突破+回踩）
def run_picker(now):
    """按时间窗口决定是否执行全市场选股，返回 (消息行列表, 数据源标签)。
    仅在 PICKER_ENABLED=1 且（命中 PICKER_TIME 附近 ±3 分钟 或 PICKER_FORCE）时运行。
    任何异常都吞掉，绝不影响价格阈值与分时信号主线。
    """
    if not PICKER_ENABLED and not PICKER_FORCE:
        return [], ""
    if not PICKER_FORCE:
        try:
            hh, mm = (int(x) for x in PICKER_TIME.split(":"))
            target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if abs((now - target).total_seconds()) > 180:
                return [], ""      # 不在选股窗口，其它轮次跳过（省额度）
        except Exception:
            return [], ""
    # 非交易时段且非强制 → 跳过（周末/收盘后不空跑选股）
    if not FORCE_RUN and not PICKER_FORCE:
        t = now.hour * 100 + now.minute
        if not (930 <= t <= 1130 or 1300 <= t <= 1500):
            return [], ""

    log("启动全市场选股（日线突破+回踩，市值50-1000亿，剔除连续三年亏损）…")
    try:
        hits, stats = stock_picker.pick()
    except Exception as e:
        log(f"全市场选股异常（不影响价格/分时监控）：{type(e).__name__}: {e}")
        return [], ""
    log(f"选股完成：{stats.get('after_loss', '?')} 只扫描，命中 {len(hits)} 只")

    if not hits:
        return ["- **全市场选股**：今日无标的命中突破/回踩条件"], "东财日K线"

    lines = []
    for h in hits:
        detail = ("当日放量突破" if h["signal"] == "突破"
                  else "突破后第 %s 天回踩" % h["days"])
        lines.append(
            f"- **选股·{h['signal']}** {h['name']}（{h['code'].upper()}）"
            f"现价 **{h['price']:.2f}**，突破位 {h['level']:.2f}，{detail}"
        )
    return lines, "东财日K线"


# SECTION: main
def main():
    now = datetime.now(CST)
    log(f"===== 运行时间 {now:%Y-%m-%d %H:%M:%S} (UTC+8) =====")

    rules = load_rules(RULES_RAW)
    if not rules:
        log("监控规则为空或解析失败，没有可监控的标的，退出")
        return 0

    ok, why = session_state(now)
    if not ok:
        if not FORCE_RUN:
            log(f"{why}，本次跳过（设 FORCE_RUN=1 可强制执行）")
            return 0
        log(f"{why}，但 FORCE_RUN=1，继续执行")
    else:
        log(f"当前处于{why}")

    codes = [r["code"] for r in rules]
    prices, source = fetch_prices(codes)
    if not prices:
        log("两个行情源都没拿到数据，本次跳过")
        return 1
    log(f"行情源：{source}，成功获取 {len(prices)}/{len(codes)} 只")

    state = load_state()
    fired = state["fired"]
    fired_before = dict(fired)  # 快照：推送失败时回滚，保证下一轮能重试
    hits = []

    for r in rules:
        price = prices.get(r["code"])
        if price is None:
            log(f"{r['name']}({r['code']})：无行情数据，跳过")
            continue
        log(f"{r['name']}({r['code']})：现价 {price}")

        for direction, limit, verb in (("high", r["high"], "突破上限"),
                                       ("low", r["low"], "跌破下限")):
            if limit is None:
                continue
            triggered = price >= limit if direction == "high" else price <= limit
            if not triggered:
                continue
            key = f"{r['code']}|{direction}|{limit}"
            if key in fired:
                log(f"  -> {verb} {limit}（今日 {fired[key]} 已提醒，跳过）")
                continue
            fired[key] = f"{now:%H:%M:%S}"
            log(f"  -> 触发：{verb} {limit}")
            hits.append(
                f"- **{r['name']}**（{r['code'].upper()}）"
                f"{verb} **{limit}**，现价 **{price}**"
            )

    # 分时买卖指标信号（与价格阈值并行；异常不能影响价格监控这条主线）
    pending_cursors = {}
    sig_source = ""
    try:
        sig_hits, pending_cursors, sig_source = check_tdx_signals(
            rules, state, now)
        hits.extend(sig_hits)
    except Exception as e:
        log(f"分时信号检查异常（价格阈值不受影响）：{type(e).__name__}: {e}")
        pending_cursors = {}
        state["fired"] = fired_before  # 避免留下「已标记却没推送」的半个状态

    # 全市场选股（仅 14:30 那轮；结果并入同一条钉钉消息）
    picker_source = ""
    try:
        picker_lines, picker_source = run_picker(now)
        hits.extend(picker_lines)
    except Exception as e:
        log(f"选股异常（不影响其它信号）：{type(e).__name__}: {e}")

    if not hits:
        log("本轮无触发条件")
        state["sig_cursor"].update(pending_cursors)
        save_state(state)
        return 0

    # 多条触发合并成一条消息发送：既省钉钉每月额度，也避开 20 条/分钟限流
    src_label = source + (f"＋{sig_source}" if sig_source else "")
    if picker_source:
        src_label += f"＋{picker_source}"
    text = (f"### {KEYWORD}\n\n"
            + "\n".join(hits)
            + f"\n\n> 数据源：{src_label}｜{now:%Y-%m-%d %H:%M:%S} (UTC+8)")

    if send_dingtalk(KEYWORD, text):
        log(f"推送成功，共 {len(hits)} 条告警")
        state["sig_cursor"].update(pending_cursors)
        save_state(state)
    else:
        # 推送失败：回滚本轮新增的触发记录与游标，下一轮会重试，避免漏报
        state["fired"] = fired_before
        save_state(state)
        if pending_cursors:
            log("分时信号游标保持不动，下一轮将重新检查并重推")
        if not WEBHOOK:
            log("未配置 Webhook，已回滚触发状态（配置后下一轮会重新提醒）")
        else:
            log("推送失败，已回滚触发状态，下一轮将重试")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
