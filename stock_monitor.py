#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
宙邦转债监控 -> 钉钉机器人推送
================================
运行形态：单次执行（跑一遍就退出），由 GitHub Actions 定时触发
依赖：仅 Python 3 标准库，无需 pip install，省 Actions 运行时长

监控多路信号：分时买卖信号合并发一条钉钉（最高优先级、最先推送），
其余提醒仍合并成一条消息推送：
  1) 价格阈值：仅对 STOCK_RULES 里填了上限/下限的标的生效；当前 5 只股票
     价格阈值均留空，只盯分时信号（宙邦转债已于 2026-11-27 移除）。
  2) 分时买卖提示指标：tdx_signal.py 复现通达信 1 分钟周期副图公式，
     逐根回放 320 根跨日 1 分钟 K 线，检测 ★买 / 下单买入 / 准备买入 /
     低吸买点 / ★卖 / 下单卖出 / 准备卖出 / 高抛卖点，共 8 类信号。
     另叠加 2 类升级信号：买点+五重过滤（含底背离子档，detail 标注）→「黄金买点」；
     卖点+出货放量（镜像出货 VAR7 >= 本轮峰值×40%）→「超强卖点」。
     升级信号替换该分钟的普通信号，避免重复推送。
     云端每 5 分钟被唤醒时补算「自上次运行以来新增的分钟」，不漏信号，
     代价是最多约 5 分钟延迟；详见 tdx_signal.py 与 部署说明.md。

价格规则写在下面的 DEFAULT_RULES 里；如果配置了 STOCK_RULES，则以它为准。

所有敏感配置从环境变量读取（在 GitHub 仓库 Settings -> Secrets and variables
-> Actions 里配置），代码里不出现任何密钥：

  DINGTALK_WEBHOOK   必填  钉钉机器人 Webhook 完整地址
  DINGTALK_SECRET    选填  机器人「加签」密钥（SEC 开头）；用关键词模式则留空
  DINGTALK_TITLE     选填  钉钉消息标题（界面显示），默认「重要提醒」
  DINGTALK_KEYWORD   选填  机器人安全校验关键词，默认「股价预警」；正文会隐藏携带，
                           界面上看不到，仅用于避免 310000 拒收
  STOCK_RULES        选填  监控规则，JSON 或多行文本，格式见 load_rules()；
                           留空时使用 DEFAULT_RULES 的默认规则
  SIGNAL_ENABLED     选填  设为 0 时关闭分时指标信号（价格阈值仍照常监控）
  SIGNAL_SOLO_PUSH   选填  默认 1：分时买/卖信号走最高优先级通道、先于其它提醒推送；
                           设 0 恢复全部合并成一条
  SIGNAL_SOLO_MERGE  选填  默认 1：本轮所有最高优先级买卖信号合并成一条钉钉；
                           设 0 恢复逐条单独发（旧行为）
  NORMAL_SIGNAL_SOLO 选填  默认 1：普通买卖点（普通买+跌破阻力线普通卖）合并成一条独立钉钉，
                           不和板块/人气/概念混推；设 0 回退旧行为
  REPORT_RUN        由定时触发传入 daily/weekly/monthly：收盘后生成当日/本周/本月买卖信号总结；
                           留空=常规监控（默认）。REPORT_FORCE=1 无视窗口强制生成（测试用）
  SIGNAL_CODES       选填  只对这些代码算分时信号，逗号分隔；留空=全部标的
  REALTIME_PRICE_FIX 选填  设为 0 关闭实时价修正（默认开启）：当前分钟用实时快照价
                           覆盖收盘价算指标，贴近通达信分时图；只改当前根、历史不动
  PICKER_ENABLED     选填  设为 1 开启 14:30 全市场选股（默认关闭）；
                           只在 14:28-14:33 窗口内执行，其它轮次不跑
  PICKER_TIME        选填  选股触发时刻（北京时间 HH:MM），默认 14:30
  PICKER_FORCE       选填  设为 1 时无视时间窗口立即选股（仅调试用）
  AUCTION_ENABLED    选填  设为 0 关闭集合竞价选股（默认开启）
  AUCTION_TIME       选填  竞价快照抓取时刻（北京时间 HH:MM），默认 09:25（9:25 撮合出开盘价，抢先提醒）
  AUCTION_FORCE      选填  设为 1 时无视时间窗口立即抓竞价快照（仅调试用）
  AUCTION_RISE_MIN   选填  竞价高开下限%，默认 2；AUCTION_RISE_MAX 上限%，默认 7
  AUCTION_VOL_RATIO_MIN 选填 竞价量比下限，默认 1.5
  AUCTION_AMOUNT_MIN 选填  竞价成交额下限（万元），默认 1000
  AUCTION_TOP_N      选填  竞价选股最多推送只数，默认 5
  LEVEL_ENABLED      选填  设为 0 关闭 14:45 压力支撑位计算（默认开启）；
                           只在 LEVEL_TIME 附近 ±3 分钟窗口内执行
  LEVEL_TIME         选填  压力支撑计算时刻，默认 14:45
  LEVEL_FORCE        选填  设为 1 时无视时间窗口立即计算（仅调试用）
  LEVEL_LOOKBACK     选填  压力支撑回看交易日数，默认 20（近20日最高/最低价）
  LEVEL_RECENT_BARS  选填  额外把最近 N 日的当日高/低点也当候选，默认 5；设 0 = 只认确认摆动点
                           原因：最后两根日K永远无法成为「左右各2根确认」的摆动点，
                           快速拉升时会让支撑停在半个月前（海立 16.72 却取 15.35）
  LEVEL_ALERT        选填  设为 1 恢复压力支撑的两类钉钉提醒（默认 0 = 只后台计算）：
                           ① 14:45 算完后的「压力支撑位」汇总提醒
                           ② 盘中突破动态压力/跌破动态支撑的「突破上限/跌破下限」提醒
                           设 0 时照常算、照常写入 state、照常打印日志，只是不推钉钉
  LEVEL_SHOW_IN_SIGNAL 选填 设为 0 后，分时买/卖信号里也不再带压力/支撑（默认 1 = 保留）
  AUTO_ADD_DAYS      选填  选股连续入选多少日后自动加入监控，默认 3；设 0 关闭
  AUTO_ADD_MAX       选填  自动加入监控的标的上限，默认 5；满了替换最早加入的，
                           手动配置的标的不参与替换；设 0 不限
  AUTO_ADD_ENABLED   选填  设为 1 开启自动加入监控，默认关闭（2026-12-02 起）
  HOT_ENABLED        选填  设为 0 关闭同花顺热榜监控，默认开启
  HOT_TOP_N          选填  热榜前 N 名算「新面孔」，默认 10
  HOT_TYPE           选填  热榜类型 hour(小时榜)/day(日榜)，默认 hour
  MARKET_SENTIMENT_ENABLED 选填 设为 0 关闭市场情绪监控（默认开启）
  SENTIMENT_INDEX_CODES 选填 监控的指数代码，默认 sh000001,sz399001,sz399006,sh000688
  SENTIMENT_INDEX_WARN/RED 选填 指数当日跌幅黄/红灯阈值%，默认 -2.0 / -3.0
  SENTIMENT_FAST_DROP 选填 5 分钟急跌阈值%，默认 -0.8
  SENTIMENT_UP_WARN/RED 选填 上涨家数黄灯/冰点阈值，默认 1500 / 800
  SENTIMENT_RATIO_WARN/RED 选填 涨跌家数比黄灯/冰点阈值，默认 0.5 / 0.25
  SENTIMENT_LIMIT_DOWN_WARN/RED 选填 跌停家数黄/红灯阈值，默认 20 / 50
  SENTIMENT_BREADTH_TTL 选填 全市场宽度缓存分钟数，默认 10（东财 60 页并发较重）
  SENTIMENT_ALERT_MINUTES 选填 情绪检查间隔分钟，默认 5（每轮）
  MOVE_ENABLED       选填  设为 0 关闭「个股5分钟急涨急跌」（默认开启，只对监控标的）
  MOVE_PCT           选填  5分钟涨跌触发阈值%，默认 2.0（绝对值）
  MOVE_LOOKBACK      选填  急涨急跌回看分钟数，默认 5
  VOLUME_ENABLED     选填  设为 0 关闭「个股放量异动」（默认开启，只对监控标的）
  VOL_RATIO_MIN      选填  放量触发的量比下限，默认 2.5（来自腾讯行情快照，零新增请求）
  VOL_LOW_POS/VOL_HIGH_POS 选填 当日价格分位低/高位分界，默认 0.3 / 0.7
                           低位放量标红（关注吸筹）、高位放量标绿（警惕出货）
  MOVE_FORCE         选填  设为 1 时忽略当天去重立即检查（仅调试用）
  CONCEPT_ENABLED    选填  设为 0 关闭「题材概念板块轮动」（默认开启）；
                           行业板块照常运行，两套独立快照、互不影响
  CONCEPT_FORCE      选填  设为 1 强制推一次概念前三（仅调试用）
  STATE_FILE         选填  去重状态文件路径，默认 state.json
  FORCE_RUN          选填  设为 1 时忽略交易时段判断（本地调试用）

压力支撑位与自动加监控（2026-11-27 新增）：
  每天 LEVEL_TIME（默认14:45）用自适应窗口算每只标的的压力/支撑：从近 20 个交易日
  起逐级缩短到 15、10 日（最低 10 日），某方向阈值离现价偏差超过 LEVEL_DEVIATION_MAX%
  （默认10%，够不着=没意义）就缩短窗口重算，压力/支撑各自独立选窗口。写入 state 作为
  当日动态上下限（价格检查优先用它，无则沿用静态阈值）。
  每天选股结果记入 state，某只票连续 AUTO_ADD_DAYS 日入选后自动加入
  监控队列（只盯分时信号，不设静态阈值），压力支撑到位后下次算阈值时会自动带上它。
  自动加入最多 AUTO_ADD_MAX 只（默认5），满了替换最早加入的；手动配置的标的不被替换。
  这些数据都存在 state.json 里靠 Actions cache 跨轮跨日保留，无需改云端 Secret。

同花顺热榜监控（2026-11-29 新增）：
  每轮抓取同花顺热榜前 HOT_TOP_N 名（默认10），某只票「首次进入前N」时推钉钉提醒，
  同一只票当天只提醒一次（靠 state 里的 hot_seen 按日去重）。
  「首次进入」判定：本轮在前N 且 上一轮记录里不在前N → 算新冲进；首次运行会把当前
  前N 记为基线、不提醒（避免一上来刷屏）。热点切换时能实时看到新冒头的票。
  异常吞掉不影响价格/分时主线；HOT_ENABLED=0 可关闭。

东方财富人气榜飙升（2026-12-29 新增）：
  抓东财人气榜前 EM_HOT_RANK_POOL 名（默认100），与上一轮 state["em_hot_rank_prev"]
  比较名次，上升 ≥ EM_HOT_RANK_MIN_JUMP（默认5）位且未当天提醒过的，取前
  EM_HOT_RANK_TOP（默认3）只推「东财人气飙升」；首轮/跨日首轮只建基线。
  名称与涨幅用腾讯行情批量补齐；与同花顺热榜共用 AUX_ALERT_MINUTES 降频，
  但快照、去重键互相独立。EM_HOT_ENABLED=0 可单独关闭。

开盘啦题材强度与市场情绪（2026-12-29 新增）：
  走开盘啦公开移动端接口（无需账号密码/登录态），抓题材强度榜前 KPL_THEME_POOL
  名与首页涨停/连板/情绪指标：首轮发一次概览；之后题材强度前三变化、排名跃升
  ≥ KPL_RANK_JUMP、涨停家数或最高连板明显变化、情绪指标跨过热/冰点阈值时提醒。
  与同花顺/东财人气榜独立快照与去重，每 KPL_ALERT_MINUTES 分钟检查一次；
  KPL_ENABLED=0 可单独关闭。账号密码登录无法拿到个股版「最强风口/题材库」，
  详见部署说明.md。

市场情绪监控（2026-12-05 新增，默认开启）：
  指数急跌 + 市场宽度双确认，避免只看指数被权重股误导（如 2024-02-05 上证仅跌
  1.02%，但两市 1300 家跌停）。指数用腾讯行情（与个股行情同源、零新增请求），
  宽度用东财全市场列表统计上涨/下跌/涨跌停家数（TTL 缓存 10 分钟，减轻限流）。
  黄灯：任一指数跌超 SENTIMENT_INDEX_WARN 或 5 分钟急跌或宽度转弱；
  红灯：指数跌超 SENTIMENT_INDEX_RED 且宽度同步恶化，或宽度本身进入极端冰点。
  同一级别当天只推一次，升级（黄→红）可再推一次，不刷屏。
  阈值来自公开复盘框架的经验值、非官方标准，均可按自己判断用 Secret 覆盖。
"""

import base64
import concurrent.futures
import hashlib
import hmac
import json
import os
import re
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
# 显示标题与安全关键词分离：群消息标题显示 DINGTITLE（默认「重要提醒」）；
# KEYWORD 仍保留「股价预警」，只在正文里以 HTML 注释携带，满足钉钉机器人
# 自定义关键词校验（旧机器人安全设置不用改），用户界面不会看到这个词。
DINGTITLE = env("DINGTALK_TITLE", "重要提醒")
KEYWORD = env("DINGTALK_KEYWORD", "股价预警")

# 默认监控规则（兜底用）：26 只股票，价格阈值留空=只盯分时买卖信号。
# 宙邦转债已于 2026-11-27 从监控中移除；南大光电于 2026-11-30 加入；
# 博迁新材/长电科技/有研新材/中国稀土于 2026-12-01 加入；
# 亨通光电/风华高科/科创半导体设备ETF/海立股份/株冶集团于 2026-12-08 同步进兜底清单；
# 星宸科技(301536)/昊华科技(600378)/富乐德(301297)于 2026-12-08 新增（云端 STOCK_RULES 已同步）；
# 新莱应材(300260)于 2026-12-10 新增；太辰光(300570)/长白山(603099)于 2026-12-10 新增；
# 中国长城(000066)于 2026-12-10 新增；申菱环境(301018)于 2026-12-11 新增；
# 五洲新春(603667)于 2026-12-14 新增（移远通信603236于 2026-12-20 移除）；
# 双环传动(002472)于 2026-12-15 新增；厦门钨业(600549)于 2026-12-21 新增；
# 瑞芯微(603893)于 2026-12-21 新增（生益科技600183/星宸科技301536 于 2026-12-21 移除）。
# 2026-12-23：移除沪电股份002463/太辰光300570/厦门钨业600549；新增半导体设备ETF华夏562590/皇台酒业000995/北方稀土600111。
# 2026-12-23：移除五洲新春603667/创业板算力ETF南方158063（当前 8 只）。
# 2026-12-24：移除德福科技301511/北方稀土600111；新增机器人ETF景顺159559（当前 7 只）。
# 2026-12-25：移除瑞芯微603893；新增奥普光电002338/彤程新材603650（当前 8 只）。
# 2026-12-25：移除皇台酒业000995（当前 7 只）。
# 2026-12-25：移除万向钱潮000559；新增英洛华000795（当前 7 只）。
# 2026-12-28：新增启明星辰002439/深信服300454（当前 9 只）。
# 2026-12-29：移除机器人ETF景顺159559/彤程新材603650（当前 7 只）。
# 2026-12-30：移除双环传动002472/奥普光电002338；新增新宙邦300037/当升科技300073（当前 7 只）。
# 想改价位或加标的，优先在 GitHub Secrets 里覆盖 STOCK_RULES，不必改代码
DEFAULT_RULES = "\n".join([
    "sz000636,风华高科,,",
    "sh562590,半导体设备ETF华夏,,",
    "sz002439,启明星辰,,",
    "sz300454,深信服,,",
    "sz300037,新宙邦,,",
    "sz300073,当升科技,,",
    "sh600392,盛和资源,,",
])
# 监控清单文件（2026-12-16 新增）：手机上用 GitHub App 编辑仓库内 watchlist.txt
# 加/删一行即可增删监控标的，保存后下一次定时轮次自动生效，无需改代码或 Secret。
# 优先级：watchlist.txt（有效行≥1）> Secret STOCK_RULES > 内置 DEFAULT_RULES。
# 设 WATCHLIST_ENABLED=0 可完全回退到 Secret；设 WATCHLIST_FILE 可换文件名。
WATCHLIST_ENABLED = env("WATCHLIST_ENABLED", "1") != "0"
WATCHLIST_FILE = env("WATCHLIST_FILE", "watchlist.txt")


def _read_watchlist(path):
    """读仓库内清单文件，返回原文；文件不存在/为空/全是注释则 None（触发兜底）。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read().strip()
    except OSError:
        return None
    if not raw:
        return None
    valid = [ln for ln in raw.splitlines()
             if ln.strip() and not ln.strip().startswith("#")]
    return raw if valid else None


_WATCHLIST_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), WATCHLIST_FILE)
_WATCHLIST_RAW = _read_watchlist(_WATCHLIST_PATH) if WATCHLIST_ENABLED else None
RULES_SOURCE = f"文件 {WATCHLIST_FILE}" if _WATCHLIST_RAW else "Secret STOCK_RULES / 内置默认"
RULES_RAW = _WATCHLIST_RAW if _WATCHLIST_RAW else env("STOCK_RULES", DEFAULT_RULES)

STATE_FILE = env("STATE_FILE", "state.json")
FORCE_RUN = env("FORCE_RUN") == "1"

# 全市场选股（日线突破+回踩）：默认关闭，仅在 14:30 那轮执行
PICKER_ENABLED = env("PICKER_ENABLED") == "1"
PICKER_TIME = env("PICKER_TIME", "14:30")
PICKER_FORCE = env("PICKER_FORCE") == "1"

# 集合竞价选股：默认开启，仅在 AUCTION_TIME 附近 ±3 分钟那轮执行（每天一次）
AUCTION_ENABLED = env("AUCTION_ENABLED", "1") != "0"
AUCTION_TIME = env("AUCTION_TIME", "09:25")
AUCTION_FORCE = env("AUCTION_FORCE") == "1"

# 压力/支撑位计算：默认开启，仅在 14:45 那轮执行（显式设 0 才关闭）
LEVEL_ENABLED = env("LEVEL_ENABLED", "1") != "0"
LEVEL_TIME = env("LEVEL_TIME", "14:45")
LEVEL_FORCE = env("LEVEL_FORCE") == "1"
# 压力/支撑只后台计算、不发钉钉（2026-12-05 起默认）：算完写 state、打印日志，
# 但①不推「压力支撑位」汇总消息 ②盘中突破/跌破动态阈值也不推提醒。
# 想恢复原来的两类提醒，把 LEVEL_ALERT 设成 1 即可，代码不用改。
LEVEL_ALERT = env("LEVEL_ALERT", "0") == "1"
# 分时买/卖信号里是否继续显示压力/支撑（默认显示；设 0 完全不出现在钉钉里）
LEVEL_SHOW_IN_SIGNAL = env("LEVEL_SHOW_IN_SIGNAL", "1") != "0"
# 阻力线逼近提醒（2026-12-15 新增）：被@标的冲高逼近「普通卖点那条分时阻力线
# （上轨 L1+P1*0.875）」、但未触发正式卖出信号时，补一条【阻力预警·留意S点】
# 并入最高优先级 BS 提醒，避免像长白山 12-14 那样冲高到阻力线却没出卖点、
# 错过减仓时机。注意参照的是分时阻力线（与普通卖点同源），不是日线压力位。
# 仅对 MENTION_STOCKS 生效。
# RESIST_NEAR_ALERT=0 可整体关闭；RESIST_NEAR_PCT=接近阈值百分比（默认1%即差1%内提醒）。
RESIST_NEAR_ALERT = env("RESIST_NEAR_ALERT", "1") != "0"


def _env_int(name, default):
    """读取整数型环境变量，非法值回退默认值"""
    try:
        return int(float(env(name, str(default))))
    except (ValueError, TypeError):
        return default


def _env_float(name, default):
    """读取浮点型环境变量，非法值回退默认值"""
    try:
        return float(env(name, str(default)))
    except (ValueError, TypeError):
        return default


RESIST_NEAR_PCT = _env_float("RESIST_NEAR_PCT", 1.0)


# 压力支撑位（角色互换算法）：扫描 max(LEVEL_LOOKBACK*3, 60) 日的摆动高低点，
# 按现价判定角色——高点被突破转为支撑、低点被跌破转为压力，再取离现价最近的一档。
# LEVEL_DEVIATION_MAX 兼作创新高/新低时的上下外推幅度（现价 ± 该百分比）。
LEVEL_LOOKBACK = _env_int("LEVEL_LOOKBACK", 20)
# 近 N 日未确认高/低点也纳入候选（默认5）：摆动点要左右各2根确认，最后两根永远当不了，
# 快速拉升时支持位会滞后半个月（海立 600619 现价16.72、支撑却停在11/24的15.35）。
LEVEL_RECENT_BARS = _env_int("LEVEL_RECENT_BARS", 5)
LEVEL_MIN_LOOKBACK = 10
LEVEL_DEVIATION_MAX = _env_int("LEVEL_DEVIATION_MAX", 10)


def _level_windows():
    """候选窗口降序去重，最低 LEVEL_MIN_LOOKBACK，如 20→15→10"""
    candidates = {LEVEL_LOOKBACK, 15, LEVEL_MIN_LOOKBACK}
    return sorted((w for w in candidates if w >= LEVEL_MIN_LOOKBACK), reverse=True)

# 选股连续入选自动加入监控
AUTO_ADD_ENABLED = env("AUTO_ADD_ENABLED", "0") == "1"   # 默认关闭（2026-12-02 起，按需设 1 开启）
AUTO_ADD_DAYS = _env_int("AUTO_ADD_DAYS", 3)
AUTO_ADD_MAX = _env_int("AUTO_ADD_MAX", 5)   # 自动加入的标的上限，0=不限；满了替换最早加入的（手动配置的不动）

# 同花顺热榜监控：前 N 名出现新面孔时提醒
HOT_ENABLED = env("HOT_ENABLED", "1") != "0"
HOT_TOP_N = _env_int("HOT_TOP_N", 10)
HOT_TYPE = env("HOT_TYPE", "hour")   # hour=小时榜 / day=日榜
# 人气排名跃升：在热榜前 HOT_RANK_POOL 名里比较排名，提醒上升最多的几只
HOT_RANK_POOL = _env_int("HOT_RANK_POOL", 50)
HOT_RANK_TOP = _env_int("HOT_RANK_TOP", 3)
HOT_RANK_MIN_JUMP = _env_int("HOT_RANK_MIN_JUMP", 5)
# 东方财富人气榜飙升提醒（2026-12-29 新增）：与同花顺热榜独立快照/去重，共用 AUX_ALERT_MINUTES 降频
EM_HOT_ENABLED = env("EM_HOT_ENABLED", "1") != "0"
EM_HOT_RANK_POOL = _env_int("EM_HOT_RANK_POOL", 100)     # 东财人气榜一次抓前100
EM_HOT_RANK_TOP = _env_int("EM_HOT_RANK_TOP", 3)
EM_HOT_RANK_MIN_JUMP = _env_int("EM_HOT_RANK_MIN_JUMP", 5)

# 开盘啦题材强度 + 市场情绪（2026-12-29 新增，公开接口无需登录）
KPL_ENABLED = env("KPL_ENABLED", "1") != "0"
KPL_FORCE = env("KPL_FORCE") == "1"          # 强制跑一次（测试用）
KPL_ALERT_MINUTES = _env_int("KPL_ALERT_MINUTES", 15)
KPL_THEME_POOL = _env_int("KPL_THEME_POOL", 30)   # 只比较强度榜前30，过滤尾部噪声
KPL_THEME_TOP = _env_int("KPL_THEME_TOP", 3)      # 强度榜前三
KPL_NEW_RANK = _env_int("KPL_NEW_RANK", 8)        # 新进强度榜前8算跃升
KPL_RANK_JUMP = _env_int("KPL_RANK_JUMP", 8)      # 排名上升>=8位
KPL_JUMP_TOP = _env_int("KPL_JUMP_TOP", 2)        # 每轮最多展示跃升题材数
KPL_ZT_JUMP = _env_int("KPL_ZT_JUMP", 15)         # 涨停家数环比变化>=15家
KPL_LB_JUMP = _env_int("KPL_LB_JUMP", 2)          # 最高连板提升>=2板
KPL_FIRST_BRIEF = env("KPL_FIRST_BRIEF", "1") != "0"  # 首轮播报一次强度前三+情绪概览
KPL_LEADER_ENABLED = env("KPL_LEADER_ENABLED", "1") != "0"  # 题材附带领涨股推荐
KPL_LEADER_SHOW_N = _env_int("KPL_LEADER_SHOW_N", 3)        # 默认3只，对齐已有领涨格式

# 盘后/事件类提醒（2026-12-30 上线，全部基于东财公开接口）
#   1) 监控股上龙虎榜（含净买额与上榜理由）
#   2) 监控股公告 / 业绩预告 / 限售解禁
#   3) 涨停/炸板摘要，每天两次（默认 11:30、14:45）
LHB_ENABLED = env("LHB_ENABLED", "1") != "0"
ANN_ENABLED = env("ANN_ENABLED", "1") != "0"
ZT_SUMMARY_ENABLED = env("ZT_SUMMARY_ENABLED", "1") != "0"
ZT_SUMMARY_TIMES = env("ZT_SUMMARY_TIMES", "11:30,14:45")
ZT_SUMMARY_WINDOW = _env_int("ZT_SUMMARY_WINDOW", 15)   # 到点后多少分钟内命中首轮
ZT_SUMMARY_THEMES = _env_int("ZT_SUMMARY_THEMES", 3)    # 摘要里统计的热门涨停题材数
EVENT_ALERT_MINUTES = _env_int("EVENT_ALERT_MINUTES", 15)
ANN_LOOKBACK_DAYS = _env_int("ANN_LOOKBACK_DAYS", 2)    # 公告/业绩预告回看天数
LIFT_AHEAD_DAYS = _env_int("LIFT_AHEAD_DAYS", 7)        # 解禁提前提醒天数
ANN_MAX_LINES = _env_int("ANN_MAX_LINES", 5)            # 每轮公告最多展示条数
POST_CLOSE = env("POST_CLOSE") == "1"                   # 盘后单跑分支（cron 17:45）
EVENT_FORCE = env("EVENT_FORCE") == "1"                 # 手动强制检查事件类提醒
ZT_SUMMARY_FORCE = env("ZT_SUMMARY_FORCE") == "1"       # 手动强制演示一次 11:30 涨停摘要

# 板块轮动监控（复现通达信 .401 板块轮动的核心：板块涨幅排名 + 排名变化）
# 数据源用东方财富板块行情（免费、无需密钥），industry=行业板块 / concept=概念板块
SECTOR_ENABLED = env("SECTOR_ENABLED", "1") != "0"
SECTOR_TYPE = env("SECTOR_TYPE", "industry")   # industry / concept
SECTOR_TOP_N = _env_int("SECTOR_TOP_N", 3)     # 涨幅榜前三板块
SECTOR_POOL = _env_int("SECTOR_POOL", 100)     # 只比较前 N 名，避免榜单尾部噪声
SECTOR_JUMP = _env_int("SECTOR_JUMP", 20)      # 排名上升达到多少名算「快速上升」
SECTOR_LEADER_N = _env_int("SECTOR_LEADER_N", 5)  # 板块打分取数只数（候选池），默认5
# ── 2026-12-08 消息精简（降噪，突出买卖提示）────────────────────────
# 背景：一天 50 轮里板块跃升独占 132 条（占一半），把分时买卖提醒淹没。
# 三处收紧 + 一处尾注精简，买卖信号本身已单独最高优先级推送、不受影响。
# 想恢复旧行为：SECTOR_JUMP_TOP=3 / SECTOR_NEW_RANK=50 /
#               SECTOR_LEADER_SHOW_N=5 / SECTOR_LEADER_BRIEF=0 / SRC_LABEL_MAX=99
SECTOR_JUMP_TOP = _env_int("SECTOR_JUMP_TOP", 2)     # 每轮跃升最多展示条数（原3）
SECTOR_NEW_RANK = _env_int("SECTOR_NEW_RANK", 20)    # 「新进榜单」判定：进前N名才算（原前50）
SECTOR_LEADER_SHOW_N = _env_int("SECTOR_LEADER_SHOW_N", 3)  # 板块消息展示领涨股只数（原5）
SECTOR_LEADER_BRIEF = env("SECTOR_LEADER_BRIEF", "1") != "0"  # 板块消息去评分/标签，只留名称+现价+涨幅
SRC_LABEL_MAX = _env_int("SRC_LABEL_MAX", 3)         # 合并消息数据源尾注最多显示几个源（其余用「等」）
# 选股口径：score=四因子综合打分（默认）；pct=旧版只按当日涨幅排名
SECTOR_LEADER_MODE = env("SECTOR_LEADER_MODE", "score")
SECTOR_FORCE = env("SECTOR_FORCE") == "1"      # 强制推送一次前三（测试用）
# 板块轮动检查间隔（分钟）：默认 15 = 每 15 分钟检查（cron 每 5 分钟一轮，隔两轮检查）。
# 行业板块与题材概念共用此开关；设 5 = 每轮检查、10 = 隔轮检查；同一板块当天仍只提醒一次不会刷屏。
SECTOR_ALERT_MINUTES = _env_int("SECTOR_ALERT_MINUTES", 15)
# 题材概念板块轮动：与行业板块并行的第二套（数据源 m:90+t:3），默认开启。
# 两套各自独立快照/去重，设 CONCEPT_ENABLED=0 只关概念、行业不受影响。
CONCEPT_ENABLED = env("CONCEPT_ENABLED", "1") != "0"
CONCEPT_FORCE = env("CONCEPT_FORCE") == "1"      # 强制推一次概念前三（测试用）

# 热榜人气降频：默认每 15 分钟检查一次（2026-12-10 由 5→10→15）。
# cron 仍每 5 分钟触发，热榜每 15 分钟运行；价格阈值、分时信号不受影响。
# 设 5 或 0 = 恢复每轮检查，设 10 = 隔轮检查。
AUX_ALERT_MINUTES = _env_int("AUX_ALERT_MINUTES", 15)

# 14:45「强烈推荐」：把当天三类跃升（人气跃升 / 板块跃升 / 概念跃升）点名的个股
# 累积进 state["strong_pool"]，到点按涨幅挑前 N 只独立推一条，标题固定「强烈推荐」。
# 候选池跨日作废、当天只推一次；池子不足时现场抓三类榜单头部补足（兼容上线首日）。
# STRONG_PICK_FORCE=1 由 workflow_dispatch 强制跑一次（当天演示/测试用）。
# 2026-12-20 起默认关闭（用户要求移除每日强烈推荐）；设 1 可随时恢复。
STRONG_PICK_ENABLED = env("STRONG_PICK_ENABLED", "0") != "0"
STRONG_PICK_TIME = env("STRONG_PICK_TIME", "14:45")
STRONG_PICK_N = _env_int("STRONG_PICK_N", 5) or 5
STRONG_PICK_LATEST_MIN = _env_int("STRONG_PICK_LATEST_MIN", 30)  # 14:45 后最晚补推窗口（分钟）
STRONG_PICK_FORCE = env("STRONG_PICK_FORCE") == "1"

# W-C 周线选股（周线回踩再启 + 盈利成长过滤，回测超额500 +1.77%/t2.50）：
# 每天收盘后跑一次（默认 15:30 之后的那一轮），运行时抓全市场财报+日K，
# 命中 W-C 且 profit 档的票按净利同比取前 N；靠 state 按 (code,信号日) 去重，
# 只推新信号，同一波不重复。信号稀疏，0 只时静默不推。
WC_PICK_ENABLED = env("WC_PICK_ENABLED", "1") != "0"
WC_PICK_TIME = env("WC_PICK_TIME", "14:45")
WC_PICK_TOP_N = _env_int("WC_PICK_TOP_N", 5) or 5
WC_MAX_WEEKS = _env_int("WC_MAX_WEEKS", 2) or 2  # 接受最近N周内的W-C信号
WC_FUND_POOL = _env_int("WC_FUND_POOL", 300) or 300  # 按净利预筛前N只拉K（控抓取量/防限流）
WC_PICK_FORCE = env("WC_PICK_FORCE") == "1"       # workflow_dispatch 强制推一次


