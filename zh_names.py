#!/usr/bin/env python3
"""给英文游戏名配中文名。

策略（按顺序，全部失败就原样返回英文，绝不让推送挂掉）
1. 名字里已有中文 → 直接用；
2. 命中本地缓存 → 直接用；
3. 查 Steam 商店搜索（简体中文）拿官方译名，并用英文名做相似度校验，避免张冠李戴；
4. 都不行 → 保留英文。

只在环境变量 ZH_TITLES=1 时才联网，离线测试不受影响。
"""
from __future__ import annotations

import difflib
import json
import os
import re
import unicodedata
from urllib.parse import urlencode
from urllib.request import Request, urlopen

CJK = re.compile(r"[\u4e00-\u9fff]")
_PAREN = re.compile(r"[\(（]\s*(?:steam|epic(?:\s*games\s*store)?)\s*[\)）]", re.I)
_SUFFIX = re.compile(r"\b(?:key\s*)?(?:giveaway|free\s*game)\b", re.I)
_UA = "EpochTX-FreeGame-Radar/1.0 (+https://github.com/EpochTX/freegame)"
_SEARCH = "https://store.steampowered.com/api/storesearch/"
_DETAILS = "https://store.steampowered.com/api/appdetails"
_MIN_RATIO = 0.82

_cache: dict[str, str] = {}


def enabled() -> bool:
    return os.environ.get("ZH_TITLES", "").strip().lower() in {"1", "true", "yes", "on"}


def _normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", str(text or "")).casefold()
    t = _PAREN.sub(" ", t)
    t = _SUFFIX.sub(" ", t)
    return re.sub(r"[^a-z0-9]+", "", t)


def _get_json(url: str, timeout: int = 8):
    req = Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _steam_name(title: str) -> str | None:
    """用英文名搜到 appid，再用简体中文详情取官方译名。"""
    query = urlencode({"term": title, "l": "english", "cc": "cn"})
    found = _get_json(f"{_SEARCH}?{query}")
    items = found.get("items") if isinstance(found, dict) else None
    if not items:
        return None
    target = _normalize(title)
    best, best_ratio = None, 0.0
    for item in items:
        if not isinstance(item, dict):
            continue
        ratio = difflib.SequenceMatcher(None, target, _normalize(item.get("name", ""))).ratio()
        if ratio > best_ratio:
            best, best_ratio = item, ratio
    if not best or best_ratio < _MIN_RATIO:
        return None
    appid = best.get("id")
    if not appid:
        return None
    detail = _get_json(f"{_DETAILS}?{urlencode({'appids': appid, 'l': 'schinese', 'cc': 'cn'})}")
    node = detail.get(str(appid)) if isinstance(detail, dict) else None
    if isinstance(node, dict) and node.get("success"):
        name = (node.get("data") or {}).get("name")
        if isinstance(name, str) and CJK.search(name):
            return name.strip()
    return None


def localize_title(title: str, platform: str = "", log=None) -> str:
    """返回“中文名（English）”；查不到就返回原英文名。"""
    text = str(title or "").strip()
    if not text or not enabled() or CJK.search(text):
        return text
    key = _normalize(text)
    if not key:
        return text
    if key in _cache:
        zh = _cache[key]
    else:
        try:
            zh = _steam_name(text)
        except Exception:  # 网络/格式异常都不该影响推送
            zh = None
        _cache[key] = zh or ""
    if zh:
        if log:
            log(f"中文化: {text} -> {zh}")
        return f"{zh}（{text}）"
    return text
