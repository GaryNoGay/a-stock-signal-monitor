# -*- coding: utf-8 -*-
"""把日/周/月买卖信号总结渲染成表格化 PNG，供钉钉 markdown 用 ![](url) 内嵌。

钉钉自定义机器人 webhook 不支持 image 消息类型，但 markdown 正文支持 ![](图片URL)，
因此图片需先上传到公开仓库（默认 GaryNoGay/zouguowei），再把 raw 链接写进 markdown。

对外接口：
    render_report_png(payload, font_path=None) -> bytes
    upload_png(png_bytes, filename, token, repo, branch="master") -> (raw_url, err)

payload 结构（全部可选，缺啥少画一块）：
{
  "title": "【每日买卖信号总结】重要提醒",
  "subtitle": "当日（2026-12-10 ~ 2026-12-10）｜共 245 条信号",
  "sections": [
      {"kind": "table", "title": "信号分布", "cols": 2,
       "rows": [[{"t": "买入", "c": "gray"}, {"t": "12 条", "c": "red", "b": 1}], ...]},
      {"kind": "note", "title": "大盘研判", "lines": ["...", "..."]},
  ],
  "footer": "数据源：分时信号历史｜2026-12-10 15:01 (UTC+8)",
}
cell: {"t": 文本, "c": 颜色键(red/green/gray/dark/head), "b": 是否加粗}
"""

import base64
import io
import json
import os
import urllib.parse
import urllib.request
import urllib.error

from PIL import Image, ImageDraw, ImageFont

# ---------- 配色 ----------
BG_TOP = (26, 38, 58)        # 顶部标题栏深蓝
BG_HEADER = (44, 62, 90)     # section 标题条
BG_ROW_A = (255, 255, 255)
BG_ROW_B = (244, 247, 251)
GRID = (214, 222, 232)
TEXT_DARK = (38, 48, 64)
TEXT_GRAY = (110, 122, 140)
TEXT_WHITE = (255, 255, 255)
COLOR = {
    "red": (192, 0, 0),       # 买入 / 上涨 / 高胜率
    "green": (0, 128, 0),     # 卖出 / 下跌 / 低胜率
    "gray": TEXT_DARK,
    "dark": TEXT_DARK,
    "head": TEXT_WHITE,
    "muted": TEXT_GRAY,
    "orange": (200, 110, 0),
}

WIDTH = 960
PAD = 28
ROW_H = 42
SEC_HEAD_H = 40
HEADER_H = 104
FOOTER_H = 52


def _load_font(size, bold=False, font_path=None):
    """按优先级找中文字体：显式路径 > 环境变量 > 脚本同目录 assets > 常见系统路径。"""
    candidates = []
    if font_path:
        candidates.append(font_path)
    if os.environ.get("REPORT_FONT"):
        candidates.append(os.environ["REPORT_FONT"])
    here = os.path.dirname(os.path.abspath(__file__))
    candidates += [
        os.path.join(here, "assets", "NotoSansSC-Regular.otf"),  # 随仓库提交的开源字体（SIL OFL）
        "assets/NotoSansSC-Regular.otf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "assets/NotoSansCJKsc-Regular.otf",
        "assets/wqy-microhei.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
    ]
    for p in candidates:
        if p and os.path.exists(p):
            try:
                if bold and p.lower().endswith(".ttc"):
                    # 微软雅黑 ttc 第二号字形即粗体，加载失败则回退常规
                    try:
                        return ImageFont.truetype(p, size, index=1)
                    except Exception:
                        pass
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    # 兜底（无中文，仅防止崩溃）
    return ImageFont.load_default()


def _tw(draw, text, font):
    """兼容新旧 Pillow 的文字宽度测量。"""
    try:
        box = draw.textbbox((0, 0), text, font=font)
        return box[2] - box[0]
    except Exception:
        return draw.textlength(text, font=font)


def _wrap(draw, text, font, max_w):
    """按像素宽度折行（中文逐字、英文尽量不拆词）。"""
    if not text:
        return [""]
    lines, cur = [], ""
    for ch in text:
        trial = cur + ch
        if _tw(draw, trial, font) > max_w and cur:
            lines.append(cur)
            cur = ch
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def _draw_cell(draw, xy, cell, font, font_b, max_w, color_override=None):
    text = str(cell.get("t", ""))
    ckey = color_override or cell.get("c", "gray")
    col = COLOR.get(ckey, TEXT_DARK)
    f = font_b if cell.get("b") else font
    x, y = xy
    for i, ln in enumerate(_wrap(draw, text, f, max_w)):
        draw.text((x, y + i * (f.size + 4)), ln, font=f, fill=col)
    return len(_wrap(draw, text, f, max_w))