def _interval_due(state, key, minutes, now, force=False):
    """按「距上次实际检查是否满 minutes 分钟」判断是否到期。

    不用 now.minute % N == 0：cron 每 5 分钟调度一次，但 Actions 冷启动有 1~2 分钟延迟，
    实际运行的分钟恒为 5k+1 / 5k+2，对 15 取模永远不为 0，会导致降频消息永久不执行。
    改用 state 记录上次执行时刻，按真实经过时间判断，延迟多少都不漏。
    """
    if force or minutes <= 5:
        return True
    stamp = state.setdefault("last_check", {}).get(key)
    if not isinstance(stamp, (int, float)):
        return True
    try:
        cur = now if now.tzinfo else now.replace(tzinfo=CST)
        return (cur - datetime.fromtimestamp(stamp, CST)).total_seconds() >= minutes * 60
    except Exception:
        return True


def _env_float(name, default):
    """读取浮点型环境变量，非法值回退默认值（GitHub 未配 Secret 注入空串）"""
    try:
        return float(env(name, str(default)))
    except (ValueError, TypeError):
        return default


# ── 市场情绪监控（2026-12-05 新增）──────────────────────────────
# 指数急跌 + 市场宽度双确认，分黄灯/红灯两级，避免单一指标误报。
# 默认开启，设 MARKET_SENTIMENT_ENABLED=0 关闭；所有阈值都能用 Secret 覆盖。
MARKET_SENTIMENT_ENABLED = env("MARKET_SENTIMENT_ENABLED", "1") != "0"
MARKET_SENTIMENT_FORCE = env("MARKET_SENTIMENT_FORCE") == "1"
# 监控的指数（腾讯行情一次请求批量拿涨跌幅，和现有行情同源）
SENTIMENT_INDEX_CODES = env("SENTIMENT_INDEX_CODES", "sh000001,sz399001,sz399006,sh000688")
# 当日跌幅阈值（负数）：任一指数达到即算该级触发
SENTIMENT_INDEX_WARN = _env_float("SENTIMENT_INDEX_WARN", -2.0)
SENTIMENT_INDEX_RED = _env_float("SENTIMENT_INDEX_RED", -3.0)
# 5 分钟急跌阈值：与上一轮相比指数跌幅达到该值（负数）
SENTIMENT_FAST_DROP = _env_float("SENTIMENT_FAST_DROP", -0.8)
# 市场宽度：上涨家数 / 涨跌家数比（上涨÷下跌）的黄灯、冰点阈值
SENTIMENT_UP_WARN = _env_int("SENTIMENT_UP_WARN", 1500)
SENTIMENT_UP_RED = _env_int("SENTIMENT_UP_RED", 800)
SENTIMENT_RATIO_WARN = _env_float("SENTIMENT_RATIO_WARN", 0.5)
SENTIMENT_RATIO_RED = _env_float("SENTIMENT_RATIO_RED", 0.25)
# 跌停家数：>20 恐慌扩散、>50 恐慌（公开复盘框架经验值，非官方标准）
SENTIMENT_LIMIT_DOWN_WARN = _env_int("SENTIMENT_LIMIT_DOWN_WARN", 20)
SENTIMENT_LIMIT_DOWN_RED = _env_int("SENTIMENT_LIMIT_DOWN_RED", 50)
# 全市场宽度缓存分钟数：东财 60 页并发较重，指数每轮查、宽度隔 N 分钟查一次
SENTIMENT_BREADTH_TTL = _env_int("SENTIMENT_BREADTH_TTL", 10)
SENTIMENT_ALERT_MINUTES = _env_int("SENTIMENT_ALERT_MINUTES", 5)

# ── 个股盘中异动（2026-12-05 新增）：急涨急跌 + 放量异动 ────────
# 只针对 STOCK_RULES 里正在监控的标的，复用已有分钟K线与腾讯行情快照，零新增请求。
# 两项各自独立开关；当天同股同方向/同位置档只推一次，避免刷屏。
# 与板块领涨股同一套过滤口径：剔除科创688/689、北证、B股、ST/退。
MOVE_ENABLED = env("MOVE_ENABLED", "1") != "0"          # 5分钟急涨急跌总开关
MOVE_PCT = abs(_env_float("MOVE_PCT", 2.0))              # 5分钟涨跌超该百分比触发
MOVE_LOOKBACK = _env_int("MOVE_LOOKBACK", 5)             # 急涨急跌回看分钟数
VOLUME_ENABLED = env("VOLUME_ENABLED", "1") != "0"      # 放量异动总开关
VOL_RATIO_MIN = _env_float("VOL_RATIO_MIN", 2.5)         # 腾讯量比字段达到该值触发
VOL_LOW_POS = _env_float("VOL_LOW_POS", 0.3)             # 当日价格分位≤此为「低位放量」
VOL_HIGH_POS = _env_float("VOL_HIGH_POS", 0.7)          # 当日价格分位≥此为「高位放量」
MOVE_FORCE = env("MOVE_FORCE") == "1"                    # 强制检查一次（调试用，忽略当天时段）

# 分时指标信号开关。SIGNAL_CODES 留空表示对 STOCK_RULES 里的所有标的都计算；
# 只想对其中几只算时，填逗号分隔代码，如 "sz123158,sz000001"
SIGNAL_ENABLED = env("SIGNAL_ENABLED", "1") != "0"
# 买卖信号单独推送（2026-12-08 新增，默认开）：每条分时买/卖信号各发一条钉钉，
# 标题带【买卖提醒·最高优先级】，在其它合并告警之前推送；设 0 恢复旧合并模式。
SIGNAL_SOLO_PUSH = env("SIGNAL_SOLO_PUSH", "1") != "0"
# 2026-12-09：最高优先级买卖提醒合并成一条（本轮全部信号），避免多只票同时
# 触发时连发多条刷屏。设 0 恢复逐条单独发；SIGNAL_SOLO_PUSH=0 时本开关无效。
SIGNAL_SOLO_MERGE = env("SIGNAL_SOLO_MERGE", "1") != "0"
# 普通买卖点独立通道（2026-12-09 新增，默认开）：普通买点（★买/准备买入/低吸买点/
# 下单买入）+ 普通卖点（跌破阻力线）合并成一条独立钉钉，不和板块/人气/概念混推。
# 设 0 回退旧行为（普通信号并回最高优先级/合并提醒）。
NORMAL_SIGNAL_SOLO = env("NORMAL_SIGNAL_SOLO", "1") != "0"
# 买卖信号推送截止时刻（2026-12-16 新增，默认 14:55）：尾盘最后几分钟起不再推送
# 任何买卖信号（最高优先级 BS 提醒 + 普通 BS 点 + 阻力线预警），避免临近收盘的
# 信号打扰；设置后仍照常计算信号、写 signal_log、推进游标（收盘日报数据完整），
# 只是把要发的买卖消息拦下来。其它提醒（板块/人气/强烈推荐/情绪等）与收盘报告不受影响。
# 设空串或 "23:59" 等效关闭（恢复推到收盘）；格式 "HH:MM"。
SIGNAL_PUSH_CUTOFF = env("SIGNAL_PUSH_CUTOFF", "14:55")
# 买点软分档（2026-12-31 上线，观察一个月；只调推送通道，不动信号生成/去重/统计）：
#   ① 普通买点（★买/准备买入/低吸买点/下单买入）量能比 V/MA(V,5) < 1.2 → 仅记录不推送；
#      回测偏低量 0.8~1.2 是最差区间（n=108、胜率33.3%、t=-3.50），≥1.2 胜率47.3%。
#   ② 最弱三类买点（下单买入/准备买入/低吸买点）始终不占最高优先级 BS，只在普通通道；
#      其中「下单买入」另受 tdx_signal.HIDE_ORDER_BUY=1 隐藏。
# 超强/黄金买点原本已过五重过滤（V>MA(V,5)*1.2），保持最高优先级不变；卖点不受影响。
# 设 BUY_VOL_GRADE_ENABLED=0 可随时恢复旧行为（普通买点全进普通通道）。
BUY_VOL_GRADE_ENABLED = env("BUY_VOL_GRADE_ENABLED", "1") != "0"
BUY_VOL_GRADE_RATIO = _env_float("BUY_VOL_GRADE_RATIO", 1.2)
WEAK_BUY_NAMES = ("下单买入", "准备买入", "低吸买点")


def _signal_past_cutoff(now):
    """判断当前时刻是否已过买卖信号推送截止点（含该分钟），用于尾盘静默。"""
    raw = (SIGNAL_PUSH_CUTOFF or "").strip()
    if not raw:
        return False
    try:
        parts = raw.replace("：", ":").split(":")
        hh, mm = int(parts[0]), int(parts[1])
        return now.hour * 60 + now.minute >= hh * 60 + mm
    except (ValueError, IndexError):
        log(f"SIGNAL_PUSH_CUTOFF 格式无效（{raw}），视为不截断")
        return False


# 买卖提醒 @ 指定人（2026-12-10 新增，默认开）：买卖信号消息正文里只要出现
# MENTION_STOCKS 任一标的，就在正文顶部插入 MENTION_TEXT（当前 @邹国威）。
# MENTION_STOCKS 逗号分隔，名字或代码都行；MENTION_TEXT 为空则关闭插入。
# 钉钉规则（2026-12-10 修正）：markdown 消息必须「正文出现 @手机号」且「at.atMobiles
# 带该手机号」才会真提醒，只写 @姓名 不会被识别（实测只是普通文字）。因此命中时正文
# 会自动补上 @手机号；手机端 markdown 的 @ 不高亮是钉钉限制，但提醒会送达。
# MENTION_MOBILES 逗号分隔手机号，顺序与 MENTION_TEXT 里的人对应；被@人必须在群内。
MENTION_ENABLED = env("MENTION_ENABLED", "1") != "0"
MENTION_STOCKS = tuple(x.strip() for x in env(
    "MENTION_STOCKS", "风华高科,半导体设备ETF华夏,562590,启明星辰"
).replace("，", ",").split(",") if x.strip())
MENTION_TEXT = env("MENTION_TEXT", "@邹国威")
MENTION_MOBILES = tuple(x.strip() for x in env(
    "MENTION_MOBILES", "").replace("，", ",").split(",") if x.strip())
# 是否在正文里补 @手机号（钉钉 markdown 触发真 @ 的必要条件）；设 0 恢复旧纯名字文案
MENTION_TEXT_INCLUDE_MOBILE = env("MENTION_TEXT_INCLUDE_MOBILE", "1") != "0"
# 钉钉会把正文的 @手机号 自动渲染成 @姓名；配了手机号时正文只写手机号，避免
# 「名字 + 手机号」导致 @ 显示两遍（2026-12-10 实测）。设 0 恢复旧的名字+手机号样式。
MENTION_TEXT_ONLY_MOBILE = env("MENTION_TEXT_ONLY_MOBILE", "1") != "0"
# 收盘总结报告：由 workflow_dispatch 的 report_run 参数触发（daily/weekly/monthly/auto）。
# 当天所有买卖信号写入 state["signal_log"] 跨日保留，供 15:00 日报 /
# 本周最后一个交易日 15:30 周报 / 本月最后一个交易日 15:10 月报读取汇总。
# REPORT_FORCE=1 无视窗口强制生成（测试用）。
REPORT_RUN = env("REPORT_RUN", "").strip().lower()
REPORT_FORCE = env("REPORT_FORCE", "0") == "1"
# A 股法定节假日休市日（仅列周一~周五，周末由 weekday 判断）。
# 依据上交所《上证函〔2026〕4229号》/深交所《深证会〔2026〕492号》2027 年休市安排；
# 每年交易所公布次年安排后更新此集合。超出表范围的年份按周一~周五兜底并打日志。
A_SHARE_HOLIDAYS = {
    "2027-01-01",                                                  # 元旦
    "2027-02-05", "2027-02-08", "2027-02-09", "2027-02-10",
    "2027-02-11", "2027-02-12",                                    # 春节
    "2027-04-05",                                                  # 清明
    "2027-05-03", "2027-05-04", "2027-05-05",                      # 劳动节
    "2027-06-09",                                                  # 端午
    "2027-09-15",                                                  # 中秋
    "2027-10-01", "2027-10-04", "2027-10-05", "2027-10-06",
    "2027-10-07",                                                  # 国庆
}
SIGNAL_LOG_DAYS = _env_int("SIGNAL_LOG_DAYS", 45)   # 历史保留天数，够覆盖月报+跨月
# 成功率口径（2026-12-10）：收盘价高于信号价=买入成功，低于信号价=卖出成功；持平单独列。
# 日报取当天收盘价写入 state["close_prices"]，周报/月报对缺失日期用腾讯不复权日K补取。
REPORT_SUCCESS_ENABLED = env("REPORT_SUCCESS_ENABLED", "1") != "0"
REPORT_CLOSE_DAYS = _env_int("REPORT_CLOSE_DAYS", 60)   # 收盘价历史保留天数
# 成功率口径（2026-12-11）：默认「超额口径」=每条信号与当日全体信号的平均涨跌比较，
# 买入跑赢当日均值/卖出跑输当日均值算成功，剔除大盘同涨同跌的系统性偏差。
# 旧口径（收盘价 vs 信号价的绝对涨跌）在普涨日会把所有卖出误判为失败、显得黄金级很差。
# REPORT_SUCCESS_EXCESS=0 回退旧的绝对口径。
REPORT_SUCCESS_EXCESS = env("REPORT_SUCCESS_EXCESS", "1") != "0"
# 超额口径的「持平」带宽（±百分比）；低于此幅度不计入成败分母，避免均值附近噪音。
REPORT_SUCCESS_FLAT_PCT = _env_float("REPORT_SUCCESS_FLAT_PCT", 0.05)
# 时段胜率表（2026-12-11）：周报/月报里按触发时段分组统计买卖成功率，便于逐周累积证据
# 观察「上午尾盘卖出偏弱 / 14:00-14:30 买入偏强」是否稳定，不作为调参依据。设 0 关闭。
REPORT_TIME_SLOT = env("REPORT_TIME_SLOT", "1") != "0"
# 按标的榜数量（2026-12-15）：日报/周报/月报「按标的」榜从前12扩大到20。
# 3 只 @名单票单独成组展示且不受数量截断（信号少的重点票也保证出现）。
# 设 0 回退旧行为（榜取前12、无单独分组）。
REPORT_STOCK_TOPN = _env_int("REPORT_STOCK_TOPN", 20) or 12
# 明细默认不展示（2026-12-10 起只出统计+成功率，周报额外给优化建议）；
# 设 REPORT_SHOW_DETAIL=1 恢复旧的逐条明细分页行为。
REPORT_SHOW_DETAIL = env("REPORT_SHOW_DETAIL", "0") == "1"
# 周报/月报结合大盘情绪与走势分析：额外取指数日K + 市场宽度，设 0 关闭。
REPORT_MARKET_ANALYSIS = env("REPORT_MARKET_ANALYSIS", "1") != "0"
# 报告分页：仅在 REPORT_SHOW_DETAIL=1 时用。钉钉 markdown 单条上限约 20KB，
# 明细按字节切成多页发送，每页带页码；统计基于全量记录，只在最后一页附。
# REPORT_DETAIL_MAX 限制最多展示的明细条数（取最近 N 条，统计仍用全量）；设 0 不限制。
REPORT_CHUNK_BYTES = _env_int("REPORT_CHUNK_BYTES", 14000)
REPORT_DETAIL_MAX = _env_int("REPORT_DETAIL_MAX", 500)
# 报告图片（2026-12-10）：把总结渲染成表格化 PNG 传到公开仓库，钉钉 markdown 用 ![](url) 内嵌。
# 钉钉 webhook 不支持 image 消息，只能靠外链图片；渲染/上传失败会自动降级回原来的文字表格消息。
# REPORT_IMAGE_ENABLED=0 关闭图片、只用文字；REPORT_IMAGE_REPO 为可写公开仓库（需配 REPORT_IMAGE_TOKEN Secret）。
REPORT_IMAGE_ENABLED = env("REPORT_IMAGE_ENABLED", "1") != "0"
# 图片消息下方是否附文字版兜底（手机端 markdown 图片加载失败时仍能看到数据）；设 0 只发图片
REPORT_IMAGE_TEXT_FALLBACK = env("REPORT_IMAGE_TEXT_FALLBACK", "1") != "0"
REPORT_IMAGE_REPO = env("REPORT_IMAGE_REPO", "GaryNoGay/zouguowei").strip()
REPORT_IMAGE_BRANCH = env("REPORT_IMAGE_BRANCH", "master").strip() or "master"
# 上传后轮询确认链接 HTTP 200 再发钉钉（2026-12-15 新增）：Pages 异步构建期间外链是 404，
# 直接推会在钉钉里显示破图。超时未就绪则本次降级文字表格，至少保证报告可见。
# REPORT_IMAGE_WAIT_URL=0 关闭校验（恢复旧行为）；WAIT_SECONDS 最长等待；WAIT_INTERVAL 探测间隔。
REPORT_IMAGE_WAIT_URL = env("REPORT_IMAGE_WAIT_URL", "1") != "0"
REPORT_IMAGE_WAIT_SECONDS = _env_int("REPORT_IMAGE_WAIT_SECONDS", 180)
REPORT_IMAGE_WAIT_INTERVAL = _env_int("REPORT_IMAGE_WAIT_INTERVAL", 10)
# 报告末尾追加「监控股短线评分」（2026-12-17）：五维打分（动量/均线/量价/MACD/位置）+过热扣分，
# 给出排序与建议移除名单。评分段落走文字版和图片版两条通道；评分失败不影响报告主体。
# REPORT_SCORE_ENABLED=0 关闭；TOP_N=展示前N（0=全部）；REPORT_SCORE_REMOVE=0 不列移除建议。
REPORT_SCORE_ENABLED = env("REPORT_SCORE_ENABLED", "1") != "0"
REPORT_SCORE_TOP_N = _env_int("REPORT_SCORE_TOP_N", 0)
REPORT_SCORE_REMOVE = env("REPORT_SCORE_REMOVE", "1") != "0"
SIGNAL_ONLY = {c.strip().lower() for c in env("SIGNAL_CODES").split(",")
               if c.strip()}

# 实时价修正（2026-12-04 新增，默认开启；设 0 关闭恢复纯 K 线口径）：
# HTTP 分钟 K 线用「分钟结束时刻」做标签，比通达信分时图（分钟开始时刻）晚一分钟，
# 同一笔成交价错位。盘中把当前分钟的收盘价临时替换为实时快照价再算指标，
# 趋势线可贴近通达信屏幕显示；历史分钟一律不动，只改 close 不改 high/low。
# 该修正只对新发生的分钟有效（下一轮该分钟收盘定格后不再改），不回溯历史。
REALTIME_PRICE_FIX = env("REALTIME_PRICE_FIX", "1") != "0"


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


# 行情快照里的当日涨跌幅：抓价格时顺手记下来，供买卖提示展示，避免额外请求
SNAPSHOT_CHANGES = {}
# 行情快照里的量比（腾讯字段49）：供「放量异动」复用，同样零新增请求
SNAPSHOT_VOL_RATIOS = {}


