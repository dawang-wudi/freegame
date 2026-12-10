#!/usr/bin/env python3
"""每次扫描都推送一条提醒；临期时改用语义更强的通知级别，游戏名尽量中文化。

设计要点
- 不改变 radar.py 的抓取与去重逻辑，只读它产出的 data/current.json。
- 没有临期活动 → level=passive（静默进通知中心，不响铃）；
  有 36 小时内截止的活动 → level=timeSensitive（会响/穿透专注模式）。
- 游戏名走 zh_names.localize_title：Steam 官方简体中文名优先，查不到保留英文。
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

try:
    from zh_names import localize_title
except Exception:  # zh_names.py 缺失也不影响推送
    def localize_title(title, platform="", log=None):
        return title

ROOT = Path(__file__).resolve().parent
CURRENT = ROOT / "data" / "current.json"
BJT = timezone(timedelta(hours=8))
URGENT_HOURS = 36
MAX_LINES = 8
NAME_LEN = 46
LIST_URL = "https://github.com/dawang-wudi/freegame/blob/main/FREE_GAMES.md"


def load_games() -> list[dict]:
    if not CURRENT.exists():
        return []
    try:
        data = json.loads(CURRENT.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return []
    if not isinstance(data, list):
        return []
    return [g for g in data if isinstance(g, dict) and g.get("status", "active") == "active"]


def parse_end(game: dict) -> datetime | None:
    """只信 Epic 的时区信息；Steam 的裸时间按“未知”处理，不擅自换算。"""
    raw = str(game.get("end") or "").strip()
    if not raw or raw in {"N/A", "Unknown"}:
        return None
    has_tz = raw.endswith("Z") or bool(
        len(raw) > 10 and (raw[-6] in "+-" and raw[-3] == ":")
    )
    if game.get("platform") != "Epic" and not has_tz:
        return None
    try:
        stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        return None if game.get("platform") != "Epic" else stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def human_left(end: datetime, now: datetime) -> str:
    left = end - now
    total = int(left.total_seconds())
    if total <= 0:
        return "已到期"
    hours = total // 3600
    if hours < 1:
        return f"剩 {total // 60} 分钟"
    if hours < 48:
        return f"剩 {hours} 小时"
    return f"剩 {hours // 24} 天"


def human_deadline(end: datetime) -> str:
    return end.astimezone(BJT).strftime("%m-%d %H:%M") + " 截止"


def main() -> int:
    url = os.environ.get("BARK_URL", "").strip()
    if not url:
        print("未配置 BARK_URL，跳过提醒。")
        return 0

    now = datetime.now(timezone.utc)
    games = load_games()
    items = [(parse_end(game), game) for game in games]
    items.sort(key=lambda x: (x[0] is None, x[0] or now))

    urgent = [g for end, g in items if end and timedelta(0) < (end - now) <= timedelta(hours=URGENT_HOURS)]
    level = "timeSensitive" if urgent else "passive"

    if not games:
        title = "🎁 免费游戏：当前没有可领取的活动"
        body = "雷达刚查过一遍，暂无限免。有新的会再提醒你。"
    else:
        head = f"{len(games)} 款可领"
        if urgent:
            head += f"，{len(urgent)} 款 {URGENT_HOURS} 小时内截止"
        title = f"🎁 免费游戏｜{head}"
        lines = []
        for end, game in items[:MAX_LINES]:
            raw_name = str(game.get("title") or "未知游戏").strip()
            name = localize_title(raw_name, str(game.get("platform") or ""), log=print)
            if len(name) > NAME_LEN:
                name = name[: NAME_LEN - 1] + "…"
            tail = f"{human_left(end, now)}（{human_deadline(end)}）" if end else "截止时间以页面为准"
            lines.append(f"· {game.get('platform', '')}｜{name}｜{tail}")
        if len(items) > MAX_LINES:
            lines.append(f"· 还有 {len(items) - MAX_LINES} 款，点开看完整清单")
        lines.append("👉 点开清单，逐条跳转领取")
        body = "\n".join(lines)

    payload = json.dumps({
        "title": title,
        "body": body,
        "group": "免费游戏雷达",
        "url": LIST_URL,
        "level": level,
        "isArchive": "1",
    }, ensure_ascii=False).encode("utf-8")

    endpoint = url if url.endswith("/") else url + "/"
    request = Request(endpoint, data=payload, method="POST",
                      headers={"Content-Type": "application/json; charset=utf-8"})
    try:
        with urlopen(request, timeout=20) as response:
            if not 200 <= response.status < 300:
                print(f"提醒推送失败：HTTP {response.status}")
                return 1
    except HTTPError as exc:
        exc.close()
        print(f"提醒推送失败：HTTP {exc.code}")
        return 1
    except (URLError, OSError) as exc:
        print(f"提醒推送失败：{type(exc).__name__}")
        return 1

    print(f"提醒已发送：{len(games)} 款可领，{len(urgent)} 款临期，level={level}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