def render_report_png(payload, font_path=None):
    """把结构化 payload 渲染成 PNG，返回 bytes。"""
    f_title = _load_font(34, bold=True, font_path=font_path)
    f_sub = _load_font(21, font_path=font_path)
    f_sec = _load_font(23, bold=True, font_path=font_path)
    f_cell = _load_font(19, font_path=font_path)
    f_cell_b = _load_font(19, bold=True, font_path=font_path)
    f_note = _load_font(19, font_path=font_path)
    f_foot = _load_font(16, font_path=font_path)

    # 先用一个临时画布完成折行高度测算
    probe = Image.new("RGB", (WIDTH, 100))
    pd = ImageDraw.Draw(probe)

    sections = payload.get("sections") or []
    header_h = HEADER_H + (38 if payload.get("subtitle") else 0)
    inner_w = WIDTH - PAD * 2

    prepared = []
    total_h = header_h
    for sec in sections:
        kind = sec.get("kind", "table")
        title = sec.get("title", "")
        item = {"kind": kind, "title": title}
        if kind == "note":
            note_lines = []
            for raw in (sec.get("lines") or []):
                note_lines += _wrap(pd, "• " + str(raw), f_note, inner_w - 16)
            item["lines"] = note_lines
            h = SEC_HEAD_H + len(note_lines) * 30 + 16
        else:
            rows = sec.get("rows") or []
            cols = max(1, int(sec.get("cols") or 2))
            col_w = inner_w // cols
            prepared_rows = []
            sec_h = SEC_HEAD_H
            for row in rows:
                cells = list(row)[:cols]
                cells += [{"t": ""} for _ in range(cols - len(cells))]
                max_lines = 1
                for cell in cells:
                    max_lines = max(max_lines, len(_wrap(
                        pd, str(cell.get("t", "")),
                        f_cell_b if cell.get("b") else f_cell, col_w - 24)))
                sec_h += ROW_H + (max_lines - 1) * 26
                prepared_rows.append((cells, max_lines))
            item["cols"] = cols
            item["rows"] = prepared_rows
            h = sec_h + 12
        item["h"] = h
        prepared.append(item)
        total_h += h
    total_h += FOOTER_H

    img = Image.new("RGB", (WIDTH, total_h), (255, 255, 255))
    d = ImageDraw.Draw(img)

    # 顶部标题栏
    d.rectangle((0, 0, WIDTH, HEADER_H), fill=BG_TOP)
    d.text((PAD, 22), payload.get("title", "买卖信号总结"), font=f_title, fill=TEXT_WHITE)
    if payload.get("subtitle"):
        d.text((PAD, HEADER_H - 26), payload["subtitle"], font=f_sub, fill=(190, 206, 228))

    y = header_h
    for item in prepared:
        d.rectangle((0, y, WIDTH, y + SEC_HEAD_H), fill=BG_HEADER)
        d.text((PAD, y + 8), item["title"], font=f_sec, fill=TEXT_WHITE)
        y += SEC_HEAD_H
        if item["kind"] == "note":
            for ln in item["lines"]:
                d.text((PAD + 8, y + 4), ln, font=f_note, fill=TEXT_DARK)
                y += 30
            y += 16
        else:
            cols, col_w = item["cols"], inner_w // item["cols"]
            idx = 0
            for cells, max_lines in item["rows"]:
                rh = ROW_H + (max_lines - 1) * 26
                d.rectangle((PAD, y, WIDTH - PAD, y + rh),
                            fill=BG_ROW_A if idx % 2 == 0 else BG_ROW_B)
                for ci, cell in enumerate(cells):
                    x0 = PAD + ci * col_w
                    _draw_cell(d, (x0 + 12, y + 9), cell,
                               f_cell_b if cell.get("b") else f_cell, f_cell_b,
                               col_w - 24)
                    if ci < cols - 1:
                        d.line((x0 + col_w, y + 4, x0 + col_w, y + rh - 4), fill=GRID, width=1)
                d.line((PAD, y + rh, WIDTH - PAD, y + rh), fill=GRID, width=1)
                y += rh
                idx += 1
            y += 12
        d.line((0, y - 1, WIDTH, y - 1), fill=GRID, width=1)

    # 页脚
    d.rectangle((0, total_h - FOOTER_H, WIDTH, total_h), fill=(248, 250, 252))
    d.text((PAD, total_h - FOOTER_H + 15), payload.get("footer", ""), font=f_foot, fill=TEXT_GRAY)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _pages_url(repo, path):
    """把 owner/repo 转成 GitHub Pages 的 github.io 链接（走 CDN，国内比 raw 稳）。"""
    owner, _, name = repo.partition("/")
    return "https://{}.github.io/{}/{}".format(owner.lower(), name, path)