def price_tencent(codes):
    """腾讯行情（主源）：一次请求批量取多个标的，返回 {code: price}

    返回文本形如 v_sz123158="51~宙邦转债~123158~177.100~...";
    以 ~ 分隔，下标 3 为最新价、4 为昨收、32 为涨跌幅%（社区公认位置，非官方文档）
    可转债/ETF/股票字段位置一致，已实测。
    同时把涨跌幅写进 SNAPSHOT_CHANGES 供买卖提示复用。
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
                chg = _num(fields[32]) if len(fields) > 32 else None
                if chg is None and len(fields) > 4:
                    prev = _num(fields[4])
                    chg = (p / prev - 1) * 100 if prev and prev > 0 else None
                if chg is not None:
                    SNAPSHOT_CHANGES[code] = chg
                # 量比字段49：放量异动复用，抓价时顺带解析，不多发请求
                if len(fields) > 49:
                    vr = _num(fields[49])
                    if vr is not None:
                        SNAPSHOT_VOL_RATIOS[code] = vr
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
                prev = _num(fields[2]) if len(fields) > 2 else None
                if prev and prev > 0:
                    SNAPSHOT_CHANGES[code] = (p / prev - 1) * 100
    return out


def fetch_prices(codes):
    """依次尝试主源和兜底源，返回 ({code: price}, 源名称)；涨幅/量比缓存在 SNAPSHOT_CHANGES / SNAPSHOT_VOL_RATIOS"""
    SNAPSHOT_CHANGES.clear()
    SNAPSHOT_VOL_RATIOS.clear()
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
    # 以下字段需要跨日保留：选股连续天数、自动加入的标的、上次热榜快照
    streak = state.get("pick_streak")
    auto = state.get("auto_watch")
    last_pick_date = state.get("last_pick_date")
    hot_prev = state.get("hot_prev")   # 上一轮热榜前N代码列表，判定「新冲进」用
    signal_log = state.get("signal_log", [])  # 当日买卖信号明细，跨日/周/月保留供总结报告读取
    close_prices = state.get("close_prices", {})  # 每日收盘价，供报告算信号成功率
    last_check = state.get("last_check")  # 各类降频消息上次实际检查时间（epoch 秒）
    if state.get("date") != today:
        if state.get("date"):
            log(f"日期滚动 {state.get('date')} -> {today}，清空已触发记录与当日动态阈值")
        state = {
            "date": today,
            "fired": {},
            "sig_cursor": cursors or {},
            "pick_streak": streak or {},
            "auto_watch": auto or {},
            "last_pick_date": last_pick_date or "",
            "dyn_levels": {},   # 当日压力/支撑阈值，跨日作废
            "hot_prev": hot_prev or [],   # 热榜快照跨日保留（跨日首轮靠它识别新面孔）
            "sector_prev": {},  # 行业板块排名快照跨日作废，否则隔夜比较会产生假跃升
            "sector_top": [],   # 行业板块上次已提醒过的涨幅前三组合
            "concept_prev": {}, # 题材概念排名快照跨日作废
            "concept_top": [],  # 题材概念上次已提醒过的涨幅前三组合
            "hot_rank_prev": {},   # 同花顺人气排名快照跨日作废，避免隔夜假跃升
            "em_hot_rank_prev": {},  # 东方财富人气排名快照跨日作废
            "kpl_prev": {},            # 开盘啦题材强度快照跨日作废，避免隔夜假跃升
            "kpl_top": [],             # 开盘啦强度前三上次组合
            "kpl_sentiment_prev": {},  # 开盘啦涨停/连板/情绪上轮快照（跨日作废）
            "sentiment_fired": {},         # 市场情绪当天已推等级（跨日作废）
            "sentiment_index_hist": {},    # 指数上一轮点位（算 5 分钟急跌，跨日作废）
            "sentiment_breadth_cache": {}, # 全市场宽度 TTL 缓存（跨日作废）
            "signal_log": signal_log if isinstance(signal_log, list) else [],  # 买卖信号历史跨日保留
            "close_prices": close_prices if isinstance(close_prices, dict) else {},  # 收盘价跨日保留
            "last_check": last_check if isinstance(last_check, dict) else {},  # 降频检查时间跨日保留
            "strong_pool": {},        # 14:45 强烈推荐候选池（当日三类跃升个股），跨日作废
            "strong_pick_done": "",   # 强烈推荐当天是否已推送（防重复）
        }
    state.setdefault("date", today)
    for key in ("sig_cursor", "fired", "pick_streak", "auto_watch", "dyn_levels",
                "close_prices", "last_check",
                "sig_levels", "sector_prev", "concept_prev", "hot_rank_prev", "em_hot_rank_prev",
                "kpl_prev", "kpl_sentiment_prev",
                "sentiment_fired",
                "sentiment_index_hist", "sentiment_breadth_cache", "resist_near", "strong_pool"):
        if not isinstance(state.get(key), dict):
            state[key] = {}
    state.setdefault("strong_pick_done", "")
    for key in ("hot_prev", "sector_top", "concept_top", "kpl_top", "signal_log"):
        if not isinstance(state.get(key), list):
            state[key] = []
    # 历史只保留最近 N 天，避免 state 无限膨胀（保留足够覆盖月报）
    if state["signal_log"]:
        cutoff = (datetime.now(CST) - timedelta(days=SIGNAL_LOG_DAYS)).strftime("%Y-%m-%d")
        state["signal_log"] = [x for x in state["signal_log"]
                               if isinstance(x, dict) and x.get("date", "") >= cutoff]
    # 收盘价历史同样裁剪，避免 state 无限膨胀
    if state.get("close_prices"):
        cutoff = (datetime.now(CST) - timedelta(days=REPORT_CLOSE_DAYS)).strftime("%Y-%m-%d")
        for d in list(state["close_prices"]):
            if d < cutoff:
                state["close_prices"].pop(d, None)
    return state


def save_state(state):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log(f"状态写入失败：{e}")


# SECTION: dingtalk
def send_dingtalk(title, markdown_text, at_mobiles=None, at_user_ids=None):
    """推送 markdown 消息到钉钉群机器人，成功返回 True。
    at_mobiles / at_user_ids：选填，传入后写入 at 字段，真正 @ 到指定成员；
    需同时在正文里出现 @某人 文案，钉钉客户端才会显示提醒。"""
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

    payload_obj = {
        "msgtype": "markdown",
        "markdown": {"title": title, "text": markdown_text},
    }
    # 真正 @ 人：atMobiles/atUserIds 与正文里的 @文案配合才会触发提醒。
    at = {}
    if at_mobiles:
        at["atMobiles"] = list(at_mobiles)
    if at_user_ids:
        at["atUserIds"] = list(at_user_ids)
    if at:
        at["isAtAll"] = False
        payload_obj["at"] = at
    payload = json.dumps(payload_obj).encode("utf-8")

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
# 信号着色：方向用红/绿区分，强弱用深浅区分，全部加粗。
# 与 tdx_signal.py 里的 10 类信号名保持一致；钉钉 markdown 支持 <font> + ** 加粗。
# 买入=红色系（黄金买点洋红 #C000C0 / 超强深红 #C00000 / 普通浅红 #FF6666）；
# 卖出=绿色系（黄金卖点深绿 #008000 / 超强深绿 #008000 / 普通浅绿 #66CC66）。
NORMAL_BUY_SIGNAL_NAMES = ("★买", "下单买入", "准备买入", "低吸买点")
# 2026-12-31：原「超强买点」与「黄金买点」合并为一条「黄金买点」（洋红 #C000C0），
# 是否带底背离仍保留在 signal detail 中，不再拆成两个信号名。
STRONG_BUY_SIGNAL_NAMES = ("黄金买点",)
GOLD_BUY_SIGNAL_NAMES = ("黄金买点",)
NORMAL_SELL_SIGNAL_NAMES = ("★卖", "下单卖出", "准备卖出", "高抛卖点")
STRONG_SELL_SIGNAL_NAMES = ("超强卖点",)
# 卖点分级（2026-12-09）：
#   黄金卖点 = 过 0.5 中线过滤的那几类（展示层统一叫法，内部仍按原名去重/保留 detail）；
#   普通卖点 = tdx_signal 新增的「跌破阻力线(上轨)」，不看中线、走合并提醒。
GOLD_SELL_SIGNAL_NAME = "黄金卖点"
NORMAL_SELL_NEW_NAME = "普通卖点"
MIDLINE_SELL_NAMES = NORMAL_SELL_SIGNAL_NAMES + STRONG_SELL_SIGNAL_NAMES
BUY_SIGNAL_NAMES = NORMAL_BUY_SIGNAL_NAMES + STRONG_BUY_SIGNAL_NAMES
SELL_SIGNAL_NAMES = MIDLINE_SELL_NAMES + (NORMAL_SELL_NEW_NAME,)

# 历史兼容：云端 state 里 45 天内仍保留旧信号名「超强买点」的去重键与 signal_log。
# 统一归一后再算去重键/统计，既防止合并当日重复推送，也避免报告分裂成两行。
LEGACY_SIGNAL_ALIAS = {"超强买点": "黄金买点"}


def canon_signal_name(name):
    """把历史旧信号名归一为当前名称，保证去重与报告统计连续。"""
    return LEGACY_SIGNAL_ALIAS.get(name, name)

# 消息元素着色：股票名称蓝色（统一带代码）、板块名称紫色、提示类型橙色。
STOCK_NAME_COLOR = "#1E90FF"
SECTOR_NAME_COLOR = "#8A2BE2"
ALERT_TYPE_COLOR = "#FF8C00"


def fmt_stock(name, code=None):
    """股票名称统一带代码并标蓝；没有代码时（如板块领涨股名）只标蓝。"""
    text = f"{name}（{str(code).upper()}）" if code else str(name)
    return f'**<font color={STOCK_NAME_COLOR}>{text}</font>**'


def fmt_sector(name):
    """板块名称标紫。"""
    return f'**<font color={SECTOR_NAME_COLOR}>{name}</font>**'


def fmt_type(text):
    """提示类型标橙，例如「板块跃升」「热榜新面孔」。"""
    return f'**<font color={ALERT_TYPE_COLOR}>{text}</font>**'


def fmt_signal_name(name):
    """钉钉消息里的信号名样式：超强信号深色、普通信号浅色，全部加粗。
    颜色用十六进制确保各端一致，未知信号保持反引号代码样式。"""
    if name in GOLD_BUY_SIGNAL_NAMES:
        return f'**<font color=#C000C0>{name}</font>**'
    if name in STRONG_BUY_SIGNAL_NAMES:
        return f'**<font color=#C00000>{name}</font>**'
    if name in NORMAL_BUY_SIGNAL_NAMES:
        return f'**<font color=#FF6666>{name}</font>**'
    if name in STRONG_SELL_SIGNAL_NAMES:
        return f'**<font color=#008000>{name}</font>**'
    if name in NORMAL_SELL_SIGNAL_NAMES:
        return f'**<font color=#66CC66>{name}</font>**'
    if name in (GOLD_SELL_SIGNAL_NAME,):
        # 黄金卖点：卖出用绿色系，深绿加粗（与超强卖点同档，遵循 A 股红涨绿跌）
        return f'**<font color=#008000>{name}</font>**'
    if name in (NORMAL_SELL_NEW_NAME,):
        # 普通卖点：浅绿加粗（跌破阻力线，低优先级合并提醒）
        return f'**<font color=#66CC66>{name}</font>**'
    return f"`{name}`"


def mention_prefix(lines):
    """买卖信号行列表命中 MENTION_STOCKS 任一标的时，返回要插入正文顶部的
    @ 文案（如 '@邹国威 @陶惠文\\n\\n'）；未命中或关闭则返回空串。
    名字或代码都可命中；只对传进来的买卖信号行判断，避免板块/无关提醒误触发。"""
    if not MENTION_ENABLED or not MENTION_TEXT or not lines:
        return ""
    body = "\n".join(str(x) for x in lines)
    if not any((s and s in body) for s in MENTION_STOCKS):
        return ""
    if MENTION_MOBILES and MENTION_TEXT_INCLUDE_MOBILE:
        # 钉钉要求 markdown 正文出现 @手机号才真提醒，且客户端会把 @手机号自动
        # 渲染成 @姓名。所以默认只写 @手机号（钉钉渲染一次），避免名字重复两遍。
        mobiles = " ".join(f"@{m}" for m in MENTION_MOBILES)
        if MENTION_TEXT_ONLY_MOBILE:
            return mobiles + "\n\n"
        extra = " ".join(f"@{m}" for m in MENTION_MOBILES
                         if f"@{m}" not in MENTION_TEXT)
        return (f"{MENTION_TEXT} {extra}".strip() if extra else MENTION_TEXT) + "\n\n"
    return MENTION_TEXT + "\n\n"


# 市场情绪着色：沿用 A 股红涨绿跌习惯；中性信息用红绿之间的橙色。
SENTIMENT_POS_COLOR = "#C00000"   # 积极：深红
SENTIMENT_NEG_COLOR = "#008000"   # 消极：深绿
SENTIMENT_NEU_COLOR = "#FFA500"   # 中性：橙（红绿之间）
_SENTIMENT_TONE_COLORS = {
    "positive": SENTIMENT_POS_COLOR,
    "negative": SENTIMENT_NEG_COLOR,
    "neutral": SENTIMENT_NEU_COLOR,
}


def fmt_tone(text, tone="neutral"):
    """按情绪倾向着色加粗：positive 红 / negative 绿 / neutral 橙。"""
    color = _SENTIMENT_TONE_COLORS.get(tone, SENTIMENT_NEU_COLOR)
    return f'**<font color={color}>{text}</font>**'


def fmt_sentiment_pct(chg, neutral_band=0.2):
    """指数涨跌幅：上涨红、下跌绿，接近平盘（默认 ±0.2% 内）视为中性。"""
    if abs(chg) < neutral_band:
        tone = "neutral"
    else:
        tone = "positive" if chg > 0 else "negative"
    return fmt_tone(f"{chg:+.2f}%", tone)


# 触发原因词的情绪倾向。当前判定只产出偏空原因，正向词预留给后续扩展。
_SENTIMENT_REASON_TONES = {
    "指数跌幅": "negative",
    "5分钟急跌": "negative",
    "上涨家数偏少": "negative",
    "涨跌比转弱": "negative",
    "跌停扩散": "negative",
    "宽度冰点": "negative",
    "跌停潮": "negative",
    "指数重挫且宽度恶化": "negative",
    "指数普涨": "positive",
    "普涨扩散": "positive",
    "涨停潮": "positive",
}


def fmt_sentiment_reason(reason):
    """「宽度冰点」「跌停潮」等消极词标绿，积极词标红，未知词按中性橙。"""
    return fmt_tone(reason, _SENTIMENT_REASON_TONES.get(reason, "neutral"))


def _count_tone(value, good_high, good_line, bad_line):
    """家数类数值三档判定：good_high 表示数值越大越好（如上涨家数）。"""
    if good_high:
        if value >= good_line:
            return "positive"
        if value <= bad_line:
            return "negative"
    else:
        if value <= good_line:
            return "positive"
        if value >= bad_line:
            return "negative"
    return "neutral"


def check_tdx_signals(rules, state, now, prices=None, changes=None, bars_out=None,
                      signals_out=None, normal_sell_out=None, normal_buy_out=None,
                      log_only_keys_out=None):
    """回放 1 分钟 K 线，检测通达信分时买卖指标信号。

    bars_out 传入 dict 时，会把每只标的已抓的分钟线回填，供「盘中异动」复用，
    避免为急涨急跌/放量再发一次请求（零新增请求）。
    signals_out 传入 list 时，强信号（黄金买点、黄金卖点）写进该列表（最高优先级推送）。
    normal_sell_out 传入 list 时，「普通卖点（跌破阻力线）」写进该列表；
    normal_buy_out 传入 list 时，普通买点（★买/准备买入/低吸买点等）写进该列表；
    两者由 main 合并成一条「普通买卖点」独立钉钉。不传则仍并入 signals_out/hits（旧行为）。
    log_only_keys_out 传入 set 时，买点软分档降为「仅记录」的去重键写进该集合：
    信号照常追加到 state["signal_log"]、去重键随游标一起提交，但不进任何推送通道。
    每条触发信号同时追加一条明细到 state["signal_log"]，供收盘日/周/月总结读取。
    hits 返回其余信号（signals_out 不传时含全部）。

    返回 (hits 文本列表, 待提交的游标 dict, 数据源名)。
    游标不直接写进 state：只有本轮钉钉推送成功（或本轮无待发消息）时，
    main 才会提交它；推送失败则回滚，下一轮重新检查同一批 bar 重试，
    避免「标记已处理却没发出去」造成漏报。

    prices/changes 用于买卖提示里显示现价、当日涨幅（行情快照顺带解析，不多发请求）。
    提示里的压力/支撑优先取 14:45 算好的当日 dyn_levels；若该时段还没到，
    就对「本轮有信号的标的」现场算一次并缓存到 state["sig_levels"]（仅展示用，
    不写回 dyn_levels，避免影响价格阈值判断）。
    """
    if not SIGNAL_ENABLED:
        return [], {}, ""

    hits = []
    sources = []
    pending = {}
    fired = state["fired"]
    # 2026-12-31 合并兼容：旧 state 里「超强买点」的去重键一次性迁移为「黄金买点」，
    # 否则合并当日同一信号会被当成新信号重推（幂等，新键已存在时保留其值）。
    for old_key in [k for k in fired if "|sig|超强买点|" in k]:
        new_key = old_key.replace("|sig|超强买点|", "|sig|黄金买点|")
        old_val = fired.pop(old_key)
        fired.setdefault(new_key, old_val)
    cursors = state["sig_cursor"]
    today = now.strftime("%Y%m%d")
    today_str = now.strftime("%Y-%m-%d")
    cur_hhmm = now.strftime("%H%M")
    dyn = state.get("dyn_levels", {}) if state.get("dyn_date") == today_str else {}

    def level_for(rule, price):
        """取该标的当日压力/支撑：正式动态阈值优先，否则现场算并缓存当日。"""
        code = rule["code"]
        lv = dyn.get(code)
        if lv:
            return lv
        cur = state.get("sig_levels", {}) if state.get("sig_date") == today_str else {}
        lv = cur.get(code)
        if lv:
            return lv
        try:
            got = calc_support_resistance([rule], {code: price}, now)
            lv = got.get(code)
            if lv:
                if state.get("sig_date") != today_str:
                    state["sig_levels"] = {}
                    state["sig_date"] = today_str
                state["sig_levels"][code] = lv
            return lv
        except Exception as e:
            log(f"  {code} 买卖提示压力支撑计算异常（跳过显示）：{type(e).__name__}: {e}")
            return None

    for r in rules:
        code = r["code"]
        if SIGNAL_ONLY and code not in SIGNAL_ONLY:
            continue
        # 实时价修正（开关 REALTIME_PRICE_FIX=0 可随时关闭）：
        # 把实时快照价交给 scan，由它判断最后一根是否为当前分钟——是才替换 close，
        # 让趋势线贴近通达信分时图；盘后或历史分钟一律不动。
        rt_price = prices.get(code) if REALTIME_PRICE_FIX else None
        rt_hhmm = cur_hhmm if REALTIME_PRICE_FIX else None
        try:
            rows, source = tdx_signal.scan(
                code, realtime_price=rt_price, realtime_hhmm=rt_hhmm)
        except Exception as e:
            log(f"{r['name']}({code}) 分时指标计算异常：{type(e).__name__}: {e}")
            continue
        if not rows:
            # 取不到数据就不推进游标，下一轮会自动补算这一段，不漏信号
            log(f"{r['name']}({code})：分钟K线获取失败，本轮跳过且不推进游标")
            continue

        sources.append(source)
        if bars_out is not None:
            bars_out[code] = rows   # 回传给盘中异动模块复用，零新增请求
        log(f"{r['name']}({code})：{source}，共 {len(rows)} 根分钟线，"
            f"末根 {rows[-1]['hhmm']} 趋势线 {rows[-1]['trend']:.1f}｜"
            f"现价 {rows[-1]['close']:.3f}｜中线1 {rows[-1]['mid']:.3f}")
        # 最后一根若是「当前分钟」：
        #  - 未做实时价修正时，OHLC 尚未走完，排除它以免信号闪现误报；
        #  - 已用实时快照价修正时，该根 close 就是准确的最新价（等同通达信
        #    分时图口径），纳入检测。同一根同一信号靠 fired 按时间戳去重，
        #    下一轮收盘定格后不会重复推送。
        last_is_current = len(rows) > 1 and rows[-1]["ts"][8:] == cur_hhmm
        rt_applied = bool(rt_price and last_is_current)
        settled = rows[:-1] if (last_is_current and not rt_applied) else rows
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

        def sig_key(bar, s):
            # cross 类按 bar 时间戳去重（一天可多次出现独立买点）；
            # state 类按交易日去重（连续成立，一天只提醒一次）
            # 名称先归一：旧「超强买点」已推过的键同样命中，合并当日不会重推
            name = canon_signal_name(s["name"])
            return (f"{code}|sig|{name}|day" if s["kind"] == "state"
                    else f"{code}|sig|{name}|{bar['ts']}")

        picked = []
        for bar in candidates:
            for s in bar["signals"]:
                key = sig_key(bar, s)
                if key in fired:
                    log(f"  -> {bar['hhmm']} {s['name']}（已提醒，跳过）")
                    continue
                fired[key] = bar["hhmm"]
                picked.append((bar, s))
                log(f"  -> 触发：{bar['hhmm']} {s['name']}｜{s['detail']}")
                # 记录信号明细供收盘总结（去重键已保证同信号只记一次）
                price = (prices or {}).get(code) or bar["close"]
                state.setdefault("signal_log", []).append({
                    "date": today_str,
                    "hhmm": bar["hhmm"],
                    "ts": bar["ts"],
                    "code": code,
                    "stock": r["name"],
                    "side": s["side"],
                    "signal": canon_signal_name(s["name"]),
                    "price": round(price, 3),
                    "chg": (changes or {}).get(code),
                })

        if not picked:
            continue
        # 买 / 卖分行展示：默认由 main 逐条单独推送（最高优先级）；
        # 未启用单独推送时（SIGNAL_SOLO_PUSH=0）仍并回同一条钉钉消息。
        # 卖点分级：中线卖点→「黄金卖点」走单独高优先级；「普通卖点」(跌破阻力线)
        # 走 normal_sell_out（合并提醒），避免刷屏冲淡黄金卖点。
        target = signals_out if signals_out is not None else hits
        # 本轮新信号拆成三组，保证强/普通买卖点不混在一条里：
        #   strong  最高优先级：黄金买点、过中线过滤的卖点（展示为黄金卖点）
        #   n_sell  普通卖点（跌破阻力线）
        #   n_buy   普通买点（★买/准备买入/低吸买点等）
        buckets = []
        for side, label in (("buy", "买入"), ("sell", "卖出")):
            if side == "sell":
                n_sell = [(b, s) for b, s in picked
                          if s["side"] == "sell" and s["name"] == NORMAL_SELL_NEW_NAME]
                other = [(b, s) for b, s in picked
                         if s["side"] == "sell" and s["name"] != NORMAL_SELL_NEW_NAME]
                if other:
                    buckets.append((other, label, side, "strong", signals_out))
                if n_sell:
                    buckets.append((n_sell, label, side, "normal_sell", normal_sell_out))
            else:
                n_buy = [(b, s) for b, s in picked
                         if s["side"] == "buy" and s["name"] in NORMAL_BUY_SIGNAL_NAMES]
                # 软分档②：最弱三类买点永不进最高优先级通道（即使将来调整分组）
                other = [(b, s) for b, s in picked
                         if s["side"] == "buy"
                         and s["name"] not in NORMAL_BUY_SIGNAL_NAMES
                         and s["name"] not in WEAK_BUY_NAMES]
                if other:
                    buckets.append((other, label, side, "strong", signals_out))
                # 软分档①：普通买点量能比 < 门槛 → 仅记录不推送（不影响 signal_log/去重）
                if BUY_VOL_GRADE_ENABLED and n_buy:
                    push_buy, log_only = [], []
                    for b, s in n_buy:
                        vr = b.get("vol_ratio")
                        if vr is not None and vr < BUY_VOL_GRADE_RATIO:
                            log_only.append((b, s))
                            if log_only_keys_out is not None:
                                log_only_keys_out.add(sig_key(b, s))
                            log(f"  -> 买点软分档：{r['name']}({code}) {b['hhmm']} {s['name']}"
                                f" 量比 {vr:.2f} < {BUY_VOL_GRADE_RATIO}，仅记录不推送")
                        else:
                            push_buy.append((b, s))
                    n_buy = push_buy
                if n_buy:
                    buckets.append((n_buy, label, side, "normal_buy", normal_buy_out))

        for group, label, side, bucket_type, bucket_out in buckets:
            # 中线卖点展示层统一叫「黄金卖点」（内部仍按原名去重、detail 保留原类）
            shown_names = [GOLD_SELL_SIGNAL_NAME if (side == "sell" and s["name"] in MIDLINE_SELL_NAMES)
                           else s["name"] for _, s in group]
            names = list(dict.fromkeys(shown_names))
            times = sorted({b["hhmm"] for b, _ in group})
            span = times[0] if len(times) == 1 else f"{times[0]}~{times[-1]}"
            last = group[-1][0]
            price = (prices or {}).get(code) or last["close"]   # 与涨幅同源，口径一致
            chg = (changes or {}).get(code)
            chg_txt = f"{chg:+.2f}%" if chg is not None else "--"
            # 压力/支撑按需展示：LEVEL_SHOW_IN_SIGNAL=0 时既不显示也不去算（省一次日K请求）
            tail = ""
            if LEVEL_SHOW_IN_SIGNAL:
                lv = level_for(r, price)
                if lv:
                    lv_txt = (f"压力 **{lv['high']:.3f}** / 支撑 **{lv['low']:.3f}**"
                              f"（{lv.get('high_role', '前高')} / {lv.get('low_role', '前低')}）")
                else:
                    lv_txt = "压力/支撑 --"
                tail = f"，{lv_txt}"
            line = (
                f"- {fmt_stock(r['name'], code)} {fmt_type(f'分时{label}信号')} {span}："
                + "、".join(fmt_signal_name(x) for x in names)
                + f"｜现价 **{price:.3f}**（{chg_txt}）{tail}"
            )
            # 按通道分流：强信号→最高优先级；普通卖/买→独立通道；未接通道则回退 target
            dest = bucket_out if bucket_out is not None else target
            dest.append(line)
    return hits, pending, "/".join(dict.fromkeys(sources))


# SECTION: 阻力线逼近预警（被@标的专用，参照普通卖点那条分时上轨）
def check_resist_near(rules, state, now, prices, changes, bars_cache=None):
    """被@标的冲高逼近分时阻力线、但当天尚未触发任何卖出信号时的补充预警。

    【阻力线口径】与普通卖点完全同源：tdx_signal.resistance_series 算出的分时上轨
    L1+(H1-L1)*0.875（H1=MAX昨收/当日累计最高，L1=MIN昨收/当日累计最低）。
    普通卖点=现价自上而下跌破这条线；本预警=现价逼近这条线但当天没跌破（没卖点），
    补一条提醒，避免像长白山那样冲到阻力线附近却没收到任何提示。
    注意：这里刻意不用日线压力支撑位 calc_support_resistance——那是另一套算法。

    - 范围：仅 MENTION_STOCKS（默认见上方配置）。
    - 触发：现价落在分时阻力线 ±RESIST_NEAR_PCT%（默认1%）区间内。
    - 去重：按"进入区间"边缘触发——上次不在区间、这次进区间才报一次；离开区间
      后状态复位，下次再冲进区间会再报，实现"每次冲高都提示"且不每轮刷屏。
    - 抑制：当天 signal_log 里该股已有卖出信号则跳过（正式卖出信号已提示过）。
    - 状态存 state['resist_near']（按日期作废），推送失败由调用方回滚。

    返回 (lines, new_flags)：lines 由调用方并入 sig_lines（最高优先级 BS 提醒），
    new_flags 是本轮结束时应写入的每只票"是否处于逼近区"状态。
    """
    if not RESIST_NEAR_ALERT or not MENTION_STOCKS:
        return [], {}
    today_str = now.strftime("%Y-%m-%d")
    prev_flags = state.get("resist_near", {}) if state.get("resist_near_date") == today_str else {}
    # 当天已触发过卖出信号的标的（黄金/超强/普通卖点都算），不再补"逼近"预警
    sold = {x.get("code") for x in state.get("signal_log", [])
            if x.get("date") == today_str and x.get("side") == "sell"}

    new_flags = {}
    lines = []
    for r in rules:
        code, name = r["code"], r["name"]
        if not any(s == name or s == code for s in MENTION_STOCKS):
            continue
        rows = (bars_cache or {}).get(code) or []
        bar_close = rows[-1].get("close") if rows else None
        # 现价：快照实时价优先，回退分时末根收盘（同源）
        price = (prices or {}).get(code) or bar_close
        # 阻力线：与普通卖点同源那条分时上轨，取分时末根（最新一根）
        resist_line = rows[-1].get("resist") if rows else None
        if not resist_line:
            # bars_cache 缺失（如 SIGNAL_ENABLED=0 或该票分钟线获取失败）时现场补算一次
            try:
                scan_rows, _ = tdx_signal.scan(
                    code, realtime_price=price, realtime_hhmm=now.strftime("%H%M"))
                if scan_rows:
                    resist_line = scan_rows[-1].get("resist")
            except Exception as e:
                log(f"  {name}({code}) 阻力预警分时阻力线计算异常：{type(e).__name__}: {e}")
        if price is None or price <= 0 or not resist_line or resist_line <= 0:
            new_flags[code] = bool(prev_flags.get(code))   # 数据缺失不重置边缘状态
            continue

        gap = (price / resist_line - 1) * 100
        in_zone = abs(gap) <= RESIST_NEAR_PCT
        was = bool(prev_flags.get(code))
        new_flags[code] = in_zone
        if not in_zone or was:
            continue
        if code in sold:
            log(f"  -> {name}({code}) 当日已触发卖出信号，跳过阻力预警")
            continue
        chg = (changes or {}).get(code)
        chg_txt = f"，{chg:+.2f}%" if chg is not None else ""
        # 触发与展示都用现价：冲进阻力线 ±1% 那一刻的价，配合边缘实现「每次冲高都提示」。
        line = (
            f"- {fmt_stock(name, code)} {fmt_type('阻力预警·留意S点')} "
            f"冲高 **{price:.2f}**，逼近阻力线 **{resist_line:.2f}**（{gap:+.1f}%），"
            f"未触发卖出信号，留意冲高回落{chg_txt}"
        )
        lines.append(line)
        log(f"  -> 触发阻力预警：{name}({code}) 现价{price:.2f} 阻力线{resist_line:.2f} "
            f"距{gap:+.1f}% 当日无卖出信号")
    return lines, new_flags


# SECTION: 个股盘中异动（急涨急跌 + 放量异动）
def check_intraday_moves(rules, state, now, prices, bars_cache=None, changes=None):
    """监控标的的 5 分钟急涨急跌与放量异动，复用分时信号已抓的分钟K线，零新增请求。

    - 急涨急跌：最后一根 close 相对 LOOKBACK 根前的涨跌超过 MOVE_PCT。
    - 放量异动：腾讯快照量比 ≥ VOL_RATIO_MIN，按当日价格分位区分低/中/高位。
    两者都套用板块领涨股同一套过滤（科创688/689、北证、B股、ST/退），
    当天按「数据日期 + 方向/档位」去重，同股同类只推一次。
    返回 (消息行列表, 数据源标签)。异常吞掉，不影响价格/信号主线。
    """
    if not MOVE_ENABLED and not VOLUME_ENABLED:
        return [], ""
    fired = state["fired"]
    hits = []
    sources = []
    changes = changes if changes is not None else SNAPSHOT_CHANGES

    for r in rules:
        code = r["code"]
        name = r["name"]
        # 统一过滤口径：科创板/北证/B股/ST/退不参与（与板块领涨股一致）
        plain = str(code)[2:] if str(code)[:2].lower() in ("sh", "sz", "bj") else str(code)
        if _is_excluded_leader(plain, name):
            continue

        price = (prices or {}).get(code)
        chg = changes.get(code)
        chg_txt = f"{chg:+.2f}%" if chg is not None else "--"

        # 复用 check_tdx_signals 已抓的分钟线；缺数据时自行抓一次（SIGNAL_ENABLED=0 的降级路径）
        rows = (bars_cache or {}).get(code)
        if not rows:
            try:
                rows, src = tdx_signal.scan(code)
                if src and src != "无":
                    sources.append(src)
            except Exception as e:
                log(f"{name}({code}) 异动检查分钟线获取失败：{type(e).__name__}: {e}")
                rows = []
        if not rows:
            continue
        # 只在同一交易日内比较，避免隔夜跳空误判
        data_date = rows[-1].get("date") or ""
        today_rows = [x for x in rows if x.get("date") == data_date]
        if len(today_rows) < 2:
            continue

        # ── 5 分钟急涨急跌 ──────────────────────────────
        if MOVE_ENABLED and len(today_rows) > MOVE_LOOKBACK:
            cur = price if price is not None else today_rows[-1]["close"]
            prev = today_rows[-1 - MOVE_LOOKBACK]["close"]
            if prev > 0:
                pct = (cur / prev - 1) * 100
                if abs(pct) >= MOVE_PCT:
                    direction = "up" if pct > 0 else "down"
                    key = f"{code}|move|{direction}|{data_date}"
                    if key in fired and not MOVE_FORCE:
                        log(f"  -> {name} {direction} 急{'涨' if pct>0 else '跌'}（今日已提醒，跳过）")
                    else:
                        fired[key] = f"{now:%H:%M:%S}"
                        label = "5分钟急涨" if pct > 0 else "5分钟急跌"
                        tone = "positive" if pct > 0 else "negative"
                        hits.append(
                            f"- {fmt_stock(name, code)} {fmt_type(label)} "
                            f"{fmt_tone(f'{pct:+.2f}%', tone)}（近 {MOVE_LOOKBACK} 分钟 "
                            f"{prev:.3f} → {cur:.3f}）｜现价 **{cur:.3f}**（{chg_txt}）"
                        )
                        log(f"  -> 触发：{name} {label} {pct:+.2f}%")

        # ── 放量异动（腾讯快照量比，零新增请求）──────────
        if VOLUME_ENABLED:
            vr = (SNAPSHOT_VOL_RATIOS or {}).get(code)
            if vr is not None and vr >= VOL_RATIO_MIN:
                closes = [x["close"] for x in today_rows]
                hi, lo = max(closes), min(closes)
                cur = price if price is not None else closes[-1]
                pos = (cur - lo) / (hi - lo) if hi > lo else 0.5
                if pos <= VOL_LOW_POS:
                    band, label, tone = "low", "低位放量", "positive"
                elif pos >= VOL_HIGH_POS:
                    band, label, tone = "high", "高位放量", "negative"
                else:
                    band, label, tone = "mid", "放量异动", "neutral"
                key = f"{code}|vol|{band}|{data_date}"
                if key in fired and not MOVE_FORCE:
                    log(f"  -> {name} {label}（今日已提醒，跳过）")
                else:
                    fired[key] = f"{now:%H:%M:%S}"
                    hits.append(
                        f"- {fmt_stock(name, code)} {fmt_type('放量异动')} "
                        f"{fmt_tone(label, tone)}｜量比 **{vr:.2f}**（≥{VOL_RATIO_MIN}），"
                        f"现价 **{cur:.3f}**（{chg_txt}），处当日价格区间 {pos * 100:.0f}%"
                    )
                    log(f"  -> 触发：{name} {label} 量比{vr:.2f} 分位{pos * 100:.0f}%")

    return hits, "/".join(dict.fromkeys(sources))


# SECTION: 全市场选股（日线突破+回踩）
def calc_support_resistance(rules, prices, now):
    """角色互换版压力位/支撑位（摆动点法）。

    先在较长历史里找局部摆动高点/低点（价格曾在此受阻/获支撑的价位），
    再按现价所在位置判定角色：
      - 前高被现价突破 → 该价位转为支撑；现价上方最近的前高仍是压力
      - 前低被现价跌破 → 该价位转为压力；现价下方最近的前低仍是支撑
    即：突破压力位后它变支撑、压力上移到更高一档；跌破支撑位后它变压力、
    支撑下移到更低一档。最终取离现价最近的一档作为当日上下限。

    prices 用于判角色；取不到现价时退化为区间最高/最低价。
    返回 {code: {"name","high","low","high_days","low_days",
                 "high_role","low_role"}}。
    """
    today = now.strftime("%Y-%m-%d")
    scan_days = max(LEVEL_LOOKBACK * 3, 60)   # 扫描窗口：需覆盖足够历史找被突破的旧水平
    levels = {}
    if not rules:
        return levels

    def swing_points(base, k=2):
        """局部摆动高点/低点，返回 [(价格, 下标)]；k=左右各比较 k 根"""
        highs, lows = [], []
        for i in range(k, len(base) - k):
            if base[i]["h"] >= max(base[j]["h"] for j in range(i - k, i + k + 1)):
                highs.append((base[i]["h"], i))
            if base[i]["l"] <= min(base[j]["l"] for j in range(i - k, i + k + 1)):
                lows.append((base[i]["l"], i))
        return highs, lows

    for r in rules:
        code = r["code"]
        try:
            bars = stock_picker.fetch_daily(code, count=scan_days + 10)
            # 排除今天未收盘那根（盘中最高最低会随行情变化，不稳定）
            closed = [b for b in bars if b.get("date", "") < today]
            base = closed if closed else bars
            if not base:
                log(f"  {code} 无日K数据，跳过压力支撑计算")
                continue
            price = prices.get(code) if prices else None
            highs, lows = swing_points(base)
            # 近 N 日高低点补充候选（去重）：摆动点需左右各2根确认，最后2根永远排除在外；
            # 连续拉升时按确认摆动点选出的支撑会远低于现价，近期刚被突破的日高点才是有效支撑。
            if LEVEL_RECENT_BARS > 0:
                seen_h = {i for _, i in highs}
                seen_l = {i for _, i in lows}
                for i in range(max(0, len(base) - LEVEL_RECENT_BARS), len(base)):
                    if i not in seen_h:
                        highs.append((base[i]["h"], i))
                    if i not in seen_l:
                        lows.append((base[i]["l"], i))
            # 保底：摆动点为空时把区间极值当作候选，保证一定有阈值
            if not highs:
                highs = [(max(b["h"] for b in base), len(base) - 1)]
            if not lows:
                lows = [(min(b["l"] for b in base), len(base) - 1)]

            if price and price > 0:
                # 角色互换：前高被突破→支撑；前低被跌破→压力
                up = [(v, i, "前高") for v, i in highs if v > price]              # 上方前高=压力
                up += [(v, i, "跌破支撑转压力") for v, i in lows if v >= price]   # 被跌破的前低=压力
                dn = [(v, i, "突破压力转支撑") for v, i in highs if v <= price]   # 被突破的前高=支撑
                dn += [(v, i, "前低") for v, i in lows if v < price]              # 下方前低=支撑

                if up:
                    high, hi, hrole = min(up, key=lambda x: x[0])   # 离现价最近的上方压力
                else:   # 创历史新高：上方已无旧水平，按波动幅度外推一档
                    high, hi, hrole = price * (1 + LEVEL_DEVIATION_MAX / 100.0), len(base) - 1, "创新高外推"
                if dn:
                    low, li, lrole = max(dn, key=lambda x: x[0])    # 离现价最近的下方支撑
                else:   # 创历史新低
                    low, li, lrole = price * (1 - LEVEL_DEVIATION_MAX / 100.0), len(base) - 1, "创新低外推"
            else:
                # 取不到现价：退化为区间最高/最低价
                hh = max(highs, key=lambda x: x[0])
                ll = min(lows, key=lambda x: x[0])
                high, hi, hrole = hh[0], hh[1], "前高"
                low, li, lrole = ll[0], ll[1], "前低"

            hd = len(base) - 1 - hi
            ld = len(base) - 1 - li
            levels[code] = {"name": r["name"], "high": round(high, 3),
                            "low": round(low, 3), "high_days": hd, "low_days": ld,
                            "high_role": hrole, "low_role": lrole}
            log(f"  {r['name']}({code}) 压力 {high:.2f}({hd}日前/{hrole}) "
                f"支撑 {low:.2f}({ld}日前/{lrole})")
        except Exception as e:
            log(f"  {code} 压力支撑计算异常（跳过）：{type(e).__name__}: {e}")
    return levels


def _log_levels_overview(rules, levels, prices):
    """后台打印全部在监控标的的名称 + 压力/支撑（不发钉钉，日志里核对用）。"""
    log(f"压力/支撑位总览（后台计算，共 {len(rules)} 只在监控）：")
    for idx, r in enumerate(rules, 1):
        code = r["code"]
        lv = levels.get(code)
        price = (prices or {}).get(code)
        ptxt = f"{price:.3f}" if price else "--"
        head = f"  {idx:>2}. {r['name']}（{code.upper()}）现价 {ptxt}"
        if lv:
            log(head
                + f" ｜ 压力 {lv['high']:.3f}（{lv.get('high_role', '前高')}，{lv.get('high_days', '?')}日前）"
                + f" ｜ 支撑 {lv['low']:.3f}（{lv.get('low_role', '前低')}，{lv.get('low_days', '?')}日前）")
        else:
            log(head + " ｜ 压力/支撑 未算出（日K数据不可用）")
    if not LEVEL_ALERT:
        log("（LEVEL_ALERT=0：以上压力/支撑仅后台使用，不会推送钉钉；"
            "设 LEVEL_ALERT=1 可恢复提醒）")


def run_levels(rules, state, now, prices):
    """按时间窗口计算压力/支撑，写入 state 作为当日动态价格上下限。
    返回 (消息行列表, 数据源标签)。异常吞掉，不影响主线。
    LEVEL_ALERT=0（默认）时只算、只打印，返回空列表 → 不推钉钉。
    """
    if not LEVEL_ENABLED and not LEVEL_FORCE:
        return [], ""
    if not LEVEL_FORCE:
        try:
            hh, mm = (int(x) for x in LEVEL_TIME.split(":"))
            target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if abs((now - target).total_seconds()) > 180:
                return [], ""
        except Exception:
            return [], ""

    log(f"计算 {len(rules)} 只标的的短期压力位/支撑位"
        f"（摆动点角色互换，扫描 {max(LEVEL_LOOKBACK * 3, 60)} 日）…")
    try:
        levels = calc_support_resistance(rules, prices, now)
    except Exception as e:
        log(f"压力支撑计算异常（不影响其它信号）：{type(e).__name__}: {e}")
        return [], ""
    if not levels:
        _log_levels_overview(rules, {}, prices)
        if LEVEL_ALERT:
            return ["- **压力支撑位**：本次未算出任何标的的阈值（日K数据不可用）"], "东财日K线"
        return [], ""

    # 写入 state：当日动态阈值 + 计算日期（便于日志核对）
    state["dyn_levels"] = levels
    state["dyn_date"] = now.strftime("%Y-%m-%d")
    log(f"已写入 {len(levels)} 只标的的当日压力/支撑阈值")

    # 每天把全部在监控标的的压力/支撑打印到日志（无论是否推钉钉）
    _log_levels_overview(rules, levels, prices)

    if not LEVEL_ALERT:
        return [], ""

    lines = ["- **压力支撑位**（突破/跌破自动互换角色，已设为当日上下限）："]
    for code, lv in levels.items():
        lines.append(f"  - {lv['name']}（{code.upper()}）"
                     f"压力 **{lv['high']:.2f}**（{lv.get('high_role', '前高')}，{lv.get('high_days', '?')}日前）"
                     f" / 支撑 **{lv['low']:.2f}**（{lv.get('low_role', '前低')}，{lv.get('low_days', '?')}日前）")
    return lines, "东财日K线"


def run_auto_add(hits, state, now):
    """记录每日选股结果；连续 AUTO_ADD_DAYS 日入选的票自动加入监控队列。

    连续判定：pick_streak 记录每只票当前连续入选天数，last_pick_date 记录
    最近一次选股日期。同一天重复选股不重复累加；某天没入选的票天数清零。
    返回 (消息行列表)，只盯分时信号（不设静态价格阈值）。
    """
    if not AUTO_ADD_ENABLED:
        return []
    today = now.strftime("%Y-%m-%d")
    streak = state["pick_streak"]
    seen_today = set()

    for h in hits:
        code = h["code"]
        seen_today.add(code)
        prev = streak.get(code)
        if prev and prev.get("date") == today:
            continue                      # 同一天重复调用，不累加
        # 上次记录且不是今天 → 视为连续（选股每个交易日都跑，跨日保留天数）
        days = (prev.get("days", 0) + 1) if prev else 1
        streak[code] = {"days": days, "date": today, "name": h.get("name", code)}
        log(f"  选股连续追踪 {h.get('name', code)}({code})：第 {days} 天")

    # 本次（选股日）未入选的票，连续天数清零 —— 注意 hits 为空时也要执行，
    # 否则「上次入选、这次全落空」会残留旧天数，下次重新入选被误算成连续。
    for code in list(streak):
        if streak[code].get("date") != today:
            streak.pop(code, None)

    state["last_pick_date"] = today

    # 连续达标 → 自动加入监控（只盯分时信号）
    # 数量封顶 AUTO_ADD_MAX，满了就替换最早加入的；手动配置的标的不参与、不被替换
    added = []
    auto = state["auto_watch"]
    manual_codes = {r["code"] for r in load_rules(RULES_RAW)}

    # 已被手动配置接管的票，从自动列表移除，不占自动名额
    for code in list(auto):
        if code in manual_codes:
            log(f"自动监控 {code} 已由手动规则配置，从自动列表移除")
            auto.pop(code, None)

    for code, rec in streak.items():
        if rec.get("days", 0) < AUTO_ADD_DAYS or code in auto:
            continue
        if code in manual_codes:
            continue                      # 手动已在监控，无需自动加入

        replaced = ""
        if AUTO_ADD_MAX > 0 and len(auto) >= AUTO_ADD_MAX:
            # 按（加入日期, 插入顺序）找最早的；手动标的绝不参与替换
            candidates = [(info.get("added", ""), i, c)
                          for i, (c, info) in enumerate(auto.items())
                          if c not in manual_codes]
            if not candidates:
                log(f"{code} 达标但自动列表全为手动标的，跳过加入")
                continue
            _, _, old_code = min(candidates)
            replaced = auto[old_code].get("name", old_code)
            auto.pop(old_code, None)
            log(f"自动监控已满（上限 {AUTO_ADD_MAX}），替换最早加入的 "
                f"{replaced}({old_code})")

        auto[code] = {"name": rec.get("name", code), "added": today}
        name = rec.get("name", code)
        msg = (f"- {fmt_type('自动加入监控')} {fmt_stock(name, code)}"
               f"连续 {rec['days']} 日入选，已纳入分时买卖信号监控")
        if replaced:
            msg += f"；替换最早加入的 {fmt_stock(replaced)}"
        added.append(msg)
        log(f"自动加入监控：{name}({code}) 连续 {rec['days']} 日入选"
            + (f"，替换 {replaced}" if replaced else ""))
    return added


HOT_URL = ("https://dq.10jqka.com.cn/fuyao/hot_list_data/out/hot_list/v1/stock"
           "?stock_type=a&type={type}&list_type=normal")


def fetch_hot_list():
    """抓取同花顺热榜，返回 [(code6, name, rate, rise, tag), ...] 按排名升序；失败返回 []。"""
    url = HOT_URL.format(type=HOT_TYPE)
    req = urllib.request.Request(url, headers={
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"),
        "Referer": "https://www.10jqka.com.cn/",
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = json.loads(resp.read().decode("utf-8", "ignore"))
    if data.get("status_code") != 0:
        raise ValueError(f"接口返回 status_code={data.get('status_code')}")
    lst = (data.get("data") or {}).get("stock_list") or []
    out = []
    for x in lst:
        code = str(x.get("code") or "").strip()
        name = str(x.get("name") or "").strip()
        if not code or not name:
            continue
        tag = x.get("tag") or {}
        pop = str(tag.get("popularity_tag") or "").replace("\n", " ").strip()
        concepts = tag.get("concept_tag") or []
        out.append((code, name, x.get("rate"), x.get("rise_and_fall"),
                    pop, "、".join(concepts[:3])))
    return out


# ── 14:45 强烈推荐：候选池累积 + 汇总推送 ─────────────────────────────
def _pool_add(state, code, name, pct, source, now=None, sector=""):
    """把跃升点名的个股累积进当天候选池 state['strong_pool']。

    以代码去重，同一只票可能被多类跃升点名 → 累加来源标签、涨幅取最新一次。
    剔除科创/北证/ST/B股（与板块领涨股同口径），涨幅缺失的不入池。
    """
    c = str(code or "").strip()
    n = str(name or "").strip()
    # 归一化成纯 6 位代码：个别源可能带 sh/sz 前缀，统一去掉再判排除与去重
    if c[:2].lower() in ("sh", "sz", "bj"):
        c = c[2:]
    if not c or not n or _is_excluded_leader(c, n):
        return
    p = _num(pct)
    if p is None:
        return
    pool = state.setdefault("strong_pool", {})
    rec = pool.get(c) or {"n": n, "p": p, "src": [], "sec": [], "t": ""}
    rec["n"] = n
    rec["p"] = p
    if source and source not in rec["src"]:
        rec["src"].append(source)
    if sector and sector not in rec["sec"]:
        rec["sec"].append(sector)
    if now is not None:
        rec["t"] = f"{now:%H:%M}"
    pool[c] = rec


def _strong_pick_rows(state):
    """把候选池按涨幅降序整理成 [(code, name, pct, sources, sectors), ...]。"""
    pool = state.get("strong_pool") or {}
    rows = []
    for c, rec in pool.items():
        if not isinstance(rec, dict):
            continue
        p = _num(rec.get("p"))
        if p is None:
            continue
        rows.append((c, str(rec.get("n") or c), p,
                     list(rec.get("src") or []), list(rec.get("sec") or [])))
    rows.sort(key=lambda x: x[2], reverse=True)
    return rows


def _strong_pick_live_seed(state, now):
    """候选池不足时，现场抓三类榜单头部补足（兼容上线首日无累积数据的情况）。

    人气榜取前 HOT_TOP_N；行业/概念板块取涨幅前三的领涨股（复用 fetch 函数）。
    抓到的一律以「榜单头部」来源入池，和跃升点名区分。
    """
    seeded = 0
    try:
        rows = fetch_hot_list()
        for code, name, rate, rise, pop, concepts in rows[:HOT_TOP_N]:
            _pool_add(state, code, name, rise, "人气榜头部", now)
            seeded += 1
    except Exception as e:
        log(f"强烈推荐：人气榜兜底抓取失败（不影响其它）：{type(e).__name__}: {e}")
    for board_type, tag in ((2, "板块头部"), (3, "概念头部")):
        try:
            rows = fetch_sector_ranks(board_type)
            for code, name, pct, flow, up, down, leader in rows[:SECTOR_TOP_N]:
                leaders = fetch_sector_leaders(code, SECTOR_LEADER_SHOW_N)
                for item in leaders[:SECTOR_LEADER_SHOW_N]:
                    _pool_add(state, item[2], item[0], item[1], tag, now, sector=name)
                    seeded += 1
        except Exception as e:
            log(f"强烈推荐：{tag}兜底抓取失败（不影响其它）：{type(e).__name__}: {e}")
    return seeded


def run_strong_pick(state, now, force=False):
    """14:45 汇总三类跃升个股，按涨幅挑前 N 只，标题「强烈推荐」独立推送。

    时段：默认在 STRONG_PICK_TIME 到点后 STRONG_PICK_LATEST_MIN 分钟内执行；
    用 state['strong_pick_done'] 保证当天只推一次。force=1（FORCE_RUN 或
    STRONG_PICK_FORCE）无视时段与去重，便于当天演示/测试。
    推送成功才标记完成；失败不标记，下一轮会重试。
    """
    # 总闸：关闭后连 FORCE_RUN / dispatch 强制触发也不推（2026-12-20 起默认关）
    if not STRONG_PICK_ENABLED:
        return [], ""
    today = now.strftime("%Y-%m-%d")
    if not force:
        if state.get("strong_pick_done") == today:
            return [], ""
        try:
            hh, mm = (int(x) for x in STRONG_PICK_TIME.split(":"))
            target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            delta = (now - target).total_seconds()
            if delta < 0 or delta > STRONG_PICK_LATEST_MIN * 60:
                return [], ""
        except Exception:
            return [], ""

    rows = _strong_pick_rows(state)
    if len(rows) < STRONG_PICK_N:
        log(f"强烈推荐：候选池 {len(rows)} 只不足 {STRONG_PICK_N}，现场抓榜单补足")
        _strong_pick_live_seed(state, now)
        save_state(state)   # 兜底抓到的候选落库，避免重复请求
        rows = _strong_pick_rows(state)
    if not rows:
        log("强烈推荐：三类跃升无可用个股，本次跳过")
        return [], ""

    picked = rows[:STRONG_PICK_N]
    src_label = "东方财富板块轮动＋同花顺热榜"
    now_text = f"{now:%Y-%m-%d %H:%M:%S} (UTC+8)"
    lines = []
    for i, (code, name, pct, sources, sectors) in enumerate(picked, 1):
        tag = "/".join(sources) if sources else "跃升点名"
        sec = f"，{'/'.join(sectors)}" if sectors else ""
        lines.append(
            f"{i}. {fmt_stock(name, code)} 涨幅 **{_fmt_pct(pct)}**"
            f"（{tag}{sec}）"
        )
    text = ("### 强烈推荐\n\n"
            f"**{today} 从人气/板块/概念跃升个股中精选 {len(picked)} 只（按当日涨幅）**\n\n"
            + "\n".join(lines)
            + f"\n\n> 涨幅为抓取时快照，非买入建议｜数据源：{src_label}｜{now_text}")
    if KEYWORD and KEYWORD not in text:
        text += f"\n\n<!-- {KEYWORD} -->"
    ok = send_dingtalk("强烈推荐", text)
    if ok:
        state["strong_pick_done"] = today
        log(f"强烈推荐：{len(picked)} 只推送成功")
    else:
        log("强烈推荐：推送失败，本次不标记，下一轮将重试")
    return lines, src_label


def run_wc_pick(state, now, force=False):
    """W-C 周线选股：运行时抓全市场 → profit档 → W-C信号 → 按净利取前N，
    独立推一条钉钉「W-C周线选股」。

    每天收盘后跑（默认 WC_PICK_TIME 之后），靠 state['wc_picked']
    （{code: 信号日}）去重：同一票同一信号日只推一次；信号稀疏、0只静默。
    force=1（WC_PICK_FORCE）无视时段与去重，便于演示/测试。
    """
    if not WC_PICK_ENABLED and not force:
        return [], ""
    try:
        hh, mm = (int(x) for x in WC_PICK_TIME.split(":"))
        target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if not force:
            delta = (now - target).total_seconds()
            if delta < 0 or delta > 180 * 60:  # 收盘后3小时内有效，错过不补
                return [], ""
            # 当天已推过则不重复（每天最多一次）
            if state.get("wc_pick_done") == now.strftime("%Y-%m-%d"):
                return [], ""
    except Exception:
        if not force:
            return [], ""

    try:
        import wc_picker
    except Exception as e:
        log(f"W-C选股：模块加载失败 {e}")
        return [], ""

    try:
        picks, all_hits = wc_picker.select(
            top_n=WC_PICK_TOP_N, max_weeks=WC_MAX_WEEKS,
            fund_pool=WC_FUND_POOL,
            today=now.strftime("%Y-%m-%d"), verbose=log)
    except Exception as e:
        log(f"W-C选股：抓取/计算异常 {type(e).__name__}: {e}")
        return [], ""

    # 去重：剔除 (code,信号日) 已推过的
    seen = dict(state.get("wc_picked") or {})
    fresh = [r for r in picks if seen.get(r["code"]) != r["sig_date"]]
    if not fresh:
        log(f"W-C选股：命中{len(picks)}只但均为已推信号，本次静默")
        return [], ""

    now_text = f"{now:%Y-%m-%d %H:%M:%S} (UTC+8)"
    lines = []
    for i, r in enumerate(fresh, 1):
        ys = r["ys"]
        ys_txt = f"{ys:+.1f}%" if ys is not None else "—"
        lines.append(
            f"{i}. {fmt_stock(r['name'], r['code'])} "
            f"净利同比 **{r['sj']:+.1f}%** ｜ 营收 {ys_txt} "
            f"｜ 信号周 {r['week']}({r['sig_date']}) 周涨 {r['wk_chg']:+.1f}%"
        )
    text = ("### W-C周线选股\n\n"
            f"**{now:%Y-%m-%d} 周线回踩再启 + 盈利成长，精选 {len(fresh)} 只（按净利同比）**\n\n"
            + "\n".join(lines)
            + "\n\n> 周线信号，回测持有2周；财报按公告日取最新已披露。"
              "非买入建议，请自行研判｜数据源：腾讯日K+东财财报｜" + now_text)
    if KEYWORD and KEYWORD not in text:
        text += f"\n\n<!-- {KEYWORD} -->"
    ok = send_dingtalk("W-C周线选股", text)
    if ok:
        for r in fresh:
            seen[r["code"]] = r["sig_date"]
        state["wc_picked"] = seen
        state["wc_pick_done"] = now.strftime("%Y-%m-%d")
        log(f"W-C选股：{len(fresh)} 只推送成功")
    else:
        log("W-C选股：推送失败，本次不标记，下一轮将重试")
    return lines, "腾讯日K+东财财报"


def run_hot(state, now):
    """热榜新面孔 + 人气排名跃升提醒。

    新面孔：本轮在前N 且不在 hot_prev；人气跃升：前 HOT_RANK_POOL 名里与
    hot_rank_prev 比较名次，上升达到 HOT_RANK_MIN_JUMP 位，取最多的前三只。
    两者都按 fired 当天去重；首轮只建基线不刷屏。
    返回 (消息行列表, 数据源标签, 新前N快照, 新排名快照)；快照由 main 在
    推送成功/无触发时提交，失败丢弃重试。异常吞掉不影响主线。
    """
    if not HOT_ENABLED:
        return [], "", None, None
    try:
        rows = fetch_hot_list()
    except Exception as e:
        log(f"同花顺热榜抓取失败（不影响其它信号）：{type(e).__name__}: {e}")
        return [], "", None, None

    top = rows[:HOT_TOP_N]
    if not top:
        return [], "", None, None
    cur_codes = [r[0] for r in top]
    prev = state.get("hot_prev") or []
    fired = state["fired"]

    lines = []
    if prev:   # 非空才有「上一轮」基准；首次运行只记基线
        for rank, (code, name, rate, rise, pop, concepts) in enumerate(top, 1):
            if code in prev:
                continue        # 之前就在前N，不是新面孔
            if _is_excluded_leader(code, name):
                continue        # 统一剔除科创/北证/ST/B股，且不留去重键
            key = f"hot|{code}"
            if key in fired:
                log(f"热榜新面孔 {name}({code}) 今日 {fired[key]} 已提醒，跳过")
                continue
            fired[key] = f"{now:%H:%M:%S}"
            try:
                rise_s = f"{float(rise):+.2f}%" if rise is not None else "-"
                rate_s = f"{float(rate):.0f}" if rate is not None else "-"
            except (TypeError, ValueError):
                rise_s, rate_s = str(rise), str(rate)
            extra = " ".join(x for x in (pop, concepts) if x)
            lines.append(
                f"- {fmt_type('同花顺热榜新面孔')} 第{rank}名 {fmt_stock(name, code)}"
                f"涨幅 **{rise_s}**，热度 {rate_s}"
                + (f"，{extra}" if extra else "")
            )
            log(f"热榜新面孔：第{rank}名 {name}({code}) 涨幅 {rise_s}")

    # 人气排名跃升：复用同一份榜单，不额外发请求
    pool = min(len(rows), max(HOT_RANK_POOL, HOT_TOP_N))
    cur_rank = {}
    for i, r in enumerate(rows[:pool], 1):
        cur_rank[r[0]] = {"r": i, "n": r[1], "p": r[3]}
    rank_snapshot = {c: {"r": v["r"], "n": v["n"]} for c, v in cur_rank.items()}
    rank_prev = state.get("hot_rank_prev") or {}
    if rank_prev:   # 首轮（含跨日首轮）只建基线，避免整张榜单被当成跃升
        rises = []
        for code, v in cur_rank.items():
            if _is_excluded_leader(code, v['n']):
                continue   # 统一剔除科创/北证/ST/B股，再参与前三排序
            pinfo = rank_prev.get(code)
            if not pinfo:
                continue   # 新进榜单由「新面孔」负责提醒，不算跃升
            try:
                prank = int(pinfo.get("r"))
            except (TypeError, ValueError):
                continue
            rise = prank - v["r"]
            if rise >= HOT_RANK_MIN_JUMP:
                rises.append((rise, code, v, prank))
        rises.sort(key=lambda x: x[0], reverse=True)
        for rise, code, v, prank in rises[:HOT_RANK_TOP]:
            if _is_excluded_leader(code, v['n']):
                continue        # 统一剔除科创/北证/ST/B股，且不留去重键
            key = f"hotrank|{code}"
            if key in fired:
                log(f"人气跃升 {v['n']}({code}) 今日 {fired[key]} 已提醒，跳过")
                continue
            fired[key] = f"{now:%H:%M:%S}"
            lines.append(
                f"- {fmt_type('同花顺人气飙升')} {fmt_stock(v['n'], code)}"
                f"第{prank}名 → 第{v['r']}名"
                f"（↑{rise}位），涨幅 **{_fmt_pct(v['p'])}**"
            )
            log(f"人气飙升：{v['n']} 第{prank}→第{v['r']}名 ↑{rise}位")
            _pool_add(state, code, v['n'], v['p'], "人气跃升", now)

    # 不直接写 state：新快照随消息一起返回，由 main 在推送成功时才提交，
    # 推送失败则丢弃，下一轮用旧快照重试，避免漏报。
    return lines, "同花顺热榜", cur_codes, rank_snapshot


# ── 东方财富人气榜飙升（2026-12-29 新增）─────────────────────────────
EM_HOT_URL = "https://emappdata.eastmoney.com/stockrank/getAllCurrentList"


def fetch_em_hot_list():
    """抓取东方财富人气榜，返回 [(code6, rank), ...] 按名次升序；失败抛异常。"""
    payload = json.dumps({
        "appId": "appId01",
        "globalId": "786e4c21-70dc-435a-93bb-38ce0d5ba2aa",
        "marketType": "",
        "pageNo": 1,
        "pageSize": 100,
    }).encode("utf-8")
    req = urllib.request.Request(EM_HOT_URL, data=payload, headers={
        "User-Agent": UA,
        "Content-Type": "application/json",
        "Referer": "https://quote.eastmoney.com/",
    })
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = json.loads(resp.read().decode("utf-8", "ignore"))
    if data.get("status") != 0 or not isinstance(data.get("data"), list):
        raise ValueError(f"东财人气榜返回 status={data.get('status')}")
    out = []
    for x in data["data"]:
        if not isinstance(x, dict):
            continue
        sc = str(x.get("sc") or "").strip()
        if len(sc) < 8 or sc[:2].lower() not in ("sh", "sz", "bj"):
            continue
        try:
            rk = int(x.get("rk"))
        except (TypeError, ValueError):
            continue
        if rk > 0:
            out.append((sc[2:], rk))
    out.sort(key=lambda t: t[1])
    return out


def _em_hot_meta(codes):
    """用腾讯行情批量补 (名称, 涨跌幅)，不污染全局 SNAPSHOT_CHANGES。"""
    meta = {}
    for i in range(0, len(codes), 50):
        batch = codes[i:i + 50]
        prefixed = []
        for c in batch:
            if c[0] in "56":
                prefixed.append("sh" + c)
            elif c[0] in "48" or c.startswith("92"):
                prefixed.append("bj" + c)
            else:
                prefixed.append("sz" + c)
        try:
            raw = _http_get("https://qt.gtimg.cn/q=" + ",".join(prefixed),
                            timeout=10).decode("gbk", errors="ignore")
        except Exception as e:
            log(f"东财人气榜名称/涨幅补齐失败（不影响排名比较）：{type(e).__name__}: {e}")
            continue
        for chunk in raw.split(";"):
            if "=" not in chunk:
                continue
            var, _, val = chunk.partition("=")
            fields = val.strip().strip('"').split("~")
            if len(fields) > 32:
                c = var.strip().replace("v_", "", 1)[2:]
                meta[c] = (fields[1].strip(), _num(fields[32]))
    return meta


def run_em_hot(state, now):
    """东方财富人气榜排名跃升提醒，返回 (消息行列表, 新排名快照)。

    与 run_hot 同花顺热榜完全独立：快照存 state["em_hot_rank_prev"]，
    去重键 fired["emhotrank|{code}"]，首轮/跨日首轮只建基线；
    排名比较不额外请求行情，仅在命中跃升时批量补名称/涨幅。
    异常吞掉不影响主线；新快照由 main 在推送成功/无触发时提交。
    """
    if not EM_HOT_ENABLED:
        return [], None
    try:
        rows = fetch_em_hot_list()
    except Exception as e:
        log(f"东方财富人气榜抓取失败（不影响其它信号）：{type(e).__name__}: {e}")
        return [], None
    if not rows:
        return [], None
    pool = min(len(rows), max(EM_HOT_RANK_POOL, 1))
    cur_rank = {c: r for c, r in rows[:pool]}
    rank_snapshot = {c: {"r": r} for c, r in cur_rank.items()}
    rank_prev = state.get("em_hot_rank_prev") or {}
    if not rank_prev:
        log(f"东方财富人气榜：首轮建立基线（{len(rank_snapshot)} 只）")
        return [], rank_snapshot
    rises = []
    for code, r in cur_rank.items():
        if _is_excluded_leader(code, ""):
            continue   # 统一剔除科创/北证/B股，再参与跃升排序（名次仍按全榜）
        pinfo = rank_prev.get(code)
        if not isinstance(pinfo, dict):
            continue
        try:
            prank = int(pinfo.get("r"))
        except (TypeError, ValueError):
            continue
        jump = prank - r
        if jump >= EM_HOT_RANK_MIN_JUMP:
            rises.append((jump, code, r, prank))
    if not rises:
        return [], rank_snapshot
    rises.sort(key=lambda x: x[0], reverse=True)
    meta = _em_hot_meta([c for _, c, _, _ in rises[:EM_HOT_RANK_TOP]])
    fired = state["fired"]
    lines = []
    for jump, code, r, prank in rises[:EM_HOT_RANK_TOP]:
        key = f"emhotrank|{code}"
        if key in fired:
            log(f"东财人气飙升 {code} 今日 {fired[key]} 已提醒，跳过")
            continue
        name, pct = meta.get(code, ("", None))
        if _is_excluded_leader(code, name):
            continue        # 兜底剔除 ST/退市，且不留去重键
        fired[key] = f"{now:%H:%M:%S}"
        label = fmt_stock(name, code) if name else str(code).upper()
        lines.append(
            f"- {fmt_type('东财人气飙升')} {label}第{prank}名 → 第{r}名"
            f"（↑{jump}位），涨幅 **{_fmt_pct(pct)}**"
        )
        log(f"东财人气飙升：{name or code} 第{prank}→第{r}名 ↑{jump}位")
        if name and pct is not None:
            _pool_add(state, code, name, pct, "东财人气跃升", now)
    return lines, rank_snapshot


# 开盘啦公开移动端接口（必须 Dalvik UA；无需账号密码/登录态）
KPL_API = "https://apphq.longhuvip.com/w1/api/index.php"
KPL_UA = ("Dalvik/2.1.0 (Linux; U; Android 12; "
          "ALN-AL00 Build/W528JS)")


def _kpl_post(params, timeout=12):
    """向开盘啦公开接口发一次表单 POST，返回解析后的 JSON。"""
    data = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(KPL_API, data=data, headers={
        "User-Agent": KPL_UA,
        "Content-Type": "application/x-www-form-urlencoded",
    })
    for i in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "ignore"))
        except Exception:
            if i:
                raise
            time.sleep(0.5)


def _fmt_yi(v):
    """金额（亿元）格式化，带正负号。"""
    if v is None:
        return "-"
    try:
        return f"{float(v):+.1f}亿"
    except (TypeError, ValueError):
        return "-"


def fetch_kpl_theme_ranks():
    """开盘啦题材强度榜，返回 [(代码, 名称, 强度分, 成交额亿, 主力净额亿), ...]。

    来自公开接口 c=ZhiShuRanking&a=RealRankingInfo（无需登录），按强度分降序；
    字段 [0]代码 [1]名称 [2]强度分 [5]成交额(元) [6]主力净额(元)。
    """
    j = _kpl_post({"c": "ZhiShuRanking", "a": "RealRankingInfo",
                   "ZSType": "7", "Order": "1", "Type": "1",
                   "Index": "0", "st": "20", "apiv": "w35", "PhoneOSNew": "1"})
    out = []
    for r in (j.get("list") or []):
        if not isinstance(r, list) or len(r) < 7:
            continue
        code, name = str(r[0]).strip(), str(r[1]).strip()
        if not code or not name or "longhuvip" in name:
            continue
        strength = _num(r[2])
        amount = _num(r[5])
        main_net = _num(r[6])
        out.append((code, name, strength,
                    amount / 1e8 if amount is not None else None,
                    main_net / 1e8 if main_net is not None else None))
    return out


def fetch_kpl_sentiment():
    """开盘啦市场情绪快照：{"zt": 涨停家数, "lb": 最高连板, "hot": 情绪指标}。"""
    j = _kpl_post({"c": "HomeDingPan", "a": "ChangeStatistics",
                   "apiv": "w35", "PhoneOSNew": "1"})
    info = j.get("info") or []
    d = info[0] if isinstance(info, list) and info and isinstance(info[0], dict) else {}
    out = {}
    for key, src in (("zt", "ztjs"), ("lb", "lbgd"), ("hot", "strong")):
        v = _num(d.get(src))
        out[key] = int(v) if v is not None else None
    return out


# 开盘啦题材领涨股：直播事件候选 + 腾讯行情涨幅排序，不足时由东财同名概念补足。
# 均按 10 分钟缓存，避免同一题材每轮重复请求。
_KPL_LEADER_CACHE = {}
_KPL_EM_BOARD_MAP = {"ts": 0, "map": {}}


def _kpl_stock_meta(codes):
    """腾讯行情批量补 (名称, 涨幅%, 现价)，返回 {纯6位代码: (名称, 涨幅, 现价)}。"""
    meta = {}
    for i in range(0, len(codes), 50):
        batch = codes[i:i + 50]
        prefixed = []
        for c in batch:
            if c[0] in "56":
                prefixed.append("sh" + c)
            elif c[0] in "48" or c.startswith("92"):
                prefixed.append("bj" + c)
            else:
                prefixed.append("sz" + c)
        try:
            raw = _http_get("https://qt.gtimg.cn/q=" + ",".join(prefixed),
                            timeout=10).decode("gbk", errors="ignore")
        except Exception as e:
            log(f"开盘啦领涨股行情补齐失败（不影响题材提醒）：{type(e).__name__}: {e}")
            continue
        for chunk in raw.split(";"):
            if "=" not in chunk:
                continue
            var, _, val = chunk.partition("=")
            fields = val.strip().strip('"').split("~")
            if len(fields) > 32:
                c = var.strip().replace("v_", "", 1)[2:]
                meta[c] = (fields[1].strip(), _num(fields[32]), _num(fields[3]))
    return meta


def _kpl_em_board_map():
    """东财概念板块名 -> BK 代码（TTL 10 分钟；限流时返回空表降级）。"""
    ts = time.time()
    if _KPL_EM_BOARD_MAP["map"] and ts - _KPL_EM_BOARD_MAP["ts"] < 600:
        return _KPL_EM_BOARD_MAP["map"]
    names = {}
    for pn in (1, 2):
        try:
            url = ("https://push2.eastmoney.com/api/qt/clist/get"
                   "?pn=%d&pz=100&po=1&np=1&fltt=2&invt=2&fid=f3"
                   "&fs=m:90%%2Bt:3&fields=f12,f14" % pn)
            raw = _http_get(url, timeout=10)
            for x in ((json.loads(raw.decode("utf-8", "ignore")).get("data") or {}).get("diff") or []):
                nm = str(x.get("f14") or "").strip()
                bc = str(x.get("f12") or "").strip()
                if nm and bc:
                    names[nm] = bc
        except Exception:
            break
    if names:
        _KPL_EM_BOARD_MAP.update({"ts": ts, "map": names})
    return names


def fetch_kpl_theme_leaders(plate_code, plate_name, n=None):
    """取某开盘啦题材的前 N（默认3）领涨个股，返回 [(名称, 涨幅%, 代码, 现价), ...]。

    主源：开盘啦题材分时直播事件（c=ConceptionPoint&a=BKFenShiZhiBo，免登录），
    去重并按腾讯行情实时涨幅排序；不足 N 只时用东财同名概念板块成分股补足。
    过滤科创/北证/ST/退/B股，与已有板块领涨股口径一致。
    """
    n = n or KPL_LEADER_SHOW_N
    ts = time.time()
    cached = _KPL_LEADER_CACHE.get(str(plate_code))
    if cached and ts - cached[0] < 600:
        return cached[1]
    cands = []
    try:
        j = _kpl_post({"c": "ConceptionPoint", "a": "BKFenShiZhiBo",
                       "PlateID": str(plate_code), "apiv": "w35", "PhoneOSNew": "1"})
        _evs = j.get("list") or []
        log(f"开盘啦题材直播 {plate_name}：事件 {len(_evs)} 条，errcode={j.get('errcode')}")
        for ev in _evs[:30]:
            sc = str(ev.get("StockID") or "").strip()
            nm = str(ev.get("StockName") or "").strip()
            if not sc or _is_excluded_leader(sc, nm):
                continue
            if sc not in [c[0] for c in cands]:
                cands.append((sc, nm))
            if len(cands) >= 12:
                break
    except Exception as e:
        log(f"开盘啦题材直播抓取失败 {plate_name}：{type(e).__name__}: {e}")
    out = []
    if cands:
        meta = _kpl_stock_meta([c for c, _ in cands])
        ranked = []
        for sc, nm in cands:
            m = meta.get(sc)
            if not m or not m[0]:
                continue
            real_name, pct, price = m
            if _is_excluded_leader(sc, real_name):
                continue
            ranked.append((real_name, pct, sc, price))
        ranked.sort(key=lambda x: (x[1] if x[1] is not None else -999), reverse=True)
        out = ranked[:n]
    if len(out) < n and plate_name:
        try:
            bk_map = _kpl_em_board_map()
            bk = bk_map.get(str(plate_name).strip())
            log(f"开盘啦领涨股补足 {plate_name}：东财概念映射 {len(bk_map)} 个，匹配 {bk or '无'}")
            if bk:
                have = {x[2] for x in out}
                for nm, pct, sc, price, _score, _tag in fetch_sector_leaders(bk, SECTOR_LEADER_N):
                    if sc in have or _is_excluded_leader(sc, nm):
                        continue
                    out.append((nm, pct, sc, price))
                    have.add(sc)
                    if len(out) >= n:
                        break
        except Exception:
            pass
    out = out[:n]
    _KPL_LEADER_CACHE[str(plate_code)] = (ts, out)
    if out:
        log(f"开盘啦题材领涨股 {plate_name}：{', '.join(x[0] for x in out)}")
    else:
        log(f"开盘啦题材领涨股 {plate_name}：无可用个股（直播合格候选 {len(cands)} 只）")
    return out


def _kpl_leaders_text(plate_code, plate_name):
    """按已有板块提醒格式输出「领涨 ...」；抓取失败返回空串不影响主消息。"""
    if not KPL_LEADER_ENABLED:
        return ""
    try:
        leaders = fetch_kpl_theme_leaders(plate_code, plate_name)
    except Exception as e:
        log(f"开盘啦领涨股异常 {plate_name}：{type(e).__name__}: {e}")
        return ""
    return _join_sector_leaders(leaders) if leaders else ""


def _kpl_top_text(rows):
    """强度前三的简洁文案（含领涨股，格式与板块轮动一致）。"""
    parts = []
    for i, (code, name, strength, amount, main_net) in enumerate(rows, 1):
        s_txt = f"强度{strength:.0f}" if strength is not None else ""
        m_txt = f"主力{_fmt_yi(main_net)}" if main_net is not None else ""
        detail = "｜".join(x for x in (s_txt, m_txt) if x)
        lead = _kpl_leaders_text(code, name)
        parts.append(f"{i}.{fmt_sector(name)}" + (f"（{detail}）" if detail else "")
                     + (f"（领涨 {lead}）" if lead else ""))
    return "｜".join(parts)


def run_kpl(state, now):
    """开盘啦题材强度 + 市场情绪提醒，返回 (消息行, 数据源标签, 题材快照, 情绪快照)。

    首轮（或跨日首轮）播报一次「强度前三 + 情绪概览」建立基线；之后只在
    前三组合变化、强度排名跃升、涨停/连板/情绪指标明显变化时提醒，
    每类当天各自去重。快照由 main 在推送成功/本轮无触发时提交，失败丢弃重试。
    """
    if not KPL_ENABLED:
        return [], "", None, None
    try:
        rows = fetch_kpl_theme_ranks()
    except Exception as e:
        log(f"开盘啦题材榜抓取失败（不影响其它信号）：{type(e).__name__}: {e}")
        return [], "", None, None
    if not rows:
        return [], "", None, None
    pool = min(len(rows), max(KPL_THEME_POOL, KPL_THEME_TOP, 1))
    rows = rows[:pool]
    cur = {}
    for i, (code, name, strength, amount, main_net) in enumerate(rows, 1):
        cur[code] = {"r": i, "n": name, "s": strength, "m": main_net}
    top = rows[:max(KPL_THEME_TOP, 1)]
    top_codes = [r[0] for r in top]
    prev = state.get("kpl_prev") or {}
    fired = state["fired"]
    lines = []

    senti = None
    try:
        senti = fetch_kpl_sentiment()
    except Exception as e:
        log(f"开盘啦情绪抓取失败（不影响题材提醒）：{type(e).__name__}: {e}")

    def senti_text(s):
        if not s:
            return "-"
        zt = f"涨停{s['zt']}家" if s.get("zt") is not None else "涨停-"
        lb = f"最高{s['lb']}板" if s.get("lb") is not None else "最高连板-"
        hot = s.get("hot")
        if hot is None:
            hot_txt = "情绪-"
        elif hot >= 75:
            hot_txt = f"情绪{hot}（过热）"
        elif hot <= 25:
            hot_txt = f"情绪{hot}（冰点）"
        else:
            hot_txt = f"情绪{hot}"
        return f"{zt}｜{lb}｜{hot_txt}"

    if not prev or KPL_FORCE:   # 首轮/跨日首轮或手动强制：建基线，播报一次概览
        key = f"kplbrief|{now:%Y-%m-%d}"
        if KPL_FIRST_BRIEF and (KPL_FORCE or key not in fired):
            fired[key] = f"{now:%H:%M:%S}"
            lines.append(f"- {fmt_type('开盘啦风口')} 题材强度前三：{_kpl_top_text(top)}")
            if senti:
                lines.append(f"- {fmt_type('开盘啦情绪')} {senti_text(senti)}")
            log("开盘啦：首轮建立题材强度基线并播报概览")
        else:
            log(f"开盘啦：首轮建立题材强度基线（{len(cur)} 个题材）")
        return lines, "开盘啦", cur, (senti if senti else None)

    # 1) 强度前三组合变化（每天最多提醒一次，避免来回切换刷屏）
    top_key = f"kpltop|{now:%Y-%m-%d}"
    if top_codes and "|".join(top_codes) != "|".join(state.get("kpl_top") or []):
        if top_key not in fired:
            fired[top_key] = f"{now:%H:%M:%S}"
            lines.append(f"- {fmt_type('开盘啦风口')} 题材强度前三：{_kpl_top_text(top)}")
            log(f"开盘啦题材前三变化：{' / '.join(r[1] for r in top)}")

    # 2) 强度排名跃升 / 新进榜单
    jumps = []
    for code, info in cur.items():
        pinfo = prev.get(code)
        if not pinfo:
            if info["r"] <= KPL_NEW_RANK:
                jumps.append((pool + 1 - info["r"], code, info, None, "新进榜单"))
            continue
        try:
            prank = int(pinfo.get("r"))
        except (TypeError, ValueError):
            continue
        rise = prank - info["r"]
        if rise >= KPL_RANK_JUMP:
            jumps.append((rise, code, info, prank, f"上升{rise}位"))
    jumps.sort(key=lambda x: x[0], reverse=True)
    for rise, code, info, prank, tag in jumps[:max(KPL_JUMP_TOP, 1)]:
        key = f"kpltheme|{code}"
        if key in fired:
            continue
        fired[key] = f"{now:%H:%M:%S}"
        rank_txt = f"第{prank}名 → 第{info['r']}名" if prank else f"新进第{info['r']}名"
        strength_txt = (f"，强度 **{info['s']:.0f}**"
                        if info.get("s") is not None else "")
        lead = _kpl_leaders_text(code, info["n"])
        lines.append(
            f"- {fmt_type('开盘啦题材跃升')} {fmt_sector(info['n'])} {rank_txt}"
            f"（{tag}）{strength_txt}｜主力 {_fmt_yi(info.get('m'))}"
            + (f"（领涨 {lead}）" if lead else "")
        )
        log(f"开盘啦题材跃升：{info['n']} {rank_txt}（{tag}）")

    # 3) 市场情绪明显变化 / 情绪指标跨过热(75)、冰点(25)阈值
    ps = state.get("kpl_sentiment_prev") or {}
    if senti and ps:
        events = []
        zt, pzt = senti.get("zt"), ps.get("zt")
        if zt is not None and pzt is not None and abs(zt - pzt) >= KPL_ZT_JUMP:
            events.append(("zt", f"涨停 {pzt}→{zt}家（{zt - pzt:+d}家）"))
        lb, plb = senti.get("lb"), ps.get("lb")
        if lb is not None and plb is not None and lb - plb >= KPL_LB_JUMP:
            events.append(("lb", f"最高连板 {plb}→{lb}板（+{lb - plb}板）"))
        hot, phot = senti.get("hot"), ps.get("hot")
        if hot is not None and phot is not None:
            if phot < 75 <= hot:
                events.append(("hot", f"情绪指标 {phot}→{hot}（进入过热区）"))
            elif phot > 25 >= hot:
                events.append(("cold", f"情绪指标 {phot}→{hot}（进入冰点区）"))
        for kind, desc in events:
            key = f"kplsenti|{now:%Y-%m-%d}|{kind}"
            if key in fired:
                continue
            fired[key] = f"{now:%H:%M:%S}"
            lines.append(f"- {fmt_type('开盘啦情绪')} {desc}｜{senti_text(senti)}")
            log(f"开盘啦情绪：{desc}")

    return lines, "开盘啦", cur, (senti if senti else None)


def _commit_kpl(state, theme_snapshot, senti_snapshot):
    """推送成功/本轮无触发时提交开盘啦快照，避免失败丢弃导致反复误判。"""
    if theme_snapshot is not None:
        state["kpl_prev"] = theme_snapshot
        state["kpl_top"] = [c for c, _ in sorted(
            theme_snapshot.items(), key=lambda kv: kv[1].get("r", 999)
        )[:max(KPL_THEME_TOP, 1)]]
    if senti_snapshot is not None:
        state["kpl_sentiment_prev"] = senti_snapshot


# SECTION: 板块轮动
SECTOR_URL = ("https://push2.eastmoney.com/api/qt/clist/get"
              "?pn=1&pz={pool}&po=1&np=1&fltt=2&invt=2&fid=f3"
              "&fs=m:90%2Bt:{board_type}"
              "&fields=f12,f14,f3,f62,f104,f105,f128,f140")


def fetch_sector_ranks(board_type=None):
    """抓东方财富板块涨幅榜，返回 [(代码, 名称, 涨幅%, 主力净流入, 上涨家数, 下跌家数, 领涨股)]。
    board_type: 2=行业板块、3=题材概念板块；不传则按旧 SECTOR_TYPE 兼容。"""
    if board_type is None:
        board_type = 3 if SECTOR_TYPE == "concept" else 2
    url = SECTOR_URL.format(pool=max(SECTOR_POOL, SECTOR_TOP_N, 10),
                            board_type=board_type)
    # 东财 push2 偶发 502 / SSL 握手超时，指数退避重试 3 次提升稳定性
    raw = None
    for i in range(3):
        try:
            raw = _http_get(url, timeout=12)
            break
        except Exception:
            if i < 2:
                time.sleep(0.8 * (2 ** i))
    if raw is None:
        raise RuntimeError("板块榜单抓取重试 3 次仍失败")
    data = json.loads(raw.decode("utf-8", "ignore"))
    diff = ((data.get("data") or {}).get("diff")) or []
    out = []
    for x in diff:
        code = str(x.get("f12") or "").strip()
        name = str(x.get("f14") or "").strip()
        if not code or not name:
            continue
        out.append((code, name, _num(x.get("f3")), _num(x.get("f62")),
                    x.get("f104"), x.get("f105"),
                    str(x.get("f128") or "").strip()))
    return out


SECTOR_LEADERS_URL = ("https://push2.eastmoney.com/api/qt/clist/get"
                      "?pn=1&pz={n}&po=1&np=1&fltt=2&invt=2&fid=f3"
                      "&fs=b:{code}&fields=f12,f14,f3,f2,f6,f8,f10,f20,f24,f15,f16,f17,f18")


def _is_excluded_leader(code, name):
    """板块领涨股排除科创板、北证与 ST/退市股（创业板保留）。"""
    c = str(code or "").strip()
    n = str(name or "").strip().upper()
    if not c or "ST" in n or "退" in n:
        return True
    if c.startswith(("688", "689")):          # 科创板
        return True
    if c.startswith(("4", "8", "92")):        # 北交所（43/83/87/920 开头）
        return True
    if c.startswith(("200", "900")):          # 沪深 B 股（多数 A 股账户不可交易）
        return True
    return False


def _leader_percentile(vals, v):
    """v 在一组数值中的百分位（0~100），用于板块内横截面打分。"""
    if len(vals) < 2:
        return 50.0
    return 100.0 * sum(1 for x in vals if x < v) / (len(vals) - 1)


def _score_sector_leaders(cands):
    """四因子打分：当日强度30% + 资金量能25% + 持续性25% + 换手封板20%。
    全部用板块成分股榜一次请求里的字段算，不额外请求日K；返回带分数与标签的候选。
    """
    def arr(key, default=0.0):
        return [c["_"].get(key) if c["_"].get(key) is not None else default for c in cands]

    pcts = arr("f3")
    amounts = arr("f6")
    ratios = arr("f10")
    chg60 = arr("f24")
    pos = []
    for c in cands:
        d = c["_"]
        hi, lo, p = _num(d.get("f15")), _num(d.get("f16")), _num(d.get("f2"))
        pos.append(50.0 if not hi or not lo or hi <= lo or p is None
                   else max(0.0, min(100.0, (p - lo) / (hi - lo) * 100)))

    for i, c in enumerate(cands):
        d = c["_"]
        pct = _num(d.get("f3")) or 0.0
        amount = _num(d.get("f6")) or 0.0
        ratio = _num(d.get("f10")) or 0.0
        turn = _num(d.get("f8")) or 0.0
        mv = _num(d.get("f20")) or 0.0
        c60 = _num(d.get("f24")) or 0.0
        hi, op, p = _num(d.get("f15")), _num(d.get("f17")), _num(d.get("f2"))
        # 换手质量：8% 附近最佳，过低买不到、过高偏博弈
        turn_q = max(0.0, min(100.0, 100 - abs(turn - 8) * 8))
        score = (0.30 * _leader_percentile(pcts, pct)
                 + 0.25 * (0.7 * _leader_percentile(amounts, amount)
                           + 0.3 * _leader_percentile(ratios, ratio))
                 + 0.25 * _leader_percentile(chg60, c60)
                 + 0.20 * (0.6 * pos[i] + 0.4 * turn_q))
        if p is not None and hi and p >= hi * 0.999:
            score += 3                     # 收在当日最高，承接强
        if op is not None and hi and op < hi * 0.99:
            score += 2                     # 非一字开盘，参与度高
        else:
            score -= 8                     # 一字板买不到
        if c60 > 50:
            score -= 12                    # 60日已翻倍级涨幅，过热
        c["score"] = round(score, 1)
        c["mv"] = mv
    cands.sort(key=lambda c: c["score"], reverse=True)
    out = []
    for i, c in enumerate(cands[:SECTOR_LEADER_N]):
        pct = _num(c["_"].get("f3")) or 0.0
        if i == 0 and pct >= 3:
            tag = "情绪龙头"
        elif i == 1 and pct >= 5:
            tag = "情绪龙头"
        elif c["mv"] >= 2e10:
            tag = "容量中军"
        else:
            tag = "弹性补涨"
        out.append((c["name"], pct, c["code"], _num(c["_"].get("f2")),
                    c["score"], tag))
    return out


def fetch_sector_leaders(code, n=None):
    """查某板块内前 n 只领涨个股（剔除科创/北证/ST/B股），返回
    [(名称, 涨幅%, 代码, 现价, 评分, 标签), ...]；失败返回空列表。
    SECTOR_LEADER_MODE=score（默认）按四因子综合分；pct 为旧版纯涨幅排名。
    板块榜单 f128 只给 1 只领涨股且无涨幅，故用板块成分股榜；先多取候选再过滤。
    """
    n = n or SECTOR_LEADER_N
    try:
        url = SECTOR_LEADERS_URL.format(code=code, n=max(40, n * 10))
        raw = None
        for i in range(3):
            try:
                raw = _http_get(url, timeout=10)
                break
            except Exception:
                if i < 2:
                    time.sleep(0.6 * (2 ** i))
        if raw is None:
            return []
        diff = ((json.loads(raw.decode("utf-8", "ignore")).get("data") or {}).get("diff")) or []
        cands = []
        for x in diff:
            name = str(x.get("f14") or "").strip()
            sc = str(x.get("f12") or "").strip()
            if not name or _is_excluded_leader(sc, name):
                continue
            if SECTOR_LEADER_MODE == "score":
                # 流动性门槛：成交额≥1亿、市值50~2000亿、换手1%~20%
                amount = _num(x.get("f6")) or 0.0
                mv = _num(x.get("f20")) or 0.0
                turn = _num(x.get("f8")) or 0.0
                if amount < 1e8 or mv < 5e9 or mv > 2e11 or turn < 1 or turn > 20:
                    continue
            cands.append({"name": name, "code": sc, "_": x})
            if len(cands) >= max(30, n * 8):
                break
        if not cands:
            return []
        if SECTOR_LEADER_MODE != "score":
            return [(c["name"], _num(c["_"].get("f3")), c["code"],
                     _num(c["_"].get("f2"))) for c in cands[:n]]
        return _score_sector_leaders(cands)
    except Exception as e:
        log(f"板块领涨股抓取失败 {code}：{type(e).__name__}: {e}")
        return []


def _fmt_pct(v):
    try:
        return f"{float(v):+.2f}%"
    except (TypeError, ValueError):
        return "-"


def _fmt_price(v):
    try:
        return f"{float(v):.2f}"
    except (TypeError, ValueError):
        return "-"


def _join_sector_leaders(leaders, brief=None):
    """领涨股展示。brief=True（板块轮动消息默认）：只留名称(代码)+涨幅，去掉
    现价/评分/标签，压缩篇幅；brief=False（14:30 选股等）：保留完整评分+标签。
    兼容旧版四元组（无评分/标签），避免测试和降级路径报错。"""
    if brief is None:
        brief = SECTOR_LEADER_BRIEF
    show = leaders[:SECTOR_LEADER_SHOW_N] if brief else leaders
    parts = []
    for item in show:
        nm, pct, sc, price = item[:4]
        if brief:
            parts.append(f"{fmt_stock(nm, sc)} {_fmt_pct(pct)}")
            continue
        score, tag = (item[4], item[5]) if len(item) >= 6 else (None, "")
        txt = f"{fmt_stock(nm, sc)} 现价 **{_fmt_price(price)}**（{_fmt_pct(pct)}）"
        if score is not None:
            txt += f" 评分 **{score:.1f}**"
        if tag:
            txt += f"｜{tag}"
        parts.append(txt)
    return "、".join(parts)


def _fmt_sector_leaders(code, fallback_leader="", cache=None):
    """取板块领涨前 N（默认5，已剔除科创/北证/ST/B股）；失败时回退榜单自带的
    f128 领涨股名，并同样挡掉 ST/退市。返回可直接拼进消息的文本。"""
    leaders = None
    if cache is not None and code in cache:
        leaders = cache[code]
    else:
        leaders = fetch_sector_leaders(code, SECTOR_LEADER_N)
        if cache is not None:
            cache[code] = leaders
    if leaders:
        return _join_sector_leaders(leaders)
    name = str(fallback_leader or "").strip()
    if not name or "ST" in name.upper() or "退" in name:
        return ""
    # f128 通常只给名称；若带代码或科创标识（-U/-W），同样挡掉科创/北证
    m = re.search(r"(\d{6})", name)
    if m and _is_excluded_leader(m.group(1), name):
        return ""
    if name.upper().endswith(("-U", "-W")):
        return ""
    return fmt_stock(name)


# 行业 / 概念两套轮动的参数：数据源 t 值、state 键、提示文案、开关与强制位。
SECTOR_MODES = {
    "industry": {"board_type": 2, "prev": "sector_prev", "top": "sector_top",
                 "tag": "板块", "src": "东财", "label": "行业板块",
                 "prefix": "sector",  # 保持旧去重键兼容
                 "enabled": lambda: SECTOR_ENABLED, "force": lambda: SECTOR_FORCE},
    "concept": {"board_type": 3, "prev": "concept_prev", "top": "concept_top",
                "tag": "概念", "src": "东财", "label": "概念板块", "prefix": "concept",
                "enabled": lambda: CONCEPT_ENABLED,
                "force": lambda: SECTOR_FORCE or CONCEPT_FORCE},
}


def run_sector(state, now, mode="industry"):
    """板块轮动：涨幅前三 + 排名快速上升的板块。

    算法对齐通达信 .401 板块轮动的核心——不看绝对涨幅，看「在所有板块里的
    排名」以及「排名的位移」。本轮排名与上一轮快照比较，上升达到 SECTOR_JUMP
    即提醒；涨幅前三名单发生变化也提醒。同一板块当天只提醒一次。
    mode=industry 行业板块 / concept 题材概念，各自独立 state 快照与去重。
    返回 (消息行列表, 数据源标签, 新排名快照, 新前三代码)；快照由 main 在
    推送成功/本轮无触发时提交，失败则丢弃，下一轮重试避免漏报。
    """
    cfg = SECTOR_MODES[mode]
    if not cfg["enabled"]():
        return [], "", None, None
    try:
        rows = fetch_sector_ranks(cfg["board_type"])
    except Exception as e:
        log(f"{cfg['label']}轮动抓取失败（不影响其它信号）：{type(e).__name__}: {e}")
        return [], "", None, None

    pool = min(len(rows), max(SECTOR_POOL, SECTOR_TOP_N, 10))
    rows = rows[:pool]
    if not rows:
        return [], "", None, None

    cur = {}
    for i, (code, name, pct, flow, up, down, leader) in enumerate(rows, 1):
        cur[code] = {"r": i, "n": name, "p": pct, "l": leader}
    prev = state.get(cfg["prev"]) or {}
    fired = state["fired"]
    lines = []

    # 1) 涨幅前三：只在组合发生变化时提醒，避免每 5 分钟重复刷同一批
    top = rows[:SECTOR_TOP_N]
    top_codes = [r[0] for r in top]
    old_top = state.get(cfg["top"]) or []
    if isinstance(old_top, list):
        old_top_key = "|".join(old_top)
    else:
        old_top_key = str(old_top)
    leader_cache = {}
    if cfg["force"]() or (top_codes and "|".join(top_codes) != old_top_key):
        parts = []
        for i, (code, name, pct, flow, up, down, leader) in enumerate(top, 1):
            lead_text = _fmt_sector_leaders(code, leader, leader_cache)
            parts.append(f"{i}.{fmt_sector(name)} {_fmt_pct(pct)}"
                         + (f"（领涨 {lead_text}）" if lead_text else ""))
        lines.append(f"- {fmt_type(cfg['src'] + cfg['tag'] + '前三')} " + "｜".join(parts))
        log(f"{cfg['label']}前三变化：{' / '.join(parts)}")

    # 2) 排名跃升：与上轮快照比较，只在前 SECTOR_POOL 名内比较，过滤尾部噪声
    jumps = []
    if prev:   # 首轮（含跨日首轮）只建基线，否则会把整个涨幅榜误判成「新进榜单」
        for code, info in cur.items():
            rank = info["r"]
            pinfo = prev.get(code)
            if not pinfo:
                # 上轮不在池子里，本轮新进前 SECTOR_NEW_RANK 名才算跃升
                # （默认前20，原前50；收紧后大幅减少「新进榜单」噪声）
                if rank <= SECTOR_NEW_RANK:
                    rise = (pool + 1) - rank
                    jumps.append((rise, code, info, None, "新进榜单"))
                continue
            try:
                prank = int(pinfo.get("r"))
            except (TypeError, ValueError):
                continue
            rise = prank - rank
            if rise >= SECTOR_JUMP:
                jumps.append((rise, code, info, prank, f"上升{rise}位"))

    jumps.sort(key=lambda x: x[0], reverse=True)
    for rise, code, info, prank, desc in jumps[:SECTOR_JUMP_TOP]:
        key = f"{cfg['prefix']}|{code}"
        if key in fired:
            log(f"{cfg['tag']}跃升 {info['n']} 今日 {fired[key]} 已提醒，跳过")
            continue
        fired[key] = f"{now:%H:%M:%S}"
        arrow = f"第{prank}名 → 第{info['r']}名" if prank else f"进入第{info['r']}名"
        # 板块内涨幅前三领涨股（已剔除科创/北证/ST，含现价+涨幅），
        # 失败则回退到榜单自带的 f128 领涨股名
        lead_text = _fmt_sector_leaders(code, info["l"], leader_cache)
        lines.append(
            f"- {fmt_type(cfg['src'] + cfg['tag'] + '跃升')} {fmt_sector(info['n'])}：{arrow}（{desc}），"
            f"涨幅 **{_fmt_pct(info['p'])}**"
            + (f"，领涨 {lead_text}" if lead_text else "")
        )
        log(f"{cfg['label']}跃升：{info['n']} {arrow} {desc}，领涨 {lead_text}")
        # 把该跃升板块的领涨股累积进 14:45 强烈推荐候选池（复用已抓的 leader_cache，零新增请求）
        for item in (leader_cache.get(code) or [])[:SECTOR_LEADER_SHOW_N]:
            _pool_add(state, item[2], item[0], item[1], cfg['tag'] + "跃升", now,
                      sector=info['n'])

    new_prev = {code: {"r": info["r"], "n": info["n"], "p": info["p"]}
                for code, info in cur.items()}
    return lines, f"东方财富{cfg['label']}轮动", new_prev, top_codes


# ── 市场情绪监控：指数急跌 + 市场宽度双确认（黄灯/红灯两级）──────
def fetch_index_changes(codes=None):
    """腾讯行情一次请求批量取指数点位和涨跌幅，返回 [(名称, 点位, 涨跌幅%), ...]。
    与 fetch_prices 同源，指数代码 sh000001/sz399001/sz399006/sh000688 已实测可用。
    """
    raw_codes = codes or SENTIMENT_INDEX_CODES
    codes = [c.strip() for c in raw_codes.split(",") if c.strip()]
    if not codes:
        return []
    raw = _http_get("https://qt.gtimg.cn/q=" + ",".join(codes), timeout=10)
    out = []
    for chunk in raw.decode("gbk", "ignore").split(";"):
        if "=" not in chunk:
            continue
        _, _, val = chunk.strip().partition("=")
        f = val.strip().strip('"').split("~")
        if len(f) <= 32:
            continue
        name = f[1].strip()
        point = _num(f[3])
        chg = _num(f[32])
        if chg is None and point:
            prev = _num(f[4])
            if prev:
                chg = (point / prev - 1) * 100
        if name and point and chg is not None:
            out.append((name, point, chg))
    return out


def _limit_threshold(code, name):
    """按板块判断涨跌停幅度：主板10%、创业/科创20%、北证30%、ST 5%（经验口径）"""
    plain = code[2:] if code[:2].isalpha() else code
    if "ST" in name.upper() or "退" in name:
        return 5.0
    if plain.startswith(("30", "688", "689")):
        return 20.0
    if plain.startswith(("4", "8", "92")):
        return 30.0
    return 10.0


def _breadth_page(pn):
    """东财全市场列表一页（带退避重试），字段 f12 代码 / f14 名称 / f3 涨跌幅"""
    url = ("https://push2.eastmoney.com/api/qt/clist/get"
           f"?pn={pn}&pz=100&po=1&np=1&fltt=2&invt=2&fid=f12"
           "&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
           "&fields=f12,f14,f3")
    for i in range(3):
        try:
            raw = _http_get(url, timeout=12,
                            extra_headers={"Referer": "https://quote.eastmoney.com/"})
            d = json.loads(raw.decode("utf-8", "ignore"))
            return (d.get("data") or {}).get("diff") or []
        except Exception:
            if i < 2:
                time.sleep(0.6 * (2 ** i))
    return []


def fetch_market_breadth():
    """全市场涨跌家数、涨跌停家数，返回统计 dict；限流/样本不足返回 None。"""
    up = down = flat = limit_up = limit_down = 0
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            futures = [ex.submit(_breadth_page, pn) for pn in range(1, 61)]
            for fut in concurrent.futures.as_completed(futures):
                try:
                    diff = fut.result()
                except Exception:
                    continue
                for x in diff:
                    pct = _num(x.get("f3"))
                    if pct is None:
                        continue
                    if pct > 0:
                        up += 1
                    elif pct < 0:
                        down += 1
                    else:
                        flat += 1
                    th = _limit_threshold(str(x.get("f12") or ""), str(x.get("f14") or ""))
                    if pct >= th - 0.2:
                        limit_up += 1
                    elif pct <= -(th - 0.2):
                        limit_down += 1
    except Exception as e:
        log(f"市场宽度抓取异常：{type(e).__name__}: {e}")
        return None
    total = up + down + flat
    if total < 2000:
        log(f"市场宽度样本仅 {total} 只，疑似限流，本轮跳过宽度判定")
        return None
    return {"up": up, "down": down, "flat": flat, "total": total,
            "limit_up": limit_up, "limit_down": limit_down,
            "ratio": (up / down) if down else 0.0}


def judge_market_sentiment(index_changes, breadth, fast_drops=None):
    """纯函数：返回 (级别, 触发原因列表)。级别 '' / 'yellow' / 'red'。
    红灯须双确认——指数重挫同时宽度恶化，或宽度本身进入极端冰点，避免单指标误报。
    """
    reasons_y, reasons_r = [], []
    worst = min((x[2] for x in index_changes), default=0.0)
    if worst <= SENTIMENT_INDEX_WARN:
        reasons_y.append("指数跌幅")
    if any(d <= SENTIMENT_FAST_DROP for d in (fast_drops or [])):
        reasons_y.append("5分钟急跌")
    breadth_yellow = 0
    if breadth:
        if breadth["up"] < SENTIMENT_UP_WARN:
            reasons_y.append("上涨家数偏少")
            breadth_yellow += 1
        if breadth["ratio"] < SENTIMENT_RATIO_WARN:
            reasons_y.append("涨跌比转弱")
            breadth_yellow += 1
        if breadth["limit_down"] > SENTIMENT_LIMIT_DOWN_WARN:
            reasons_y.append("跌停扩散")
            breadth_yellow += 1
        if breadth["up"] < SENTIMENT_UP_RED or breadth["ratio"] < SENTIMENT_RATIO_RED:
            reasons_r.append("宽度冰点")
        if breadth["limit_down"] > SENTIMENT_LIMIT_DOWN_RED:
            reasons_r.append("跌停潮")
    index_red = worst <= SENTIMENT_INDEX_RED
    if ((index_red and (reasons_r or breadth_yellow >= 2 or breadth is None))
            or (breadth is not None and len(reasons_r) >= 2)):
        return "red", (reasons_r or ["指数重挫且宽度恶化"])
    if reasons_y:
        return "yellow", reasons_y
    return "", []


def run_market_sentiment(state, now):
    """市场情绪主流程：抓指数 + 宽度（带 TTL 缓存）、判定分级、按日去重。
    直接更新 state 的三个字段，异常吞掉不影响价格/分时主线。
    """
    if not MARKET_SENTIMENT_ENABLED and not MARKET_SENTIMENT_FORCE:
        return [], ""
    try:
        index_changes = fetch_index_changes()
        if not index_changes:
            log("市场情绪：指数行情未取到，本轮跳过")
            return [], ""
        # 5 分钟急跌：与同日上一轮点位比较（跨日由 load_state 清空）
        today = now.strftime("%Y-%m-%d")
        prev = state.get("sentiment_index_hist") or {}
        drops = []
        for name, point, _ in index_changes:
            old = prev.get(name)
            if isinstance(old, (int, float)) and old > 0 and point > 0:
                drops.append((point / old - 1) * 100)
        new_hist = {name: point for name, point, _ in index_changes}

        # 全市场宽度较重，TTL 分钟内复用缓存；但指数触及红灯阈值时强制刷新，
        # 避免暴跌已经发生却还拿 10 分钟前的宽度做「双确认」，把红灯误压成黄灯。
        cache = state.get("sentiment_breadth_cache") or {}
        breadth = None
        ts = cache.get("ts")
        index_red = any(c <= SENTIMENT_INDEX_RED for _, _, c in index_changes)
        if (not index_red and not MARKET_SENTIMENT_FORCE
                and isinstance(ts, (int, float))
                and time.time() - ts <= SENTIMENT_BREADTH_TTL * 60):
            breadth = cache.get("data")
        if breadth is None:
            breadth = fetch_market_breadth()
            if breadth:
                cache = {"ts": time.time(), "data": breadth}

        level, reasons = judge_market_sentiment(index_changes, breadth, drops)
        fired = state.get("sentiment_fired") or {}
        if fired.get("date") != today:
            fired = {"date": today, "level": ""}
        rank = {"": 0, "yellow": 1, "red": 2}
        log(f"市场情绪：{'、'.join(f'{n} {c:+.2f}%' for n, _, c in index_changes)}"
            + (f"；上涨 {breadth['up']}/下跌 {breadth['down']}，跌停 {breadth['limit_down']}"
               if breadth else "；宽度不可用")
            + f"；判定 {level or '正常'}（{','.join(reasons) if reasons else '无'}）")
        state["sentiment_index_hist"] = new_hist
        state["sentiment_breadth_cache"] = cache
        state["sentiment_fired"] = fired
        if not level or rank[level] <= rank.get(fired.get("level", ""), 0):
            return [], "腾讯指数/东财宽度"
        fired["level"] = level

        label = "红灯·恐慌" if level == "red" else "黄灯·转弱"
        label_tone = "negative" if level == "red" else "neutral"
        idx_txt = "、".join(f"{n} {fmt_sentiment_pct(c)}" for n, _, c in index_changes)
        reasons_txt = "、".join(fmt_sentiment_reason(r) for r in reasons)
        msg = (f"- {fmt_tone('腾讯/东财市场情绪' + label, label_tone)} "
               f"{fmt_tone('主要指数：', 'neutral')}{idx_txt} "
               f"{fmt_tone('；触发：', 'neutral')}{reasons_txt}")
        if breadth:
            ratio = breadth["ratio"]
            ratio_tone = "positive" if ratio >= 1.2 else ("negative" if ratio < 0.8 else "neutral")
            up_tone = _count_tone(breadth["up"], True,
                                  SENTIMENT_UP_WARN * 2, SENTIMENT_UP_RED)
            down_tone = _count_tone(breadth["down"], False,
                                    SENTIMENT_UP_RED, SENTIMENT_UP_WARN * 2)
            lu_tone = _count_tone(breadth["limit_up"], True, 50, 10)
            ld_tone = _count_tone(breadth["limit_down"], False, 10, SENTIMENT_LIMIT_DOWN_WARN)
            msg += (
                f"{fmt_tone('；全市场上涨', 'neutral')} "
                f"{fmt_tone(str(breadth['up']), up_tone)} "
                f"{fmt_tone('/ 下跌', 'neutral')} "
                f"{fmt_tone(str(breadth['down']), down_tone)} "
                f"{fmt_tone('（涨跌比', 'neutral')} "
                f"{fmt_tone(f'{ratio:.2f}', ratio_tone)}"
                f"{fmt_tone('），涨停', 'neutral')} "
                f"{fmt_tone(str(breadth['limit_up']), lu_tone)} "
                f"{fmt_tone('/ 跌停', 'neutral')} "
                f"{fmt_tone(str(breadth['limit_down']), ld_tone)}"
                f"{fmt_tone('）', 'neutral')}"
            )
        return [msg], "腾讯指数/东财宽度"
    except Exception as e:
        log(f"市场情绪检查异常（不影响其它信号）：{type(e).__name__}: {e}")
        return [], ""


# ── 盘后/事件类提醒（监控股龙虎榜 + 公告/业绩预告/解禁 + 涨停摘要）──
def _codes6(rules):
    """把监控清单里的代码统一成纯 6 位（去 sh/sz 前缀、去重复）。"""
    out = []
    for r in rules:
        c = str(r.get("code") or "").strip().lower()
        c = c[-6:] if len(c) > 6 and c[:2] in ("sh", "sz", "bj") else c
        if len(c) == 6 and c.isdigit() and c not in out:
            out.append(c)
    return out


def _em_dc_get(report, columns="ALL", filt=None, sort=None, order="-1", size=50):
    """东方财富数据中心通用查询，返回 data 列表；失败抛异常由上层吞掉降级。"""
    params = {"reportName": report, "columns": columns, "pageSize": str(size),
              "source": "WEB", "client": "WEB"}
    if filt:
        params["filter"] = filt
    if sort:
        params["sortColumns"] = sort
        params["sortTypes"] = order
    url = ("https://datacenter-web.eastmoney.com/api/data/v1/get?"
           + urllib.parse.urlencode(params))
    for i in range(2):
        try:
            j = json.loads(_http_get(url, timeout=12,
                                     extra_headers={"Referer": "https://data.eastmoney.com/"}
                                     ).decode("utf-8", "ignore"))
            if not j.get("success"):
                msg = str(j.get("message") or "")
                if "返回数据为空" in msg or "无数据" in msg:
                    return []   # 没有符合条件的记录属正常，不当异常刷日志
                raise ValueError(msg or "接口返回失败")
            return (j.get("result") or {}).get("data") or []
        except Exception:
            if i:
                raise
            time.sleep(0.5)
    return []


def _em_code_filter(codes6, col="SECURITY_CODE"):
    q = '"'
    return f"({col} in ({','.join(q + c + q for c in codes6)}))"


def fetch_lhb_for_codes(codes6):
    """监控股最新一期龙虎榜，返回 (交易日 YYYY-MM-DD, [(code, name, 净买亿, 理由), ...])。

    只取最新 TRADE_DATE 那一批（盘后当天出当天，次日早晨可补发前一日），
    同一只票多条上榜理由合并成一条，净买额取最大值。
    """
    rows = _em_dc_get("RPT_DAILYBILLBOARD_DETAILSNEW", columns="ALL",
                      filt=_em_code_filter(codes6), sort="TRADE_DATE", size=100)
    if not rows:
        return "", []
    latest = max(str(r.get("TRADE_DATE") or "")[:10] for r in rows)
    merged = {}
    for r in rows:
        if str(r.get("TRADE_DATE") or "")[:10] != latest:
            continue
        code = str(r.get("SECURITY_CODE") or "").strip()
        if code not in codes6:
            continue
        net = _num(r.get("BILLBOARD_NET_AMT"))
        net_yi = net / 1e8 if net is not None else None
        why = str(r.get("EXPLANATION") or "").strip()
        item = merged.get(code)
        if item is None:
            merged[code] = {"code": code, "name": str(r.get("SECURITY_NAME_ABBR") or code),
                            "net": net_yi, "reasons": [why] if why else []}
        else:
            if net_yi is not None and (item["net"] is None or abs(net_yi) > abs(item["net"])):
                item["net"] = net_yi
            if why and why not in item["reasons"]:
                item["reasons"].append(why)
    out = []
    for code in codes6:
        if code in merged:
            m = merged[code]
            out.append((code, m["name"], m["net"], "；".join(m["reasons"][:2])))
    return latest, out


def fetch_ann_for_codes(codes6, now):
    """监控股最新公告（东财公告流），返回 [{art_code, code, name, date, title, cat}, ...]。"""
    cutoff = (now - timedelta(days=ANN_LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    url = ("https://np-anotice-stock.eastmoney.com/api/security/ann"
           "?sr=-1&page_size=50&page_index=1&ann_type=A&client_source=web&stock_list="
           + ",".join(codes6))
    j = json.loads(_http_get(url, timeout=12,
                             extra_headers={"Referer": "https://data.eastmoney.com/"}
                             ).decode("utf-8", "ignore"))
    out, seen = [], set()
    for x in (j.get("data") or {}).get("list") or []:
        art = str(x.get("art_code") or "")
        date = str(x.get("notice_date") or "")[:10]
        if not art or art in seen or date < cutoff:
            continue
        cs = x.get("codes") or []
        hit = next((str(c.get("stock_code") or "") for c in cs
                    if str(c.get("stock_code") or "") in codes6), None)
        if not hit:
            continue
        seen.add(art)
        cols = x.get("columns") or []
        cat = str(cols[0].get("column_name") or "") if cols else ""
        out.append({"art_code": art, "code": hit,
                    "name": str(x.get("title") or "").split(":")[0].strip(),
                    "date": date, "title": str(x.get("title") or "").strip(), "cat": cat})
        if len(out) >= ANN_MAX_LINES:
            break
    return out


def fetch_predict_for_codes(codes6, now):
    """监控股近期业绩预告（东财），同一次预告只保留「归母净利润」口径。"""
    cutoff = (now - timedelta(days=ANN_LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    filt = (_em_code_filter(codes6)
            + f"(NOTICE_DATE>='{cutoff}')")
    rows = _em_dc_get("RPT_PUBLIC_OP_NEWPREDICT", columns="ALL", filt=filt,
                      sort="NOTICE_DATE", size=100)
    net_rows = [r for r in rows if "归属于上市公司股东的净利润" in str(r.get("PREDICT_FINANCE") or "")]
    rows = net_rows or rows
    out, seen = [], set()
    for r in rows:
        code = str(r.get("SECURITY_CODE") or "")
        date = str(r.get("NOTICE_DATE") or "")[:10]
        key = (code, date, str(r.get("REPORT_DATE") or "")[:10])
        if code not in codes6 or key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out[:ANN_MAX_LINES]


def fetch_lift_for_codes(codes6, now):
    """监控股未来 LIFT_AHEAD_DAYS 天内的限售解禁（东财）。"""
    today = now.strftime("%Y-%m-%d")
    end = (now + timedelta(days=LIFT_AHEAD_DAYS)).strftime("%Y-%m-%d")
    filt = (_em_code_filter(codes6)
            + f"(FREE_DATE>='{today}')(FREE_DATE<='{end}')")
    rows = _em_dc_get("RPT_LIFT_STAGE", columns="ALL", filt=filt,
                      sort="FREE_DATE", order="1", size=20)
    return [r for r in rows if str(r.get("SECURITY_CODE") or "") in codes6][:5]


def run_event_alerts(state, now, rules, force=False):
    """监控股事件类提醒：龙虎榜 + 公告/业绩预告/解禁，返回 (消息行, 数据源标签)。

    每条按稳定键写入 state['fired']；调用方在钉钉推送失败时回滚 fired，
    保证不漏报也不重复。单类接口异常不影响其它类别。
    """
    codes6 = _codes6(rules)
    if not codes6:
        return [], ""
    fired = state["fired"]
    lines, sources = [], []

    def add_line(src, text, key):
        if key in fired:
            log(f"{src} {key} 今日/本期已提醒，跳过")
            return
        fired[key] = f"{now:%H:%M:%S}"
        lines.append(f"- {fmt_type(src)} {text}")
        if src not in sources:
            sources.append(src)

    if LHB_ENABLED:
        try:
            trade_date, rows = fetch_lhb_for_codes(codes6)
            for code, name, net, why in rows:
                amt = f"**{net:+.2f}亿**" if net is not None else "净额-"
                day = "" if trade_date == now.strftime("%Y-%m-%d") else f"{trade_date} "
                add_line("东财龙虎榜",
                         f"{fmt_stock(name, code)} {day}净买 {amt}"
                         + (f"（{why}）" if why else ""),
                         f"lhb|{trade_date}|{code}")
            log(f"东财龙虎榜：最新 {trade_date or '-'}，监控股命中 {len(rows)} 只")
        except Exception as e:
            log(f"监控股龙虎榜抓取失败（不影响其它信号）：{type(e).__name__}: {e}")

    if ANN_ENABLED:
        try:
            for a in fetch_ann_for_codes(codes6, now):
                day = "" if a["date"] == now.strftime("%Y-%m-%d") else f"{a['date']} "
                title = a["title"]
                if a["name"] and title.startswith(a["name"] + ":"):
                    title = title[len(a["name"]) + 1:]
                tag = f"【{a['cat']}】" if a["cat"] else ""
                add_line("东财公告",
                         f"{fmt_stock(a['name'] or a['code'], a['code'])} {day}{tag}{title}",
                         f"ann|{a['art_code']}")
        except Exception as e:
            log(f"监控股公告抓取失败（不影响其它信号）：{type(e).__name__}: {e}")

        try:
            for r in fetch_predict_for_codes(codes6, now):
                code = str(r.get("SECURITY_CODE") or "")
                name = str(r.get("SECURITY_NAME_ABBR") or code)
                date = str(r.get("NOTICE_DATE") or "")[:10]
                ptype = str(r.get("PREDICT_TYPE") or "业绩预告")
                lo, hi = _num(r.get("ADD_AMP_LOWER")), _num(r.get("ADD_AMP_UPPER"))
                amp = ""
                if lo is not None and hi is not None:
                    amp = f"，同比 {lo:+.1f}%~{hi:+.1f}%"
                elif lo is not None:
                    amp = f"，同比 {lo:+.1f}%"
                add_line("东财业绩预告",
                         f"{fmt_stock(name, code)} {date} {ptype}{amp}",
                         f"predict|{code}|{date}|{r.get('REPORT_DATE')}")
        except Exception as e:
            log(f"监控股业绩预告抓取失败（不影响其它信号）：{type(e).__name__}: {e}")

        try:
            for r in fetch_lift_for_codes(codes6, now):
                code = str(r.get("SECURITY_CODE") or "")
                name = str(r.get("SECURITY_NAME_ABBR") or code)
                date = str(r.get("FREE_DATE") or "")[:10]
                cap = _num(r.get("LIFT_MARKET_CAP"))
                cap_txt = f"约 {cap / 1e4:.1f}亿" if cap is not None else "-"
                ratio = _num(r.get("TOTALSHARES_RATIO"))
                ratio_txt = f"（占总股本 {ratio * 100:.2f}%）" if ratio is not None else ""
                add_line("东财限售解禁",
                         f"{fmt_stock(name, code)} {date} 解禁 {cap_txt}{ratio_txt}",
                         f"lift|{code}|{date}|{r.get('LIFT_MARKET_CAP')}")
        except Exception as e:
            log(f"监控股限售解禁抓取失败（不影响其它信号）：{type(e).__name__}: {e}")

    return lines, "＋".join(sources)


def _em_zt_pool(kind, date8):
    """东财涨停池/炸板池，返回 (总数, pool 列表)。kind: ZT / ZB。"""
    api = "getTopicZTPool" if kind == "ZT" else "getTopicZBPool"
    url = ("https://push2ex.eastmoney.com/" + api
           + "?ut=7eea3edcaed734bea9cbfc24409ed989&dpt=wz.ztzt"
           + f"&Pageindex=0&pagesize=200&sort=fbt%3Aasc&date={date8}")
    j = json.loads(_http_get(url, timeout=12,
                             extra_headers={"Referer": "https://data.eastmoney.com/"}
                             ).decode("utf-8", "ignore"))
    d = j.get("data") or {}
    pool = d.get("pool") or []
    return int(d.get("tc") or len(pool)), pool


def _ths_zt_themes(date8, top_n):
    """同花顺涨停池的「reason_type」题材标签统计，失败返回空列表不中断摘要。"""
    url = ("https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool"
           "?page=1&limit=100&field=199112,10,9001,330323,330324,330325,9002,330329,"
           "133971,133970,1968584,3475914,9003,9004&filter=HS,GEM2STAR"
           f"&order_field=330324&order_type=0&date={date8}")
    j = json.loads(_http_get(url, timeout=10,
                             extra_headers={"Referer": "https://data.10jqka.com.cn/"}
                             ).decode("utf-8", "ignore"))
    counts = {}
    for x in (j.get("data") or {}).get("info") or []:
        for tag in str(x.get("reason_type") or "").replace("、", "+").split("+"):
            tag = tag.strip()
            if tag:
                counts[tag] = counts.get(tag, 0) + 1
    return [k for k, _ in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:top_n]]


def run_zt_summary(state, now):
    """涨停/炸板/连板摘要，每天按 ZT_SUMMARY_TIMES 推两次（默认 11:30、14:45）。

    一次汇总成一条并入「其它提醒」，避免盘中逐条刷屏；按日期+时点去重，
    推送失败时由主流程回滚 fired 键，下一轮补发。
    """
    if not ZT_SUMMARY_ENABLED:
        return [], ""
    fired = state["fired"]
    today = now.strftime("%Y-%m-%d")
    hit_slot = ""
    for raw in ZT_SUMMARY_TIMES.split(","):
        slot = raw.strip()
        try:
            hh, mm = (int(x) for x in slot.split(":"))
        except (ValueError, AttributeError):
            continue
        start = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if start <= now <= start + timedelta(minutes=ZT_SUMMARY_WINDOW):
            if f"ztsummary|{today}|{slot}" not in fired:
                hit_slot = slot
            break
    if not hit_slot:
        return [], ""

    date8 = now.strftime("%Y%m%d")
    zt_n, zt_pool = _em_zt_pool("ZT", date8)
    zb_n, _ = _em_zt_pool("ZB", date8)
    total = zt_n + zb_n
    rate = f"{zb_n / total * 100:.0f}%" if total else "-"
    lbs = [int(_num(x.get("lbc")) or 1) for x in zt_pool]
    max_lb = max(lbs) if lbs else 0
    multi = sum(1 for v in lbs if v >= 2)
    # 涨停/炸板家数与连板高度保持全市场统计口径，仅列举的代表个股
    # 统一剔除科创/北证/ST/B股（与板块领涨股、人气榜同口径）。
    show_pool = [x for x in zt_pool
                 if not _is_excluded_leader(str(x.get("c") or ""), str(x.get("n") or ""))]
    top_names = sorted(
        show_pool,
        key=lambda x: (int(_num(x.get("lbc")) or 1), _num(x.get("fund")) or 0),
        reverse=True)[:3]
    top_txt = "、".join(f"{str(x.get('n') or '').replace(' ', '')}"
                       f"({int(_num(x.get('lbc')) or 1)}板)" for x in top_names)
    themes = []
    try:
        themes = _ths_zt_themes(date8, ZT_SUMMARY_THEMES)
    except Exception as e:
        log(f"同花顺涨停原因统计失败（不影响摘要）：{type(e).__name__}: {e}")

    line = (f"- {fmt_type('东财涨停摘要')} {hit_slot}｜涨停 **{zt_n}家** / 炸板 **{zb_n}家**"
            f"（炸板率 {rate}）｜最高 {max_lb}连板"
            + (f"：{top_txt}" if top_txt else "")
            + f"｜2连板及以上 {multi}家"
            + (f"｜热门题材：{'、'.join(themes)}" if themes else ""))
    fired[f"ztsummary|{today}|{hit_slot}"] = f"{now:%H:%M:%S}"
    log(f"东财涨停摘要：涨停 {zt_n} / 炸板 {zb_n}，最高 {max_lb} 连板，题材 {'、'.join(themes)}")
    return [line], "东财涨停池" + ("＋同花顺涨停池" if themes else "")


def run_post_close(now):
    """盘后分支（cron 交易日 17:30）：只跑监控股龙虎榜 + 公告/业绩预告/解禁。

    与盘中 50 轮完全隔离，不抓分钟线、不跑买卖信号，耗时约 10-20 秒。
    若当天龙虎榜尚未发布，次日盘中事件检查仍会按最新交易日补发一次。
    """
    rules = load_rules(RULES_RAW)
    if not rules:
        log("盘后事件检查：监控清单为空，退出")
        return 0
    state = load_state()
    fired_before = dict(state["fired"])
    lines, src = run_event_alerts(state, now, rules, force=True)
    if not lines:
        log("盘后事件检查：无新增提醒")
        save_state(state)
        return 0
    text = (f"### {DINGTITLE}\n\n"
            + "\n".join(lines)
            + f"\n\n> 数据源：{src or '东方财富'}｜{now:%Y-%m-%d %H:%M:%S} (UTC+8)")
    if KEYWORD and KEYWORD not in text:
        text += f"\n\n<!-- {KEYWORD} -->"
    ok = send_dingtalk(DINGTITLE, text)
    if ok:
        log(f"盘后事件推送成功，共 {len(lines)} 条告警")
    else:
        state["fired"] = fired_before
        log("盘后事件推送失败，已回滚去重键，下一轮重试")
    save_state(state)
    return 0 if ok else 1


def run_auction(now, state):
    """早盘集合竞价选股：仅在 AUCTION_TIME 附近 ±3 分钟那轮执行，每天一次。

    用 fired 里的 `auction|日期` 键按日去重；抓取失败/推送失败都不标记，
    下一轮会重试。任何异常都吞掉，绝不影响价格/分时主线。
    返回 (消息行列表, 数据源标签)。
    """
    if not AUCTION_ENABLED and not AUCTION_FORCE:
        return [], ""
    if not AUCTION_FORCE:
        try:
            hh, mm = (int(x) for x in AUCTION_TIME.split(":"))
            target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if abs((now - target).total_seconds()) > 180:
                return [], ""
        except Exception:
            return [], ""
    day_key = f"auction|{now:%Y-%m-%d}"
    if not AUCTION_FORCE and day_key in state["fired"]:
        return [], ""      # 今天已经推送过竞价选股

    log(f"启动集合竞价选股（高开 {stock_picker.AUCTION_RISE_MIN}~"
        f"{stock_picker.AUCTION_RISE_MAX}%、量比≥{stock_picker.AUCTION_VOL_RATIO_MIN}、"
        f"竞价额≥{stock_picker.AUCTION_AMOUNT_MIN:.0f}万、"
        f"市值50-2000亿，剔除ST/科创/北证）…")
    try:
        hits, stats = stock_picker.pick_auction()
    except Exception as e:
        log(f"集合竞价选股异常（不影响其它信号）：{type(e).__name__}: {e}")
        return [], ""
    log(f"竞价选股完成：全市场 {stats.get('total', '?')} → 市值 "
        f"{stats.get('after_mv', '?')} → 高开 {stats.get('after_rise', '?')} → "
        f"放量 {stats.get('after_ratio', '?')} → 竞价额 {stats.get('after_amount', '?')}，"
        f"命中 {len(hits)} 只")

    # 抓到就标记当天已执行（推送成功与否由 main 的 fired 快照回滚兜底）
    state["fired"][day_key] = f"{now:%H:%M:%S}"
    lines = []
    if not hits:
        lines.append(f"- {fmt_type('东财竞价选股')}：今日无标的符合竞价放量高开条件")
        return lines, "东财竞价快照"

    for h in hits:
        if _is_excluded_leader(h['code'], h['name']):
            continue
        lines.append(
            f"- {fmt_type('东财竞价选股')} {fmt_stock(h['name'], h['code'])}"
            f"竞价高开 **{h['auction_rise']:+.2f}%**，量比 {h['vol_ratio']:.2f}，"
            f"竞价额 {h['amount_wan']}万，流通市值 {h['mv_yi']}亿"
        )
    return lines, "东财竞价快照"


def run_picker(now, state):
    """按时间窗口决定是否执行全市场选股，返回 (消息行列表, 数据源标签)。
    仅在 PICKER_ENABLED=1 且（命中 PICKER_TIME 附近 ±3 分钟 或 PICKER_FORCE）时运行。
    命中结果会交给 run_auto_add 做连续入选追踪；任何异常都吞掉，绝不影响主线。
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

    log("启动全市场选股（日线突破+回踩，市值50-2000亿，剔除连续三年亏损，按RPS取前N）…")
    try:
        hits, stats = stock_picker.pick()
    except Exception as e:
        log(f"全市场选股异常（不影响价格/分时监控）：{type(e).__name__}: {e}")
        return [], ""
    log(f"选股完成：{stats.get('after_loss', '?')} 只扫描，突破/回踩命中 {len(hits)} 只，"
        f"RPS 跃升 {len(stats.get('rise_hits') or [])} 只，"
        f"RPS强势区间 {len(stats.get('rps_leader_hits') or [])} 只")

    # 连续入选追踪 + 自动加入监控（异常不影响选股展示）
    lines = []
    try:
        added = run_auto_add(hits, state, now)
        lines.extend(added)
    except Exception as e:
        log(f"选股连续追踪异常（不影响选股展示）：{type(e).__name__}: {e}")

    rise_hits = stats.get("rise_hits") or []
    leader_hits = stats.get("rps_leader_hits") or []
    if not hits and not rise_hits and not leader_hits:
        lines.append(f"- {fmt_type('东财全市场选股')}：今日无标的命中突破/回踩条件"
                     + ("（RPS 跃升/强势区间已关闭）"
                        if not stock_picker.RPS_RISE_ENABLED and not stock_picker.RPS_LEADER_ENABLED else ""))
        return lines, "东财日K线"

    for h in hits:
        if _is_excluded_leader(h['code'], h['name']):
            continue
        detail = ("当日放量突破" if h["signal"] == "突破"
                  else "突破后第 %s 天回踩" % h["days"])
        rps = h.get("rps")
        rps_s = f"，RPS **{rps}**" if rps is not None else ""
        type_label = fmt_type(f"东财选股·{h['signal']}")
        lines.append(
            f"- {type_label} {fmt_stock(h['name'], h['code'])}"
            f"现价 **{h['price']:.2f}**，突破位 {h['level']:.2f}，{detail}{rps_s}"
        )

    # 第二组：RPS 排名跃升最快（与突破/回踩相互独立，可同时命中）
    if rise_hits:
        lookback = stock_picker.RPS_RISE_LOOKBACK
        lines.append(f"- {fmt_type('东财选股·RPS跃升')}（近{lookback}个交易日相对强度排名上升最快）：")
        for h in rise_hits:
            if _is_excluded_leader(h['code'], h['name']):
                continue
            lines.append(
                f"  - {fmt_stock(h['name'], h['code'])}现价 **{h['price']:.2f}**，"
                f"RPS {h['rps_prev']} → **{h['rps_now']}**（↑{h['rise']}位）"
            )

    # 第三组：RPS 强势但不过热的次强区间（原前10名改造，与上面两组独立）
    if leader_hits:
        lo, hi = stock_picker.RPS_BAND_MIN, stock_picker.RPS_BAND_MAX
        lines.append(
            f"- {fmt_type(f'东财选股·RPS强势区间 {lo}~{hi-1}（{len(leader_hits)}只）')}"
            f"（全市场过去 {stock_picker.RPS_PERIOD} 日相对强度排名 {lo}~{hi-1}、"
            f"分数最低的 {len(leader_hits)} 只；RPS≥{hi} 算过热已剔除；"
            "已剔除ST/科创/北证/连续三年亏损，市值50-2000亿）："
        )
        for i, h in enumerate(leader_hits, 1):
            if _is_excluded_leader(h['code'], h['name']):
                continue
            lines.append(
                f"  - {i}. {fmt_stock(h['name'], h['code'])}"
                f"现价 **{h['price']:.2f}**，RPS **{h['rps']}**，"
                f"{stock_picker.RPS_PERIOD}日涨幅 **{h['chg']:+.1f}%**"
            )
    return lines, "东财日K线"


