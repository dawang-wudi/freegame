#!/usr/bin/env python3
"""给英文游戏名配中文名。

顺序（任何一步失败都不会影响推送）
1. 名字里已有中文 → 原样返回；
2. Steam 商店搜索（简体中文）里的官方中文名 → 优先，最准；
3. 拿不到官方译名时，用机器翻译兜底（Google 翻译公共接口）；
4. 都失败 → 保留英文。

只有环境变量 ZH_TITLES=1 时才联网，离线单元测试不受影响。
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from urllib.parse import urlencode
from urllib.request import Request, urlopen

CJK = re.compile(r"[\u4e00-\u9fff]")
_PAREN = re.compile(r"[\(（]\s*(?:steam|epic(?:\s*games\s*store)?)\s*[\)）]", re.I)
_SUFFIX = re.compile(r"\b(?:key\s*)?(?:giveaway|free\s*game)\b", re.I)
_UA = "Mozilla/5.0 (compatible; FreeGameRadar/1.0)"
_SEARCH = "https://store.steampowered.com/api/storesearch/"
_TRANSLATE = "https://translate.googleapis.com/translate_a/single"

_cache: dict[str, str] = {}


def enabled() -> bool:
    return os.environ.get("ZH_TITLES", "").strip().lower() in {"1", "true", "yes", "on"}


def _normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", str(text or "")).casefold()
    t = _PAREN.sub(" ", t)
    t = _SUFFIX.sub(" ", t)
    return re.sub(r"[^a-z0-9]+", "", t)


def _clean(text: str) -> str:
    """去掉“(Steam) Giveaway / Key Giveaway”这类后缀，用于搜索和翻译。"""
    t = _PAREN.sub(" ", str(text or ""))
    t = _SUFFIX.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip(" -–—:：|")
    return t


def _get_json(url: str, timeout: int = 8):
    req = Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _steam_official(title: str) -> str | None:
    """Steam 商店搜索（l=schinese）直接返回该语言下的官方店名。"""
    query = urlencode({"term": _clean(title) or title, "l": "schinese", "cc": "cn"})
    found = _get_json(f"{_SEARCH}?{query}")
    items = found.get("items") if isinstance(found, dict) else None
    if not items:
        return None
    target = _normalize(title)
    best, best_ratio = None, 0.0
    for item in items:
        if not isinstance(item, dict):
            continue
        ratio = _ratio(target, _normalize(item.get("name", "")))
        if ratio > best_ratio:
            best, best_ratio = item, ratio
    if not best or best_ratio < 0.75:
        return None
    name = best.get("name")
    if isinstance(name, str) and CJK.search(name):
        return name.strip()
    return None


def _ratio(a: str, b: str) -> float:
    """轻量的相似度（避免依赖 difflib 的全量比对开销）。"""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if longer.startswith(shorter) or shorter in longer:
        return len(shorter) / len(longer)
    common = sum(1 for ch in set(shorter) if ch in longer)
    return common / max(len(set(a)), len(set(b)))


def _machine(title: str) -> str | None:
    """Google 翻译公共接口，够用且不需要 key。"""
    text = _clean(title) or title
    if not text:
        return None
    query = urlencode({"client": "gtx", "sl": "en", "tl": "zh-CN", "dt": "t", "q": text})
    data = _get_json(f"{_TRANSLATE}?{query}")
    try:
        parts = data[0]
        out = "".join(seg[0] for seg in parts if seg and seg[0]).strip()
    except (TypeError, IndexError, KeyError):
        return None
    if out and CJK.search(out) and out.casefold() != text.casefold():
        return out
    return None


def localize_title(title: str, platform: str = "", log=None) -> str:
    """返回“中文名（English）”；拿不到中文就返回原英文名。"""
    text = str(title or "").strip()
    if not text or not enabled() or CJK.search(text):
        return text
    key = _normalize(text)
    if not key:
        return text
    if key in _cache:
        zh = _cache[key]
    else:
        zh = ""
        for candidate in (_steam_official, _machine):
            try:
                zh = candidate(text) or ""
            except Exception as exc:  # 网络/格式异常都不该影响推送
                if log:
                    log(f"中文化失败({candidate.__name__}): {type(exc).__name__}: {exc}")
                zh = ""
            if zh:
                break
        if log and not zh:
            log(f"中文化: 未取到译名，保留英文 {text}")
        _cache[key] = zh
    if zh:
        if log:
            log(f"中文化: {text} -> {zh}")
        english = _clean(text) or text
        return f"{zh}（{english}）"
    return text