def wait_url_ready(url, timeout=180, interval=10):
    """上传后轮询外链，等 GitHub Pages 发布完成（HTTP 200 + 图片类型）再让调用方推送。

    Pages 是异步构建：upload_png 成功只代表文件进了仓库，CDN 通常还要几十秒才发布，
    期间链接是 404；钉钉 markdown 的 ![](url) 由客户端即时拉取，推送时若还是 404
    就会显示破图（2026-12-15 日报曾因此失败）。探测带随机参数绕开 CDN 对 404 的缓存。
    非 Pages 链接（如 raw）在国内网络下不可达，不代表钉钉端不可达，故跳过校验。

    返回 (ready, note)：ready=True 表示链接已可用；note 为诊断摘要（写日志用）。
    """
    if not url:
        return False, "空链接"
    if "github.io/" not in url:
        return True, "非 Pages 链接，跳过校验"
    import time
    deadline = time.monotonic() + max(1, int(timeout or 0))
    gap = max(1, int(interval or 0))
    last, tries = "未探测", 0
    while True:
        tries += 1
        probe = url + ("&" if "?" in url else "?") + "t=" + str(int(time.time() * 1000))
        try:
            req = urllib.request.Request(
                probe, headers={"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                code = getattr(resp, "status", None) or resp.getcode()
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if code == 200:
                    return True, "第{}次探测 HTTP 200 {}".format(tries, ctype)
                last = "HTTP {}".format(code)
        except urllib.error.HTTPError as e:
            last = "HTTP {}".format(e.code)
        except Exception as e:
            last = "{}: {}".format(type(e).__name__, str(e)[:60])
        remain = deadline - time.monotonic()
        if remain <= 0:
            return False, "等待 {}s 仍不可用（{}，共{}次探测）".format(timeout, last, tries)
        time.sleep(min(gap, remain))


def upload_png(png_bytes, filename, token, repo, branch="master", use_pages=True):
    """把 PNG 上传到公开仓库目录，返回 (图片URL, err)。同名文件先取 sha 覆盖。

    use_pages=True 时返回 github.io CDN 链接（钉钉加载更快更稳），失败兜底 raw。
    """
    if not token:
        return None, "未提供 REPORT_IMAGE_TOKEN"
    api = "https://api.github.com"
    path = "reports/{}".format(filename)
    enc_name = urllib.parse.quote(path)
    base = "{}/repos/{}/contents/{}".format(api, repo, enc_name)

    def req(url, method="GET", data=None):
        headers = {
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "User-Agent": "stock-report-image",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        r = urllib.request.Request(url, data=data, method=method, headers=headers)
        with urllib.request.urlopen(r, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else None

    sha = None
    try:
        cur = req(base + "?ref=" + branch)
        sha = cur.get("sha")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            return None, "查询已有文件失败：HTTP {}".format(e.code)
    except Exception as e:
        return None, "查询已有文件失败：{}".format(e)

    payload = {
        "message": "report image: {}".format(filename),
        "content": base64.b64encode(png_bytes).decode("ascii"),
        "branch": branch,
    }
    if sha:
        payload["sha"] = sha
    try:
        req(base, method="PUT", data=json.dumps(payload).encode("utf-8"))
    except Exception as e:
        return None, "上传失败：{}".format(e)
    if use_pages:
        return _pages_url(repo, path), None
    return "https://raw.githubusercontent.com/{}/{}/{}".format(repo, branch, path), None