# SECTION: main
def _signal_grade(rec):
    """判断一条信号的强弱档：返回 '黄金' 或 '普通'。
    强=黄金买点（含历史「超强买点」）、过中线过滤的卖点（展示为黄金卖点）；
    普通=普通买点(★买/准备买入/低吸买点等)、跌破阻力线普通卖点。"""
    side, name = rec.get("side"), canon_signal_name(rec.get("signal"))
    if side == "sell":
        return "普通" if name == NORMAL_SELL_NEW_NAME else "黄金"
    return "黄金" if name in STRONG_BUY_SIGNAL_NAMES else "普通"


def _is_trading_day(d):
    """判断是否为 A 股交易日：周一~周五且不在法定节假日休市表。"""
    if d.weekday() >= 5:
        return False
    if d.year > 2027:
        log(f"警告：{d.year} 年 A 股休市表尚未更新，暂按周一~周五判断交易日")
    return d.strftime("%Y-%m-%d") not in A_SHARE_HOLIDAYS


def _next_trading_day(d, max_days=15):
    """返回 d 之后的第一个交易日（最多向后找 max_days 天）；找不到返回 None。"""
    cur = d + timedelta(days=1)
    for _ in range(max_days):
        if _is_trading_day(cur):
            return cur
        cur += timedelta(days=1)
    return None


def _is_last_trading_day_of_period(report_type, now):
    """周报/月报只在「本周/本月最后一个交易日」当天输出。
    口径：今天必须是交易日，且下一个交易日已跨周(weekly)或跨月(monthly)；
    这样周五休市时周报自动提前到周四，月末最后一天休市时月报提前到最后交易日。
    """
    today = now.date()
    if not _is_trading_day(today):
        log(f"今天 {today} 非 A 股交易日，跳过{report_type} 报告")
        return False
    nxt = _next_trading_day(today)
    if nxt is None:
        log("无法确定下一个交易日，跳过报告以免漏发或重复")
        return False
    if report_type == "weekly":
        same_week = (today.isocalendar()[0], today.isocalendar()[1]) == (
            nxt.isocalendar()[0], nxt.isocalendar()[1])
        if same_week:
            log(f"下个交易日 {nxt} 仍在本周，周报顺延至本周最后交易日")
            return False
    elif report_type == "monthly":
        if (nxt.year, nxt.month) == (today.year, today.month):
            log(f"下个交易日 {nxt} 仍在本月，月报顺延至本月最后交易日")
            return False
    return True


def _report_period_range(report_type, now):
    """返回 (起始日期YYYY-MM-DD, 结束日期, 中文周期名)。"""
    today = now.strftime("%Y-%m-%d")
    if report_type == "weekly":
        monday = (now - timedelta(days=now.weekday())).strftime("%Y-%m-%d")
        return monday, today, "本周"
    if report_type == "monthly":
        first = now.replace(day=1).strftime("%Y-%m-%d")
        return first, today, "本月"
    return today, today, "当日"


def _chunk_report_lines(lines, max_bytes):
    """按 UTF-8 字节把报告明细行切成多页，单页不超过 max_bytes 字节。
    单行自身超限时单独成页，避免把整页撑爆。"""
    pages, cur, size = [], [], 0
    for line in lines:
        b = len(line.encode("utf-8")) + 1
        if cur and size + b > max_bytes:
            pages.append(cur)
            cur, size = [], 0
        cur.append(line)
        size += b
    if cur:
        pages.append(cur)
    return pages


def _fetch_day_close(code, date_str):
    """腾讯不复权日K取指定日期收盘价（补历史用），失败返回 None。"""
    try:
        url = f"https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param={code},day,,,30"
        raw = _http_get(url, timeout=10).decode("utf-8", "ignore")
        rows = json.loads(raw).get("data", {}).get(code, {}).get("day", [])
        for row in rows:
            if len(row) > 2 and row[0] == date_str:
                return _num(row[2])
    except Exception as e:
        log(f"日K收盘价获取失败 {code} {date_str}: {e}")
    return None


def _collect_close_prices(state, records, dates, now):
    """收集报告期内收盘价写回 state：当天用实时行情、历史缺失日用不复权日K补。"""
    store = state.setdefault("close_prices", {})
    today_str = now.strftime("%Y-%m-%d")
    for d in sorted(set(dates)):
        codes = {x.get("code") for x in records
                 if x.get("date") == d and isinstance(x.get("code"), str) and x["code"]}
        if not codes:
            continue
        slot = store.setdefault(d, {})
        missing = sorted(c for c in codes if not isinstance(slot.get(c), (int, float)))
        if not missing:
            continue
        if d == today_str:
            # 收盘后实时价即当日收盘价，一次批量取回，零额外请求开销
            prices, _src = fetch_prices(missing)
            for c in missing:
                p = prices.get(c)
                if isinstance(p, (int, float)) and p > 0:
                    slot[c] = p
        else:
            for c in missing:
                p = _fetch_day_close(c, d)
                if isinstance(p, (int, float)) and p > 0:
                    slot[c] = p
        log(f"收盘价补齐 {d}：{len([c for c in codes if isinstance(slot.get(c), (int, float))])}/{len(codes)} 只")
    cutoff = (now - timedelta(days=REPORT_CLOSE_DAYS)).strftime("%Y-%m-%d")
    for d in list(store):
        if d < cutoff:
            store.pop(d, None)
    return store


def _rate_num(b):
    denom = b["ok"] + b["bad"] + b["flat"]
    return b["ok"] / denom * 100 if denom else None


def _success_rate(b):
    denom = b["ok"] + b["bad"] + b["flat"]
    return (f"{b['ok'] / denom * 100:.1f}%" if denom else "--"), denom


# 时段切分（2026-12-11）：与回测脚本 backtest_gold_opt.py 的口径一致，便于对照。
# 11:30-13:00 为午休不产生信号；跨午休按上/下午两段归属。
TIME_SLOTS = [
    ("09:30-10:00", "0930", "1000"),
    ("10:00-10:30", "1000", "1030"),
    ("10:30-11:00", "1030", "1100"),
    ("11:00-11:30", "1100", "1130"),
    ("13:00-14:00", "1300", "1400"),
    ("14:00-14:30", "1400", "1430"),
    ("14:30-15:00", "1430", "1500"),
]


def _slot_of(hhmm):
    """把 HHMM 字符串映射到时段标签，无法识别返回 None。"""
    s = str(hhmm or "").strip()
    if len(s) < 4 or not s[:4].isdigit():
        return None
    t = s[:4]
    for label, lo, hi in TIME_SLOTS:
        if lo <= t < hi:
            return label
    return None


def _report_success_stats(records, close_map, excess=None):
    """判定每条信号的成败，返回各维度汇总。

    默认「超额口径」（2026-12-11）：每条信号的「信号价→当日收盘」涨跌幅，
    减去当日全体有效信号的平均涨跌幅（=当日大盘系统性涨跌的近似），得到超额；
    买入超额为正/卖出超额为负算成功，|超额|<FLAT_PCT 单列持平。
    这样剔除大盘同涨同跌——普涨日不再把所有卖出误判为失败，黄金级/普通级可比。
    excess=False 回退旧「绝对口径」：买收盘价高于信号价=成功、卖低于=成功。

    取不到收盘价的计入 unknown、不进分母。当日仅 1 条信号时超额为 0 → 记持平。
    """
    if excess is None:
        excess = REPORT_SUCCESS_EXCESS

    def bucket():
        return {"ok": 0, "bad": 0, "flat": 0, "unknown": 0}

    # 预取每条信号的价格数据，先算每日「信号→收盘」平均涨跌作为大盘基准
    prepared = []
    day_pcts = {}
    for x in records:
        close = (close_map.get(x.get("date")) or {}).get(x.get("code"))
        price = x.get("price")
        valid = (isinstance(close, (int, float)) and isinstance(price, (int, float))
                 and price > 0)
        pct = (close / price - 1) * 100 if valid else None
        prepared.append((x, close, price, valid, pct))
        if valid:
            day_pcts.setdefault(x.get("date"), []).append(pct)
    day_avg = {d: sum(v) / len(v) for d, v in day_pcts.items() if v}

    total = bucket()
    by_side = {"买": bucket(), "卖": bucket()}
    by_grade = {"黄金": bucket(), "普通": bucket()}
    by_grade_side = {g + s: bucket() for g in ("黄金", "普通") for s in ("买", "卖")}
    by_signal, by_stock = {}, {}
    # 时段×方向统计（周报/月报展示用；无时段信息的信号不计入）
    by_slot = {label: {"买": bucket(), "卖": bucket()} for label, _, _ in TIME_SLOTS}

    for x, close, price, valid, pct in prepared:
        side = "买" if x.get("side") == "buy" else "卖"
        sig = canon_signal_name(x.get("signal", "?"))
        stock = x.get("stock", "?")
        slot = _slot_of(x.get("hhmm"))
        grade = _signal_grade(x)
        buckets = [total, by_side[side], by_grade[grade],
                   by_grade_side[grade + side],
                   by_signal.setdefault(sig, bucket()),
                   by_stock.setdefault(stock, bucket())]
        if slot is not None:
            buckets.append(by_slot[slot][side])
        if not valid:
            for b in buckets:
                b["unknown"] += 1
            continue
        if excess:
            # 超额口径：与当日全体信号平均涨跌比较，剔除大盘系统性涨跌
            base = day_avg.get(x.get("date"))
            adj = (pct - base) if base is not None else pct
            key = ("flat" if abs(adj) < REPORT_SUCCESS_FLAT_PCT else
                   "ok" if ((side == "买" and adj > 0) or (side == "卖" and adj < 0))
                   else "bad")
        else:
            diff = close - price
            key = ("flat" if abs(diff) < 0.005 else
                   "ok" if ((side == "买" and diff > 0) or (side == "卖" and diff < 0))
                   else "bad")
        for b in buckets:
            b[key] += 1
    return {"total": total, "side": by_side, "grade": by_grade,
            "grade_side": by_grade_side,
            "signal": by_signal, "stock": by_stock, "slot": by_slot,
            "excess": bool(excess)}


def _stock_groups(stats):
    """把按标的统计拆成 (重点@名单组, 其它组)，各按可判定次数降序。

    @名单票（MENTION_STOCKS，默认见上方配置）单独成组，
    且不受 TopN 截断——即便当天信号少也能在报告里看到，避免被热门标的挤出榜。
    返回 [(name, bucket), ...]，bucket 结构与 stats["stock"] 一致。
    """
    pairs = sorted(stats.get("stock", {}).items(),
                   key=lambda kv: kv[1]["ok"] + kv[1]["bad"] + kv[1]["flat"],
                   reverse=True)
    mention_names = tuple(x for x in MENTION_STOCKS if x)
    def _is_mention(name):
        return any(s == name or s in name or name in s for s in mention_names)
    mention = [(k, v) for k, v in pairs if _is_mention(k)]
    other = [(k, v) for k, v in pairs if not _is_mention(k)]
    topn = REPORT_STOCK_TOPN if REPORT_STOCK_TOPN > 0 else 12
    if REPORT_STOCK_TOPN <= 0:
        # 回退旧行为：不分组，全部按次数取前12
        return [], pairs[:12]
    return mention, other[:topn]


def _success_lines(stats, with_stock=False):
    """成功率统计行。with_stock=True 时附按标的榜（次数+成功率）。"""
    t = stats["total"]
    rate, denom = _success_rate(t)
    caliber = ("> 口径：剔除大盘同涨同跌——买入跑赢当日平均/卖出跑输当日平均算成功，持平单列"
               if stats.get("excess") else
               "> 口径：买入收盘价高于信号价算成功、卖出低于信号价算成功，持平单列")
    lines = ["#### 成功率",
             f"- 整体：**{rate}**（成功 {t['ok']} / 失败 {t['bad']} / 持平 {t['flat']}"
             + (f" / 无收盘价 {t['unknown']}" if t["unknown"] else "") + "）",
             caliber]
    if denom <= 0:
        lines.append("- 本周期无可判定信号（缺收盘价数据）")
        return lines
    for label, key in (("买入", "买"), ("卖出", "卖"),
                       ("黄金级", "黄金"), ("普通级", "普通")):
        b = stats["side"][key] if key in stats["side"] else stats["grade"][key]
        r, n = _success_rate(b)
        lines.append(f"- {label}：{r}（成功 {b['ok']}/{n}）")
    sigs = [(k, v) for k, v in stats["signal"].items()
            if v["ok"] + v["bad"] + v["flat"] > 0]
    if sigs:
        sigs.sort(key=lambda kv: kv[1]["ok"] + kv[1]["bad"] + kv[1]["flat"], reverse=True)
        lines.append("- 按信号：" + "、".join(
            f"{k} {_success_rate(v)[0]}({v['ok'] + v['bad'] + v['flat']})"
            for k, v in sigs[:10]))
    if with_stock:
        mention, other = _stock_groups(stats)
        if mention:
            lines.append("- 重点@名单：" + "、".join(
                f"{k} {_success_rate(v)[0]}({v['ok'] + v['bad'] + v['flat']})"
                for k, v in mention))
        if other:
            lines.append(f"- 按标的（前{REPORT_STOCK_TOPN if REPORT_STOCK_TOPN > 0 else 12}）：" + "、".join(
                f"{k} {_success_rate(v)[0]}({v['ok'] + v['bad'] + v['flat']})"
                for k, v in other))
    return lines


def _advice_lines(stats, period_name="本期"):
    """优化建议：基于成功率数据给出可操作的调参方向（日报/周报/月报通用）。"""
    lines = ["#### 优化建议"]
    rate, denom = _success_rate(stats["total"])
    if denom < 5:
        lines.append(f"- {period_name}可判定信号仅 {denom} 条，样本偏少，建议先积累数据再据此调参。")
        return lines
    rate_num = _rate_num(stats["total"])
    if stats.get("excess"):
        lines.append("- 成功率已剔除大盘同涨同跌（相对当日信号平均），反映信号相对质量；"
                     "单周样本仅供参考，不足以据此改动触发条件。")
    if rate_num < 45:
        lines.append(f"- 整体成功率 {rate} 偏低，建议减少盘中频繁操作，优先只跟黄金级信号。")
    elif rate_num >= 60:
        lines.append(f"- 整体成功率 {rate} 稳定，当前参数可继续沿用。")
    else:
        lines.append(f"- 整体成功率 {rate} 中性，暂不大改参数，先看细分项。")

    gold, normal = stats["grade"]["黄金"], stats["grade"]["普通"]
    gd, nd = _rate_num(gold), _rate_num(normal)
    gn, nn = gold["ok"] + gold["bad"] + gold["flat"], normal["ok"] + normal["bad"] + normal["flat"]
    if gd is not None and nd is not None and gd - nd >= 10:
        lines.append(f"- 黄金级成功率 {_success_rate(gold)[0]} 明显高于普通级 {_success_rate(normal)[0]}，"
                     f"可优先聚焦黄金级、降低普通级推送优先级（样本 黄金{gn}/普通{nn}，仍宜多看几周）。")
    elif gd is not None and nd is not None and nd - gd >= 10:
        # 新口径下若仍黄金偏低，不再武断归咎「触发条件过严」——那是旧绝对口径在普涨日的假象；
        # 可能是黄金级里卖出占比高、或单周样本波动，提示继续观察而非直接改参数。
        if stats.get("excess"):
            lines.append(f"- 普通级成功率 {_success_rate(normal)[0]} 高于黄金级 {_success_rate(gold)[0]}，"
                         f"已剔除大盘同涨同跌，说明「黄金级」只代表触发更严/推送优先级更高，"
                         f"并不等于历史胜率更高，勿据此认定触发条件失效或贸然放宽。")
        else:
            lines.append(f"- 普通级成功率 {_success_rate(normal)[0]} 高于黄金级 {_success_rate(gold)[0]}，"
                         f"注意绝对口径在普涨日会低估卖出密集的黄金级，建议结合超额口径一起看。")

    # 卖出细分诊断（2026-12-31）：月报实测黄金卖点(中线过滤)低于普通卖点(跌破阻力线)，
    # 显式提示，避免「最高优先级」被误解为更高胜率；仅提示、不改触发公式。
    gs, ns = (stats.get("grade_side") or {}).get("黄金卖"), (stats.get("grade_side") or {}).get("普通卖")
    if gs and ns:
        gd2, nd2 = _rate_num(gs), _rate_num(ns)
        if gd2 is not None and nd2 is not None and nd2 - gd2 >= 10:
            lines.append(f"- 卖出细分：黄金卖点（中线过滤）成功率 {_success_rate(gs)[0]} 明显低于"
                         f"普通卖点（跌破阻力线）{_success_rate(ns)[0]}，最高优先级仅代表信号类型，"
                         f"操作上可结合阻力线卖点一起看；暂不调整触发参数，继续积累样本。")

    buy, sell = stats["side"]["买"], stats["side"]["卖"]
    bd, sd = _rate_num(buy), _rate_num(sell)
    if bd is not None and sd is not None and bd - sd >= 10:
        lines.append(f"- 买入成功率 {_success_rate(buy)[0]} 高于卖出 {_success_rate(sell)[0]}，"
                     f"卖点参数（中线过滤 0.5% / 阻力线阈值）可列入后续复核清单，暂不直接调整。")
    elif bd is not None and sd is not None and sd - bd >= 10:
        lines.append(f"- 卖出成功率 {_success_rate(sell)[0]} 高于买入 {_success_rate(buy)[0]}，"
                     f"买点过滤（五重条件 / 低于中线 0.5%）可列入后续复核清单，暂不直接调整。")

    for label, source, limit in (("信号类型", stats["signal"], 3),
                                 ("标的", stats["stock"], 3)):
        weak = [(k, v) for k, v in source.items()
                if v["ok"] + v["bad"] + v["flat"] >= limit]
        if not weak:
            continue
        k, v = min(weak, key=lambda kv: _rate_num(kv[1]) if _rate_num(kv[1]) is not None else 999)
        r = _rate_num(v)
        if r is not None and r < 45:
            n = v["ok"] + v["bad"] + v["flat"]
            lines.append(f"- {label}「{k}」触发 {n} 次、成功率仅 {_success_rate(v)[0]}，"
                         f"建议重点复核或临时降低关注优先级。")
    return lines[:7]


def _kv_rows(pairs, cols=2):
    """钉钉兼容的伪表格行：引用块 + 加粗字段 + │ 分列。
    钉钉 markdown 不支持原生表格（|---|---| 会原样显示成文字），故用引用块做表格化排版。"""
    lines = []
    for i in range(0, len(pairs), cols):
        chunk = pairs[i:i + cols]
        lines.append("> " + "　│　".join(f"**{k}**　{v}" for k, v in chunk))
    return lines


def _section(title, pairs, cols=2):
    return [f"**━━━ {title} ━━━**"] + _kv_rows(pairs, cols)


def _fetch_index_kline(code, days=45):
    """腾讯不复权日K取指数收盘价序列，返回 [(date, close), ...]。"""
    try:
        url = f"https://web.ifzq.gtimg.cn/appstock/app/kline/kline?param={code},day,,,{days}"
        raw = _http_get(url, timeout=12).decode("utf-8", "ignore")
        rows = json.loads(raw).get("data", {}).get(code, {}).get("day", [])
        out = []
        for row in rows:
            if len(row) > 2:
                p = _num(row[2])
                if p:
                    out.append((row[0], p))
        return out
    except Exception as e:
        log(f"指数日K获取失败 {code}: {e}")
        return []


def _market_context(start, end, now):
    """收集大盘环境与区间走势（周报/月报用），失败项留空不影响报告。"""
    ctx = {"indexes": [], "breadth": None, "level": "", "reasons": []}
    try:
        idx_changes = fetch_index_changes()
    except Exception:
        idx_changes = []
    codes = [c.strip() for c in SENTIMENT_INDEX_CODES.split(",") if c.strip()]
    for i, code in enumerate(codes):
        series = _fetch_index_kline(code, 45)
        in_span = [(d, p) for d, p in series if start <= d <= end]
        if not in_span:
            continue
        first_p, last_p = in_span[0][1], in_span[-1][1]
        # 日报只查当天一根K，首末价相同会恒等于 0%；用前一交易日收盘价作基准算当日涨跌
        if start == end and len(in_span) == 1:
            prev = [(d, p) for d, p in series if d < start]
            if prev:
                first_p = prev[-1][1]
        ctx["indexes"].append({
            "name": idx_changes[i][0] if i < len(idx_changes) else code,
            "first": first_p, "last": last_p,
            "chg": (last_p / first_p - 1) * 100 if first_p else 0.0,
            "hi": max(p for _, p in in_span), "lo": min(p for _, p in in_span),
            "days": len(in_span), "last_date": in_span[-1][0],
        })
    try:
        ctx["breadth"] = fetch_market_breadth()
        ctx["level"], ctx["reasons"] = judge_market_sentiment(idx_changes, ctx["breadth"])
    except Exception as e:
        log(f"大盘情绪取数失败：{e}")
    return ctx


def _market_lines(ctx, stats, period_name):
    """大盘情绪表 + 走势研判 + 与信号胜率的关联解读。"""
    lines = []
    b = ctx.get("breadth")
    level_cn = {"": "平稳偏暖", "yellow": "偏弱（黄灯）", "red": "低迷（红灯）"}.get(
        ctx.get("level", ""), "--")
    pairs = [("情绪等级", level_cn)]
    if b:
        pairs += [("涨跌家数", f"{b['up']}↑ / {b['down']}↓"),
                  ("涨停/跌停", f"{b['limit_up']} / {b['limit_down']}")]
    else:
        pairs.append(("市场宽度", "暂不可用（指数仍可判定）"))
    lines += _section("大盘情绪（最新交易日）", pairs)

    idxs = ctx.get("indexes") or []
    if not idxs:
        lines.append("> 大盘走势数据暂不可用")
        return lines
    lines += _section(f"大盘走势（{period_name}）",
                      [(x["name"], f"{x['last']:.0f}　{x['chg']:+.2f}%") for x in idxs])
    avg = sum(x["chg"] for x in idxs) / len(idxs)
    tone = ("指数明显走强" if avg >= 3 else "指数震荡上行" if avg >= 0.5 else
            "指数窄幅震荡" if avg > -0.5 else "指数震荡回落" if avg > -3 else "指数明显走弱")
    detail = f"> 研判：{tone}（主要指数平均 {avg:+.2f}%）"
    if b:
        detail += f"，{b['up']} 家上涨 / {b['down']} 家下跌"
    lines.append(detail)

    rate = _rate_num(stats["total"])
    if rate is None:
        return lines
    rate_word = "超额胜率" if stats.get("excess") else "信号胜率"
    if avg >= 0.5 and rate < 50:
        note = (f"大盘偏强但{rate_word}偏低，因已剔除大盘因素，值得复核信号质量。"
                if stats.get("excess") else
                "大盘偏强但信号胜率偏低，建议复核信号质量，别把普涨当成信号有效。")
    elif avg <= -0.5 and rate >= 60:
        note = "大盘走弱环境下信号仍保持较高胜率，策略抗跌性较好。"
    elif avg >= 0.5 and rate >= 55:
        note = "信号胜率与大盘走强形成共振，表现符合预期。"
    elif avg >= 0.5:
        note = "大盘偏强，信号胜率中等，可继续观察但暂不加大操作。"
    elif avg <= -0.5 and rate < 45:
        note = "大盘走弱叠加信号胜率偏低，建议减少操作、等待企稳。"
    elif avg <= -0.5:
        note = "大盘走弱但信号胜率尚可，注意控制仓位与节奏。"
    else:
        note = "大盘震荡，信号表现中性，维持现有参数观察。"
    lines.append(f"> 关联：{note}")
    return lines


def _success_table_lines(stats, with_stock=False):
    """成功率表格化行，供新格式使用（旧回退路径仍用 _success_lines）。"""
    t = stats["total"]
    rate, denom = _success_rate(t)
    lines = _section("成功率", [("整体", f"**{rate}**"),
                                ("成功/失败/持平", f"{t['ok']}/{t['bad']}/{t['flat']}")])
    if denom <= 0:
        return lines + ["> 本周期无可判定信号（缺收盘价数据）"]
    lines += _kv_rows([("买入", _success_rate(stats["side"]["买"])[0]),
                       ("卖出", _success_rate(stats["side"]["卖"])[0]),
                       ("黄金级", _success_rate(stats["grade"]["黄金"])[0]),
                       ("普通级", _success_rate(stats["grade"]["普通"])[0])])
    sigs = [(k, v) for k, v in stats["signal"].items()
            if v["ok"] + v["bad"] + v["flat"] > 0]
    if sigs:
        sigs.sort(key=lambda kv: kv[1]["ok"] + kv[1]["bad"] + kv[1]["flat"], reverse=True)
        lines.append("> ── 按信号类型 ──")
        lines += _kv_rows([(k, f"{_success_rate(v)[0]}({v['ok'] + v['bad'] + v['flat']})")
                           for k, v in sigs[:10]])
    if with_stock:
        mention, other = _stock_groups(stats)
        if mention:
            lines.append("> ── 重点@名单 ──")
            lines += _kv_rows([(k, f"{_success_rate(v)[0]}({v['ok'] + v['bad'] + v['flat']})")
                               for k, v in mention])
        if other:
            topn = REPORT_STOCK_TOPN if REPORT_STOCK_TOPN > 0 else 12
            lines.append(f"> ── 按标的（前{topn}）──")
            lines += _kv_rows([(k, f"{_success_rate(v)[0]}({v['ok'] + v['bad'] + v['flat']})")
                               for k, v in other])
    lines.append("> 口径：剔除大盘同涨同跌，买跑赢/卖跑输当日平均=成功，持平单列"
                 if stats.get("excess") else
                 "> 口径：买收盘价高于信号价=成功、卖低于=成功，持平单列")
    return lines


def _slot_table_lines(stats):
    """时段胜率表（钉钉伪表格）：每个时段一行，买/卖两列的胜率(样本数)。
    只展示有可判定信号的时段，供逐周累积证据、观察时段规律，不作调参依据。"""
    by_slot = stats.get("slot") or {}
    pairs = []
    for label, _, _ in TIME_SLOTS:
        cell = by_slot.get(label)
        if not cell:
            continue
        buy, sell = cell["买"], cell["卖"]
        bn = buy["ok"] + buy["bad"] + buy["flat"]
        sn = sell["ok"] + sell["bad"] + sell["flat"]
        if bn + sn <= 0:
            continue
        pairs.append((label,
                      f"买 {_success_rate(buy)[0]}({bn})　卖 {_success_rate(sell)[0]}({sn})"))
    if not pairs:
        return []
    return [f"**━━━ 时段胜率（观察项，勿据此调参）━━━**"] + _kv_rows(pairs, cols=1)


def _advice_table_lines(stats, period_name="本期"):
    """优化建议表格化：引用块逐条列出。"""
    return ["**━━━ 优化建议 ━━━**"] + ["> " + s.lstrip("- ")
                                      for s in _advice_lines(stats, period_name)[1:]]


def _cell(t, c="gray", b=False):
    """图片表格单元格：t=文本 c=颜色键 b=加粗。"""
    return {"t": str(t), "c": c, "b": bool(b)}


def _rate_color(v):
    """胜率配色：≥60% 红(好)、<45% 绿(差)、中间灰。站不上A股红涨绿跌语义。"""
    n = _rate_num(v)
    if n is None:
        return "gray"
    return "red" if n >= 60 else "green" if n < 45 else "gray"


def _build_report_payload(report_type, now, start, end, period_name, records,
                          sides, grades, sigs, stocks, stats, ctx, title,
                          score_sections=None):
    """把报告统计翻译成 report_image 的 payload 结构。"""
    payload = {
        "title": title,
        "subtitle": (f"{period_name}（{start} ~ {end}）｜共 {len(records)} 条信号"
                     f"｜涉及 {len(stocks)} 只标的"),
        "sections": [],
        "footer": (f"数据源：分时信号历史{' + 腾讯指数日K' if ctx else ''}"
                   f"（共 {len(records)} 条）｜{now:%Y-%m-%d %H:%M:%S} (UTC+8)"),
    }
    secs = payload["sections"]
    # 信号分布
    secs.append({"kind": "table", "title": "信号分布", "cols": 4, "rows": [
        [_cell("买入"), _cell(sides.get("买", 0), "red", True),
         _cell("卖出"), _cell(sides.get("卖", 0), "green", True)],
        [_cell("黄金级"), _cell(grades.get("黄金", 0), "red", True),
         _cell("普通级"), _cell(grades.get("普通", 0), "gray", True)],
    ]})
    # 成功率
    if stats:
        t = stats["total"]
        rate, denom = _success_rate(t)
        flat_txt = f" / 持平 {t['flat']}" if t["flat"] else ""
        rows = [[_cell("整体", "gray", True),
                 _cell(f"{rate}（成功 {t['ok']} / 失败 {t['bad']}{flat_txt}）",
                       _rate_color(t), True)]]
        if denom > 0:
            for label, b in (("买入", stats["side"]["买"]), ("卖出", stats["side"]["卖"]),
                             ("黄金级", stats["grade"]["黄金"]), ("普通级", stats["grade"]["普通"])):
                rows.append([_cell(label), _cell(_success_rate(b)[0], _rate_color(b))])
        secs.append({"kind": "table", "title": (
            "成功率（超额·剔除大盘）" if stats.get("excess") else "成功率（收盘价 vs 信号价）"),
            "cols": 2, "rows": rows})
        if stats.get("excess"):
            secs.append({"kind": "note", "title": "口径说明", "lines": [
                "买入跑赢当日全体信号平均涨跌 / 卖出跑输算成功，剔除大盘同涨同跌的偏差",
                "例如普涨日不再因「卖出后仍上涨」把卖点全部误判为失败"]})
        # 按信号类型（每 3 组一行，4 列：名/率/名/率/名/率 实为6列，用 cols=3 每组两格）
        sig_sorted = [(k, v) for k, v in stats["signal"].items()
                      if v["ok"] + v["bad"] + v["flat"] > 0]
        sig_sorted.sort(key=lambda kv: kv[1]["ok"] + kv[1]["bad"] + kv[1]["flat"], reverse=True)
        if sig_sorted:
            sig_rows = []
            for i in range(0, min(len(sig_sorted), 12), 3):
                group = sig_sorted[i:i + 3]
                row = []
                for k, v in group:
                    col = "red" if "买" in k else "green" if "卖" in k else "gray"
                    row += [_cell(k, col),
                            _cell(f"{_success_rate(v)[0]}({v['ok'] + v['bad'] + v['flat']})",
                                  _rate_color(v))]
                sig_rows.append(row)
            secs.append({"kind": "table", "title": "按信号类型（成功率/次数）",
                         "cols": 6, "rows": sig_rows})
        # 按标的（日报/周报/月报统一输出）：@名单票单独一组 + 其余按次数前 N
        mention_pairs, other_pairs = _stock_groups(stats)
        m_rows = []
        for i in range(0, len(mention_pairs), 3):
            row = []
            for k, v in mention_pairs[i:i + 3]:
                row += [_cell(k, "red", True),
                        _cell(f"{_success_rate(v)[0]}({v['ok'] + v['bad'] + v['flat']})",
                              _rate_color(v))]
            m_rows.append(row)
        if m_rows:
            secs.append({"kind": "table", "title": "重点@名单（成功率/次数）",
                         "cols": 6, "rows": m_rows})
        st_rows = []
        for i in range(0, len(other_pairs), 3):
            group = other_pairs[i:i + 3]
            row = []
            for k, v in group:
                row += [_cell(k), _cell(f"{_success_rate(v)[0]}({v['ok'] + v['bad'] + v['flat']})",
                                        _rate_color(v))]
            st_rows.append(row)
        if st_rows:
            topn_label = REPORT_STOCK_TOPN if REPORT_STOCK_TOPN > 0 else 12
            secs.append({"kind": "table", "title": f"按标的·前{topn_label}（成功率/次数）",
                         "cols": 6, "rows": st_rows})
        # 时段胜率表（仅周报/月报，日内的单日样本无观察价值）
        if REPORT_TIME_SLOT and report_type in ("weekly", "monthly"):
            slot_rows = []
            by_slot = stats.get("slot") or {}
            for label, _, _ in TIME_SLOTS:
                cell = by_slot.get(label)
                if not cell:
                    continue
                buy, sell = cell["买"], cell["卖"]
                bn = buy["ok"] + buy["bad"] + buy["flat"]
                sn = sell["ok"] + sell["bad"] + sell["flat"]
                if bn + sn <= 0:
                    continue
                slot_rows.append([
                    _cell(label, "gray", True),
                    _cell(f"买 {_success_rate(buy)[0]} ({bn})", _rate_color(buy)),
                    _cell(f"卖 {_success_rate(sell)[0]} ({sn})", _rate_color(sell)),
                ])
            if slot_rows:
                secs.append({"kind": "table", "title": "时段胜率（观察项·勿据此调参）",
                             "cols": 3, "rows": slot_rows})
        # 优化建议（日报/周报/月报统一输出）
        adv = [s.lstrip("- ") for s in _advice_lines(stats, period_name)[1:]]
        if adv:
            secs.append({"kind": "note", "title": "优化建议", "lines": adv})
    # 大盘情绪与走势（周报/月报）
    if ctx:
        b = ctx.get("breadth")
        level = {"": "平稳偏暖", "yellow": "偏弱（黄灯）", "red": "低迷（红灯）"}.get(
            ctx.get("level", ""), "--")
        rows = [[_cell("情绪等级"), _cell(level, "red" if not ctx.get("level") else "green", True)]]
        if b:
            rows.append([_cell("涨跌家数"),
                         _cell(f"{b['up']} ↑ / {b['down']} ↓", "red" if b["up"] >= b["down"] else "green")])
            rows.append([_cell("涨停/跌停"), _cell(f"{b['limit_up']} / {b['limit_down']}")])
        for x in (ctx.get("indexes") or []):
            rows.append([_cell(x["name"]),
                         _cell(f"{x['last']:.0f}  {x['chg']:+.2f}%",
                               "red" if x["chg"] >= 0 else "green")])
        secs.append({"kind": "table", "title": "大盘情绪与走势", "cols": 2, "rows": rows})
        note_lines = []
        idxs = ctx.get("indexes") or []
        if idxs:
            avg = sum(x["chg"] for x in idxs) / len(idxs)
            tone = ("指数明显走强" if avg >= 3 else "指数震荡上行" if avg >= 0.5 else
                    "指数窄幅震荡" if avg > -0.5 else "指数震荡回落" if avg > -3 else "指数明显走弱")
            note_lines.append(f"研判：{tone}（主要指数平均 {avg:+.2f}%）")
        if stats:
            rate = _rate_num(stats["total"])
            avg = sum(x["chg"] for x in idxs) / len(idxs) if idxs else 0
            if rate is not None:
                is_ex = bool(stats.get("excess"))
                rate_word = "超额胜率" if is_ex else "信号胜率"
                if avg >= 0.5 and rate < 50:
                    note_lines.append(
                        f"大盘偏强但{rate_word}偏低，因已剔除大盘因素，值得复核信号质量。"
                        if is_ex else "大盘偏强但信号胜率偏低，建议复核信号质量，别把普涨当成信号有效。")
                elif avg <= -0.5 and rate >= 60:
                    note_lines.append(f"大盘走弱环境下信号{rate_word}仍较高，策略抗跌性较好。")
                elif avg >= 0.5 and rate >= 55:
                    note_lines.append(f"信号{rate_word}与大盘走强形成共振，表现符合预期。")
                elif avg <= -0.5 and rate < 45:
                    note_lines.append(f"大盘走弱叠加信号{rate_word}偏低，建议减少操作、等待企稳。")
                else:
                    note_lines.append("大盘震荡，信号表现中性，维持现有参数观察。")
        if note_lines:
            secs.append({"kind": "note", "title": "研判与关联", "lines": note_lines})
    # 监控股短线评分（榜单最后一段）
    if score_sections:
        secs.extend(score_sections)
    return payload


def _push_report_image(title, payload, report_type, now, fallback_text=""):
    """生成图片→上传公开仓库→确认外链 200→发 ![](url) markdown；任何失败返回 False 走文字降级。

    上传后默认轮询确认 Pages 外链已发布（HTTP 200）才发钉钉，避免构建期间破图；
    REPORT_IMAGE_WAIT_URL=0 可关闭，WAIT_SECONDS/WAIT_INTERVAL 调等待时长与间隔。
    fallback_text 为文字版报告，附在图片下方作手机端图片加载失败时的兜底；
    REPORT_IMAGE_TEXT_FALLBACK=0 可不附（消息更短）。
    """
    if not REPORT_IMAGE_ENABLED:
        return False
    token = env("REPORT_IMAGE_TOKEN", "")
    if not token:
        log("报告图片跳过：未配 REPORT_IMAGE_TOKEN（在 workflow 加此 Secret 即可启用）")
        return False
    try:
        import report_image
    except Exception as e:
        log(f"报告图片跳过：report_image 模块不可用（{e}）")
        return False
    try:
        png = report_image.render_report_png(payload)
    except Exception as e:
        log(f"报告图片渲染失败（降级文字）：{e}")
        return False
    date_tag = now.strftime("%Y-%m-%d")
    fname = f"{report_type}_{date_tag}_{now.strftime('%H%M')}.png"
    raw_url, err = report_image.upload_png(png, fname, token, REPORT_IMAGE_REPO, REPORT_IMAGE_BRANCH)
    if err or not raw_url:
        log(f"报告图片上传失败（降级文字）：{err}")
        return False
    # 上传成功≠CDN 已发布：Pages 异步构建期间外链仍是 404，此时发钉钉就是破图。
    # 轮询确认 200 再发；超时返回 False，由 run_report 降级成文字表格。
    if REPORT_IMAGE_WAIT_URL and hasattr(report_image, "wait_url_ready"):
        try:
            ready, note = report_image.wait_url_ready(
                raw_url, timeout=REPORT_IMAGE_WAIT_SECONDS,
                interval=REPORT_IMAGE_WAIT_INTERVAL)
        except Exception as e:
            ready, note = False, f"校验异常：{type(e).__name__}: {e}"
        if not ready:
            log(f"报告图片链接未就绪（{note}），本次降级文字表格：{raw_url}")
            return False
        log(f"报告图片链接已就绪（{note}）")
    # 图片 markdown：标题 + 摘要 + 图片；下方附文字版作手机端图片加载失败的兜底
    brief = payload.get("subtitle", "")
    text = (f"### {title}\n\n{brief}\n\n"
            f"![]({raw_url})")
    if REPORT_IMAGE_TEXT_FALLBACK and fallback_text:
        # 去掉文字版里重复的 ### 标题行，避免消息里出现两次大标题
        fb = "\n".join(l for l in fallback_text.splitlines()
                       if not l.startswith("### "))
        text += f"\n\n---\n\n> 若上图未显示，以下为文字版：\n\n{fb.strip()}"
    else:
        text += "\n\n> 表格图片如手机端不显示，点图片查看大图；完整数据以图片为准。"
    if KEYWORD and KEYWORD not in text:
        text += f"\n\n<!-- {KEYWORD} -->"
    ok = send_dingtalk(title, text)
    log(f"{report_type} 报告图片推送{'成功' if ok else '失败'}：{raw_url}")
    return ok


def run_report(report_type, now):
    """收盘后生成当日/本周/本月买卖信号总结并推送钉钉。

    日报/周报/月报统一输出：统计 + 成功率（含按标的）+ 优化建议 + 大盘情绪与走势；
    不再逐条展示明细，REPORT_SHOW_DETAIL=1 回退旧的明细分页行为。
    """
    from collections import Counter
    state = load_state()
    start, end, period_name = _report_period_range(report_type, now)
    log(f"生成{period_name}买卖信号总结（{start} ~ {end}）")
    records = [x for x in state.get("signal_log", [])
               if isinstance(x, dict) and start <= x.get("date", "") <= end]
    records.sort(key=lambda x: (x.get("date", ""), x.get("hhmm", "")))

    type_label = {"daily": "每日", "weekly": "每周", "monthly": "每月"}.get(report_type, "买卖")
    title = f"【{type_label}BS信号总结】{DINGTITLE}"

    # 监控股短线评分（报告末尾段落）：无论有无信号都计算；失败不影响报告主体
    score_lines, score_sections = [], []
    if REPORT_SCORE_ENABLED:
        try:
            import shortterm_score as _ss
            watch = load_rules(RULES_RAW)
            pairs = [(r["code"], r["name"]) for r in watch]
            sres = _ss.score_watchlist(pairs, verbose=log)
            sremoved = _ss.remove_candidates(sres) if REPORT_SCORE_REMOVE else []
            topn = REPORT_SCORE_TOP_N if REPORT_SCORE_TOP_N > 0 else len(sres)
            score_lines = _ss.format_report_lines(sres, sremoved, topn)
            score_sections = _ss.build_payload_sections(sres, sremoved, topn, cell=_cell)
            log(f"短线评分完成：{len(sres)}只，建议移除{len(sremoved)}只")
        except Exception as e:
            log(f"短线评分失败（不影响报告主体）：{type(e).__name__}: {e}")
            score_lines, score_sections = [], []

    if not records:
        text = (f"### {title}\n\n"
                f"{period_name}（{start} ~ {end}）无BS信号触发。\n\n")
        if score_lines:
            text += "\n".join(score_lines) + "\n\n"
        text += f"> 数据源：分时信号历史｜{now:%Y-%m-%d %H:%M:%S} (UTC+8)"
        if KEYWORD and KEYWORD not in text:
            text += f"\n\n<!-- {KEYWORD} -->"
        # 有评分时优先发图片（含评分表），失败降级文字
        ok = False
        if REPORT_IMAGE_ENABLED and score_sections:
            payload = {
                "title": title,
                "subtitle": f"{period_name}（{start} ~ {end}）｜无BS信号｜附监控股短线评分",
                "sections": list(score_sections),
                "footer": f"数据源：分时信号历史 + 腾讯日K｜{now:%Y-%m-%d %H:%M:%S} (UTC+8)",
            }
            ok = _push_report_image(title, payload, report_type, now, text)
        if not ok:
            ok = send_dingtalk(title, text)
        log(f"{period_name}总结：无信号，推送{'成功' if ok else '失败'}")
        return 0 if ok else 1

    # 成功率：当天收盘价写回 state（周报/月报可直接复用），失败不影响报告主体
    stats, success_lines = None, []
    if REPORT_SUCCESS_ENABLED:
        try:
            close_map = _collect_close_prices(state, records,
                                              [x.get("date") for x in records], now)
            stats = _report_success_stats(records, close_map)
            success_lines = _success_lines(stats, with_stock=True)
            save_state(state)
        except Exception as e:
            log(f"成功率统计失败（不影响报告主体）：{e}")
            stats, success_lines = None, []

    sides = Counter("买" if x.get("side") == "buy" else "卖" for x in records)
    grades = Counter(_signal_grade(x) for x in records)
    sigs = Counter(canon_signal_name(x.get("signal", "?")) for x in records)
    stocks = Counter(x.get("stock", "?") for x in records)
    _topn = REPORT_STOCK_TOPN if REPORT_STOCK_TOPN > 0 else 12
    _mention_named = [n for n in MENTION_STOCKS if n]
    base_stats = ["#### 统计",
                  f"- 方向：买入 **{sides.get('买', 0)}** 条 / 卖出 **{sides.get('卖', 0)}** 条｜"
                  f"分级：黄金 **{grades.get('黄金', 0)}** / 普通 **{grades.get('普通', 0)}**",
                  "- 按信号：" + "、".join(f"{k} {v}" for k, v in sigs.most_common()),
                  "- 重点@名单：" + "、".join(
                      f"{n} {stocks[n]}" for n in _mention_named if n in stocks)]
    _others = [(k, v) for k, v in stocks.most_common()
               if not any(s == k or s in k or k in s for s in _mention_named)]
    base_stats.append("- 按标的（前%d）：" % _topn + "、".join(
        f"{k} {v}" for k, v in _others[:_topn]))

    header_lines = [f"### {title}", "",
                    f"**{period_name}（{start} ~ {end}）共 {len(records)} 条买卖信号**", ""]

    if not REPORT_SHOW_DETAIL:
        # 表格化统一格式（钉钉不支持原生表格，用引用块+加粗+│分列模拟）
        lines = [f"### {title}", "", f"**{period_name}（{start} ~ {end}）**", ""]
        lines += _section("信号分布", [
            ("买入", f"{sides.get('买', 0)} 条"), ("卖出", f"{sides.get('卖', 0)} 条"),
            ("黄金", f"{grades.get('黄金', 0)} 条"), ("普通", f"{grades.get('普通', 0)} 条"),
        ])
        lines += _section("信号概览", [("信号总数", f"{len(records)} 条"),
                                      ("涉及标的", f"{len(stocks)} 只")])
        if stats:
            lines += [""] + _success_table_lines(stats, with_stock=True)
            if REPORT_TIME_SLOT and report_type in ("weekly", "monthly"):
                slot_lines = _slot_table_lines(stats)
                if slot_lines:
                    lines += [""] + slot_lines
        # 大盘数据只取一次，文字版和图片版共用（原先两次请求让周报慢约45秒）
        ctx_for_image = None
        if REPORT_MARKET_ANALYSIS:
            try:
                ctx_for_image = _market_context(start, end, now)
                if stats:
                    lines += [""] + _market_lines(ctx_for_image, stats, period_name)
            except Exception as e:
                log(f"大盘分析失败（不影响报告主体）：{e}")
        if stats:
            lines += [""] + _advice_table_lines(stats, period_name)
        if score_lines:
            lines += [""] + score_lines
        lines.append(f"> 数据源：分时信号历史（共 {len(records)} 条）"
                     f"｜{now:%Y-%m-%d %H:%M:%S} (UTC+8)")
        text = "\n".join(lines)
        if KEYWORD and KEYWORD not in text:
            text += f"\n\n<!-- {KEYWORD} -->"
        # 优先发表格图片（钉钉 markdown 内嵌外链图片），失败自动降级回文字表格
        ok = False
        if REPORT_IMAGE_ENABLED:
            payload = _build_report_payload(report_type, now, start, end, period_name,
                                            records, sides, grades, sigs, stocks,
                                            stats, ctx_for_image, title,
                                            score_sections=score_sections)
            ok = _push_report_image(title, payload, report_type, now, text)
        if not ok:
            ok = send_dingtalk(title, text)
            log(f"{period_name}总结 {len(records)} 条（文字表格"
                f"{'+优化建议' if stats else ''}）"
                f"推送{'成功' if ok else '失败'}")
        else:
            log(f"{period_name}总结 {len(records)} 条（表格图片）推送成功")
        return 0 if ok else 1

    # 回退：逐条明细分页（REPORT_SHOW_DETAIL=1）
    detail_records = records[-REPORT_DETAIL_MAX:] if REPORT_DETAIL_MAX > 0 else records
    detail_lines = []
    for x in detail_records:
        chg = x.get("chg")
        chg_txt = f"{chg:+.2f}%" if isinstance(chg, (int, float)) else "--"
        detail_lines.append(
            f"- {x.get('hhmm', '--')} {fmt_stock(x.get('stock', '?'), x.get('code'))} "
            f"{'买' if x.get('side') == 'buy' else '卖'} "
            f"{fmt_signal_name(x.get('signal', '?'))}（{_signal_grade(x)}）"
            f"｜**{x.get('price', 0):.3f}**（{chg_txt}）"
        )
    pages = _chunk_report_lines(detail_lines, REPORT_CHUNK_BYTES) or [[]]
    total_pages = len(pages)
    all_ok = True
    for idx, page in enumerate(pages, 1):
        part = list(header_lines)
        part.append("#### 明细" + (f"（第 {idx}/{total_pages} 页）" if total_pages > 1 else ""))
        part.extend(page)
        if len(detail_records) < len(records):
            part.append(f"> 明细仅展示最近 {len(detail_records)} 条，共 {len(records)} 条（统计为全量）")
        if idx == total_pages:
            part.append("")
            part.extend(base_stats)
            if success_lines:
                part += [""] + success_lines
            if stats:
                part += [""] + _advice_lines(stats, period_name)
        part.append(f"> 数据源：分时信号历史（共 {len(records)} 条）"
                    f"｜第 {idx}/{total_pages} 页｜{now:%Y-%m-%d %H:%M:%S} (UTC+8)")
        text = "\n".join(part)
        if KEYWORD and KEYWORD not in text:
            text += f"\n\n<!-- {KEYWORD} -->"
        page_title = title if total_pages == 1 else f"{title}（{idx}/{total_pages}）"
        if not send_dingtalk(page_title, text):
            all_ok = False
    log(f"{period_name}总结 {len(records)} 条，分 {total_pages} 页推送"
        f"{'成功' if all_ok else '失败'}")
    return 0 if all_ok else 1


def main():
    now = datetime.now(CST)
    log(f"===== 运行时间 {now:%Y-%m-%d %H:%M:%S} (UTC+8) =====")

    # 收盘总结报告分支：由 cron-job 传 report_run=daily/weekly/monthly 触发，
    # 只读 signal_log 生成总结，不跑常规盘中监控。
    if REPORT_RUN in ("daily", "weekly", "monthly"):
        # 周报/月报 cron 在每个交易日收盘后触发，这里只在
        # 「本周/本月最后一个交易日」当天真正出报告；REPORT_FORCE=1 绕过。
        if REPORT_RUN in ("weekly", "monthly") and not REPORT_FORCE:
            if not _is_last_trading_day_of_period(REPORT_RUN, now):
                return 0
        return run_report(REPORT_RUN, now)

    # 盘后事件分支：cron-job 交易日 17:30 传 post_close=true 触发，
    # 只跑监控股龙虎榜 + 公告/业绩预告/解禁，不跑盘中分时监控。
    if POST_CLOSE:
        return run_post_close(now)

    # 涨停摘要演示分支：workflow_dispatch 传 zt_force=true，以 11:30 时点文案
    # 单独跑一次并推钉钉，不跑常规盘中监控、不写入 state（避免污染真实去重）。
    if ZT_SUMMARY_FORCE and not REPORT_RUN:
        demo_now = now.replace(hour=11, minute=30, second=0, microsecond=0)
        log(f"强制触发涨停摘要演示（{demo_now:%Y-%m-%d 11:30} 时点文案）")
        st = load_state()
        st["fired"].pop(f"ztsummary|{demo_now:%Y-%m-%d}|11:30", None)
        try:
            zt_lines, zt_src = run_zt_summary(st, demo_now)
            if zt_lines:
                text = (f"### {DINGTITLE}\n\n"
                        + "\n".join(zt_lines)
                        + f"\n\n> 数据源：{zt_src or '东财涨停池'}｜{now:%Y-%m-%d %H:%M:%S} (UTC+8)")
                if KEYWORD and KEYWORD not in text:
                    text += f"\n\n<!-- {KEYWORD} -->"
                ok = send_dingtalk(DINGTITLE, text)
                log(f"涨停摘要演示推送：{'成功' if ok else '失败'}")
            else:
                log("涨停摘要演示：无内容")
        except Exception as e:
            log(f"涨停摘要演示异常：{type(e).__name__}: {e}")
        return 0

    # 14:45 强烈推荐强制分支：由 workflow_dispatch 传 strong_pick=true 触发，
    # 无视交易时段与当天去重，只跑强推一条（便于收盘后演示/测试，不跑整轮常规监控）。
    if STRONG_PICK_ENABLED and STRONG_PICK_FORCE and not REPORT_RUN:
        log("强制触发 14:45 强烈推荐（无视时段与去重）")
        st = load_state()
        try:
            run_strong_pick(st, now, force=True)
        except Exception as e:
            log(f"强烈推荐异常：{type(e).__name__}: {e}")
        save_state(st)
        return 0

    # W-C 周线选股强制分支：workflow_dispatch 传 wc_pick=true，无视时段与去重推一次。
    if WC_PICK_FORCE and not REPORT_RUN and not STRONG_PICK_FORCE:
        log("强制触发 W-C 周线选股（无视时段与去重）")
        st = load_state()
        try:
            run_wc_pick(st, now, force=True)
        except Exception as e:
            log(f"W-C选股异常：{type(e).__name__}: {e}")
        save_state(st)
        return 0

    rules = load_rules(RULES_RAW)
    log(f"监控清单来源：{RULES_SOURCE}（{len(rules)} 只）"
        + ("｜提示：未读到文件，已回退 Secret，请检查仓库内 " + WATCHLIST_FILE if not _WATCHLIST_RAW and WATCHLIST_ENABLED else ""))

    # 先加载 state，把「连续入选自动加入」的标的并入监控队列（只盯分时信号）
    # 规则关闭时（AUTO_ADD_ENABLED=0）不并入，彻底暂停；state 数据保留，重开可恢复。
    state = load_state()
    auto = state.get("auto_watch", {}) if AUTO_ADD_ENABLED else {}
    auto_added_rules = []
    existing_codes = {r["code"] for r in rules}
    for code, info in auto.items():
        if code not in existing_codes:
            auto_added_rules.append({"code": code,
                                     "name": info.get("name", code),
                                     "high": None, "low": None})
    if auto_added_rules:
        rules.extend(auto_added_rules)
        log(f"已并入 {len(auto_added_rules)} 只自动加入的标的："
            + "、".join(r["name"] for r in auto_added_rules))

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

    fired = state["fired"]
    fired_before = dict(fired)  # 快照：推送失败时回滚，保证下一轮能重试
    sentiment_fired_before = dict(state.get("sentiment_fired") or {})
    hits = []

    # 压力/支撑位（仅 14:45 那轮）：算好后写入 state，本轮起即作为动态上下限
    level_lines = []
    level_source = ""
    try:
        level_lines, level_source = run_levels(rules, state, now, prices)
        hits.extend(level_lines)
    except Exception as e:
        log(f"压力支撑编排异常（不影响其它信号）：{type(e).__name__}: {e}")

    # 当日动态阈值：优先级高于规则里的静态阈值
    dyn = state.get("dyn_levels", {})
    dyn_date = state.get("dyn_date", "")
    today_str = now.strftime("%Y-%m-%d")
    active_dyn = dyn if dyn_date == today_str else {}

    for r in rules:
        price = prices.get(r["code"])
        if price is None:
            log(f"{r['name']}({r['code']})：无行情数据，跳过")
            continue
        log(f"{r['name']}({r['code']})：现价 {price}")

        # 用当日动态阈值覆盖静态阈值（若该标的有算出来）
        lv = active_dyn.get(r["code"], {})
        high = lv.get("high", r["high"])
        low = lv.get("low", r["low"])
        if lv:
            log(f"  -> 使用当日动态阈值：压力 {high} / 支撑 {low}"
                + ("（仅后台展示，不参与阈值提醒）" if not LEVEL_ALERT else ""))
        if lv and not LEVEL_ALERT:
            # LEVEL_ALERT=0：压力/支撑只后台算、不推钉钉，跳过动态阈值的突破/跌破提醒
            continue

        for direction, limit, verb in (("high", high, "突破上限"),
                                       ("low", low, "跌破下限")):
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
                f"- {fmt_stock(r['name'], r['code'])} {fmt_type(verb)}"
                f" **{limit}**，现价 **{price}**"
            )

    # 分时买卖指标信号（与价格阈值并行；异常不能影响价格监控这条主线）
    # 默认走最高优先级通道（SIGNAL_SOLO_PUSH=1），先在 sig_lines 里攒着，
    # 等所有模块跑完后合并成一条优先发送；其它告警仍合并成一条。
    pending_cursors = {}
    sig_source = ""
    bars_cache = {}   # 分时信号已抓的分钟线，回传给盘中异动复用，零新增请求
    sig_lines = []            # 强信号（黄金/超强买卖点）→ 最高优先级
    normal_sell_lines = []    # 普通卖点（跌破阻力线）
    normal_buy_lines = []     # 普通买点（★买/准备买入/低吸买点等）
    signal_fired_keys = set()
    normal_fired_keys = set()  # 普通买卖点的 fired 键，跟「普通买卖点」这条推送一起回滚
    log_only_fired_keys = set()  # 买点软分档「仅记录」的键，随游标一起提交、不绑推送通道
    fired_before_signal = dict(fired)
    # 尾盘静默：过了 SIGNAL_PUSH_CUTOFF 只计算/记录买卖信号，不推送。
    # 信号照常写 signal_log、照常推进游标与去重，收盘日报数据完整、次日正常重置。
    signal_muted = _signal_past_cutoff(now)
    try:
        sig_hits, pending_cursors, sig_source = check_tdx_signals(
            rules, state, now, prices, SNAPSHOT_CHANGES, bars_out=bars_cache,
            signals_out=sig_lines if SIGNAL_SOLO_PUSH else None,
            normal_sell_out=normal_sell_lines if NORMAL_SIGNAL_SOLO else None,
            normal_buy_out=normal_buy_lines if NORMAL_SIGNAL_SOLO else None,
            log_only_keys_out=log_only_fired_keys)
        if SIGNAL_SOLO_PUSH:
            # 只记录信号这一段时间新增的 fired 键，按通道分组便于分开提交/回滚。
            # 普通买/卖点的 fired 键归 normal_fired_keys，跟「普通买卖点」推送走同一边；
            # 买点软分档降为「仅记录」的键既不属于任何推送通道，也不随推送失败回滚，
            # 而是随 sig_cursor 一起提交，避免下一轮重复写入 signal_log。
            normal_names = set(NORMAL_BUY_SIGNAL_NAMES) | {NORMAL_SELL_NEW_NAME}
            for k in set(fired) - set(fired_before_signal):
                if k in log_only_fired_keys:
                    continue
                if any(f"|sig|{nm}|" in k for nm in normal_names):
                    normal_fired_keys.add(k)
                else:
                    signal_fired_keys.add(k)
            normal_lines = normal_sell_lines + normal_buy_lines
            log(f"分时信号 {len(sig_lines)} 条将{'合并为 1 条' if SIGNAL_SOLO_MERGE else '逐条'}高优先级推送；"
                f"普通买卖点 {len(normal_lines)} 条"
                f"{'独立推送' if NORMAL_SIGNAL_SOLO else '并入合并提醒'}")
        else:
            # 非独立通道（SIGNAL_SOLO_PUSH=0）时强信号并入其它提醒；
            # 尾盘静默同样不并入，避免买卖信号从「其它提醒」漏出去。
            if not signal_muted:
                hits.extend(sig_hits)
    except Exception as e:
        log(f"分时信号检查异常（价格阈值不受影响）：{type(e).__name__}: {e}")
        pending_cursors = {}
        sig_lines = []
        normal_sell_lines = []
        normal_buy_lines = []
        signal_fired_keys = set()
        normal_fired_keys = set()
        log_only_fired_keys = set()
        state["fired"] = fired_before  # 避免留下「已标记却没推送」的半个状态

    # 阻力线逼近预警：与普通卖点同源那条分时上轨，并入最高优先级 BS 提醒
    # （正文含名单股票名会自动 @邹国威）。复用分时信号已抓的 bars_cache，零新增请求。
    # 边缘状态跟随最高优先级那条推送成功与否提交/回滚，避免漏报或反复报。
    resist_before = dict(state.get("resist_near", {}))
    resist_lines = []
    resist_flags = dict(resist_before)
    try:
        resist_lines, resist_flags = check_resist_near(
            rules, state, now, prices, SNAPSHOT_CHANGES, bars_cache=bars_cache)
        if resist_lines:
            sig_lines.extend(resist_lines)
        # 边缘状态无条件推进（含「离开区间」复位）：有预警且推送失败时在尾部回滚
        state["resist_near"] = resist_flags
        state["resist_near_date"] = now.strftime("%Y-%m-%d")
    except Exception as e:
        log(f"阻力线逼近预警异常（不影响其它信号）：{type(e).__name__}: {e}")
        state["resist_near"] = resist_before

    # 个股盘中异动：5分钟急涨急跌 + 放量异动（复用上面的分钟线与行情快照）
    move_source = ""
    try:
        move_hits, move_source = check_intraday_moves(
            rules, state, now, prices, bars_cache=bars_cache, changes=SNAPSHOT_CHANGES)
        hits.extend(move_hits)
    except Exception as e:
        log(f"盘中异动检查异常（不影响其它信号）：{type(e).__name__}: {e}")

    # 全市场选股（仅 14:30 那轮；结果并入同一条钉钉消息）
    picker_source = ""
    try:
        picker_lines, picker_source = run_picker(now, state)
        hits.extend(picker_lines)
    except Exception as e:
        log(f"选股异常（不影响其它信号）：{type(e).__name__}: {e}")

    # 集合竞价选股（仅 09:30 那轮；与日线选股共用同一条钉钉消息）
    auction_source = ""
    try:
        auction_lines, auction_source = run_auction(now, state)
        hits.extend(auction_lines)
    except Exception as e:
        log(f"竞价选股异常（不影响其它信号）：{type(e).__name__}: {e}")

    # 热榜人气按 AUX_ALERT_MINUTES 降频（默认15分钟）；板块轮动按 SECTOR_ALERT_MINUTES（默认15分钟）。
    # 用 state 记录上次实际检查时刻判断到期（不能用分钟取模：Actions 冷启动 1~2 分钟延迟会让它永不命中）。
    # 两者频率互相独立；手动强制运行（FORCE_RUN / SECTOR_FORCE）时照常执行，方便测试验证。
    hot_due = _interval_due(state, "hot", AUX_ALERT_MINUTES, now, FORCE_RUN)
    sector_due = _interval_due(state, "sector", SECTOR_ALERT_MINUTES, now,
                               FORCE_RUN or SECTOR_FORCE)
    sentiment_due = _interval_due(state, "sentiment", SENTIMENT_ALERT_MINUTES, now,
                                  FORCE_RUN or MARKET_SENTIMENT_FORCE)
    kpl_due = _interval_due(state, "kpl", KPL_ALERT_MINUTES, now,
                            FORCE_RUN or KPL_FORCE)
    if hot_due:
        state["last_check"]["hot"] = now.timestamp()
    if sector_due:
        state["last_check"]["sector"] = now.timestamp()
    if sentiment_due:
        state["last_check"]["sentiment"] = now.timestamp()
    if kpl_due:
        state["last_check"]["kpl"] = now.timestamp()

    # 同花顺热榜新面孔 + 人气排名跃升（降频检查；当天每只票只提醒一次）
    hot_source = ""
    hot_snapshot = None
    hot_rank_snapshot = None
    em_hot_rank_snapshot = None
    if hot_due:
        try:
            hot_lines, hot_source, hot_snapshot, hot_rank_snapshot = run_hot(state, now)
            hits.extend(hot_lines)
        except Exception as e:
            log(f"热榜监控异常（不影响其它信号）：{type(e).__name__}: {e}")
        try:
            em_lines, em_hot_rank_snapshot = run_em_hot(state, now)
            hits.extend(em_lines)
        except Exception as e:
            log(f"东财人气榜监控异常（不影响其它信号）：{type(e).__name__}: {e}")
    else:
        log(f"本轮跳过热榜人气（含东财人气榜，每 {AUX_ALERT_MINUTES} 分钟检查一次，{now:%H:%M}）")

    # 板块轮动：行业 + 题材概念各跑一套，独立快照/去重（默认每 5 分钟检查一次）
    sector_source = ""
    sector_prev = None
    sector_top = None
    concept_source = ""
    concept_prev = None
    concept_top = None
    if sector_due:
        try:
            sector_lines, sector_source, sector_prev, sector_top = run_sector(state, now, "industry")
            hits.extend(sector_lines)
        except Exception as e:
            log(f"行业板块轮动异常（不影响其它信号）：{type(e).__name__}: {e}")
        try:
            concept_lines, concept_source, concept_prev, concept_top = run_sector(state, now, "concept")
            hits.extend(concept_lines)
        except Exception as e:
            log(f"概念板块轮动异常（不影响其它信号）：{type(e).__name__}: {e}")
    else:
        log(f"本轮跳过板块轮动（每 {SECTOR_ALERT_MINUTES} 分钟检查一次，{now:%H:%M}）")

    # 开盘啦题材强度 + 市场情绪（独立快照/去重，每 KPL_ALERT_MINUTES 分钟检查一次）
    kpl_source = ""
    kpl_theme_snapshot = None
    kpl_senti_snapshot = None
    if kpl_due:
        try:
            kpl_lines, kpl_source, kpl_theme_snapshot, kpl_senti_snapshot = run_kpl(state, now)
            hits.extend(kpl_lines)
        except Exception as e:
            log(f"开盘啦监控异常（不影响其它信号）：{type(e).__name__}: {e}")
    else:
        log(f"本轮跳过开盘啦（每 {KPL_ALERT_MINUTES} 分钟检查一次，{now:%H:%M}）")

    # 市场情绪：指数急跌 + 市场宽度双确认，黄/红两级当天各推一次
    sentiment_source = ""
    if sentiment_due:
        try:
            sentiment_lines, sentiment_source = run_market_sentiment(state, now)
            hits.extend(sentiment_lines)
        except Exception as e:
            log(f"市场情绪异常（不影响其它信号）：{type(e).__name__}: {e}")
    else:
        log(f"本轮跳过市场情绪（每 {SENTIMENT_ALERT_MINUTES} 分钟检查一次，{now:%H:%M}）")

    # 涨停/炸板摘要：每天两次（默认 11:30、14:45），一次汇总成一条并入其它提醒
    zt_source = ""
    try:
        zt_lines, zt_source = run_zt_summary(state, now)
        hits.extend(zt_lines)
    except Exception as e:
        log(f"涨停摘要异常（不影响其它信号）：{type(e).__name__}: {e}")

    # 监控股事件类提醒（龙虎榜 + 公告/业绩预告/解禁）：每 EVENT_ALERT_MINUTES 查一次，
    # 盘后 17:30 另有独立 post_close 分支兜底，去重键保证两处不重复推。
    event_lines, event_source = [], ""
    event_due = _interval_due(state, "events", EVENT_ALERT_MINUTES, now,
                              FORCE_RUN or EVENT_FORCE)
    if event_due:
        state["last_check"]["events"] = now.timestamp()
        try:
            event_lines, event_source = run_event_alerts(state, now, rules)
            hits.extend(event_lines)
        except Exception as e:
            log(f"监控股事件提醒异常（不影响其它信号）：{type(e).__name__}: {e}")
    else:
        log(f"本轮跳过事件类提醒（每 {EVENT_ALERT_MINUTES} 分钟检查一次，{now:%H:%M}）")

    # 14:45 强烈推荐：三类跃升点名个股累积成候选池，到点按涨幅挑前 N 独立推一条。
    # 独立推送、独立去重（state strong_pick_done），不与其它提醒混推。
    strong_force = FORCE_RUN or STRONG_PICK_FORCE
    strong_lines = []
    try:
        strong_lines, _ = run_strong_pick(state, now, force=strong_force)
    except Exception as e:
        log(f"强烈推荐异常（不影响其它信号）：{type(e).__name__}: {e}")

    # W-C 周线选股：每天收盘后一次，独立推送+按信号日去重，内部自判时段。
    # 抓取较重（约1分钟），仅到点那轮真正执行，其余轮次内部快速跳过。
    wc_force = WC_PICK_FORCE or (FORCE_RUN and WC_PICK_ENABLED)
    try:
        run_wc_pick(state, now, force=wc_force)
    except Exception as e:
        log(f"W-C选股异常（不影响其它信号）：{type(e).__name__}: {e}")

    normal_lines = normal_sell_lines + normal_buy_lines
    if not hits and not sig_lines and not normal_lines:
        log("本轮无触发条件")
        state["sig_cursor"].update(pending_cursors)
        if hot_snapshot:
            state["hot_prev"] = hot_snapshot   # 无提醒也推进基线，避免重复判新
        if hot_rank_snapshot is not None:
            state["hot_rank_prev"] = hot_rank_snapshot   # 人气排名基线同步推进
        if em_hot_rank_snapshot is not None:
            state["em_hot_rank_prev"] = em_hot_rank_snapshot  # 东财人气排名基线同步推进
        if sector_prev is not None:
            state["sector_prev"] = sector_prev   # 无提醒也推进排名基线
        if sector_top is not None:
            state["sector_top"] = sector_top
        if concept_prev is not None:
            state["concept_prev"] = concept_prev
        if concept_top is not None:
            state["concept_top"] = concept_top
        _commit_kpl(state, kpl_theme_snapshot, kpl_senti_snapshot)
        save_state(state)
        return 0

    now_text = f"{now:%Y-%m-%d %H:%M:%S} (UTC+8)"

    # 尾盘静默（SIGNAL_PUSH_CUTOFF，默认 14:55）：到点后买卖信号照常计算、记入
    # signal_log、推进游标与去重键（收盘报告数据完整），但清空待发内容不推送钉钉。
    # 注意：不能靠「推送失败回滚」来实现，否则去重键/游标被回滚会导致下一轮反复重推。
    if signal_muted and (sig_lines or normal_lines):
        log(f"已过 {SIGNAL_PUSH_CUTOFF}，本轮 {len(sig_lines)} 条BS信号 + "
            f"{len(normal_lines)} 条普通BS点静默不推送（信号已记录，日报不受影响）")
        sig_lines = []
        normal_lines = []

    # ① 买卖信号最高优先级：本轮全部信号合并成一条钉钉，先于其它合并提醒发出。
    sig_title = f"【BS提醒·最高优先级】{DINGTITLE}"
    sig_src = source + (f"＋{sig_source}" if sig_source else "")
    signal_ok = True
    if sig_lines:
        if SIGNAL_SOLO_MERGE:
            # 合并模式（默认）：多条买卖信号放进同一条消息，标题/尾注各出现一次
            mention = mention_prefix(sig_lines)
            sig_text = (f"### {sig_title}\n\n"
                        + mention
                        + "\n".join(sig_lines)
                        + f"\n\n> 优先级：最高｜共 {len(sig_lines)} 条｜数据源：{sig_src}｜{now_text}")
            if KEYWORD and KEYWORD not in sig_text:
                sig_text += f"\n\n<!-- {KEYWORD} -->"
            signal_ok = send_dingtalk(sig_title, sig_text,
                                      at_mobiles=MENTION_MOBILES if mention else None)
            log(f"买卖提醒 {len(sig_lines)} 条合并为 1 条最高优先级推送："
                f"{'成功' if signal_ok else '失败'}"
                + ("（含 @名单）" if mention else ""))
        else:
            # 逐条模式（旧行为，设 SIGNAL_SOLO_MERGE=0 恢复）
            for line in sig_lines:
                mention = mention_prefix([line])
                sig_text = (f"### {sig_title}\n\n"
                            f"{mention}{line}\n\n"
                            f"> 优先级：最高｜数据源：{sig_src}｜{now_text}")
                if KEYWORD and KEYWORD not in sig_text:
                    sig_text += f"\n\n<!-- {KEYWORD} -->"
                if not send_dingtalk(sig_title, sig_text,
                                     at_mobiles=MENTION_MOBILES if mention else None):
                    signal_ok = False
            log(f"买卖提醒 {len(sig_lines)} 条逐条单独推送："
                f"{'成功' if signal_ok else '失败'}")

    # ② 普通买卖点（普通买+跌破阻力线普通卖）合并成一条独立钉钉，
    #    不和板块/人气/概念混推。可由 NORMAL_SIGNAL_SOLO=0 回退并入合并提醒。
    normal_ok = True
    if normal_lines and NORMAL_SIGNAL_SOLO:
        normal_title = f"【普通BS点】{DINGTITLE}"
        mention = mention_prefix(normal_lines)
        normal_text = (f"### {normal_title}\n\n"
                       + mention
                       + "\n".join(normal_lines)
                       + f"\n\n> 数据源：{sig_src}｜{now_text}")
        if KEYWORD and KEYWORD not in normal_text:
            normal_text += f"\n\n<!-- {KEYWORD} -->"
        normal_ok = send_dingtalk(normal_title, normal_text,
                                  at_mobiles=MENTION_MOBILES if mention else None)
        log(f"普通买卖点 {len(normal_lines)} 条合并独立推送："
            f"{'成功' if normal_ok else '失败'}"
            + ("（含 @名单）" if mention else ""))
    elif normal_lines:
        # 回退模式：普通信号并回合并提醒
        hits = [fmt_type("普通买卖点")] + normal_lines + hits

    # ③ 其余提醒仍合并成一条：省钉钉额度，也避开 20 条/分钟限流。
    other_ok = True
    if hits:
        src_parts = [source]
        if sig_source and (not SIGNAL_SOLO_PUSH or normal_lines):
            src_parts.append(sig_source)
        for extra in (move_source, level_source, picker_source, auction_source,
                      hot_source, sector_source, concept_source, kpl_source, sentiment_source,
                      zt_source, event_source):
            if extra:
                src_parts.append(extra)
        src_parts = [p for p in src_parts if p]
        # 数据源尾注精简：默认最多显示前 3 个源，其余折叠成「等 N 源」
        # （原来会把 10 个源名全拼上，一条告警正文没几行、尾注却占半屏）
        if SRC_LABEL_MAX > 0 and len(src_parts) > SRC_LABEL_MAX:
            src_label = ("＋".join(src_parts[:SRC_LABEL_MAX])
                         + f" 等{len(src_parts)}源")
        else:
            src_label = "＋".join(src_parts) or "-"
        text = (f"### {DINGTITLE}\n\n"
                + "\n".join(hits)
                + f"\n\n> 数据源：{src_label}｜{now_text}")
        if KEYWORD and KEYWORD not in text:
            text += f"\n\n<!-- {KEYWORD} -->"
        other_ok = send_dingtalk(DINGTITLE, text)
        if other_ok:
            log(f"其它提醒推送成功，共 {len(hits)} 条告警")

    # ③ 分别提交/回滚：买卖信号与其它提醒各自独立，一边失败不影响另一边。
    #    某一边失败时只回滚那一边本轮新增的 fired 键，下一轮自动重试，避免漏报。
    cursor_ok = signal_ok and normal_ok and (SIGNAL_SOLO_PUSH or other_ok)
    keep = dict(fired_before)
    for k, v in fired.items():
        if k in fired_before:
            continue
        if k in signal_fired_keys:
            if signal_ok:
                keep[k] = v
        elif k in normal_fired_keys:
            # 普通买卖点的去重键跟着「普通买卖点」这条推送成功与否提交
            if normal_ok:
                keep[k] = v
        elif k in log_only_fired_keys:
            # 软分档仅记录的买点：无推送通道，去重键与游标同步提交即可
            if cursor_ok:
                keep[k] = v
        elif other_ok:
            keep[k] = v
    state["fired"] = keep
    if cursor_ok:
        state["sig_cursor"].update(pending_cursors)
    elif pending_cursors:
        log("分时信号游标保持不动，下一轮将重新检查并重推")

    if other_ok:
        if hot_snapshot:
            state["hot_prev"] = hot_snapshot   # 推送成功才推进热榜基线
        if hot_rank_snapshot is not None:
            state["hot_rank_prev"] = hot_rank_snapshot   # 人气排名基线同上
        if em_hot_rank_snapshot is not None:
            state["em_hot_rank_prev"] = em_hot_rank_snapshot  # 东财人气排名基线同上
        if sector_prev is not None:
            state["sector_prev"] = sector_prev   # 推送成功才推进板块排名基线
        if sector_top is not None:
            state["sector_top"] = sector_top
        if concept_prev is not None:
            state["concept_prev"] = concept_prev  # 概念快照同上，成功才推进
        if concept_top is not None:
            state["concept_top"] = concept_top
        _commit_kpl(state, kpl_theme_snapshot, kpl_senti_snapshot)
    else:
        state["sentiment_fired"] = sentiment_fired_before
        log("其它提醒推送失败，已回滚对应触发状态，下一轮将重试")
    if sig_lines and not signal_ok:
        log("买卖提醒推送失败，已回滚本轮信号去重与游标，下一轮将重推")
    if resist_lines and not signal_ok:
        # 阻力预警并入最高优先级那条推送；失败则回滚逼近状态，下一轮重新判断
        state["resist_near"] = resist_before
        log("阻力线预警推送失败，已回滚逼近状态，下一轮将重试")
    if normal_lines and not normal_ok:
        log("普通买卖点推送失败，已回滚其去重键与游标，下一轮将重推")
    if (not signal_ok or not normal_ok or not other_ok) and not WEBHOOK:
        log("未配置 Webhook，已回滚触发状态（配置后下一轮会重新提醒）")
    save_state(state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
