#!/usr/bin/env python3
"""给英文游戏名配中文名。

优先级（前面失败自动退到后面，任何一步出错都不影响推送）
1. data/zh_names.json 里人工维护的译名（可用它纠正机器译名）；
2. Steam 商店 l=schinese 的官方中文店名（最准，但只有部分游戏有）；
3. 机器翻译：clients5.google.com → translate.googleapis.com；
4. 全都拿不到 → 保留英文原名。

拿到的译名会写回 data/zh_names.json，下次直接命中，不再重复请求。
只有环境变量 ZH_TITLES=1 时才联网，离线单元测试不受影响。
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

CJK = re.compile(r"[\u4e00-\u9fff]")
_PAREN = re.compile(r"[\(（]\s*(?:steam|epic(?:\s*games\s*store)?)\s*[\)）]", re.I)
_SUFFIX = re.compile(r"\b(?:key\s*)?(?:giveaway|free\s*game)\b", re.I)
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
_STEAM_SEARCH = "https://store.steampowered.com/api/storesearch/"
_GOOGLE_CLIENTS5 = "https://clients5.google.com/translate_a/t"
_GOOGLE_GTX = "https://translate.googleapis.com/translate_a/single"

ROOT = os.path.dirname(os.path.abspath(__file__))
DICT_PATH = os.path.join(ROOT, "data", "zh_names.json")

_memory: dict[str, str] = {}
_loaded = False


def enabled() -> bool:
    return os.environ.get("ZH_TITLES", "").strip().lower() in {"1", "true", "yes", "on"}


def _normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", str(text or "")).casefold()
    t = _PAREN.sub(" ", t)
    t = _SUFFIX.sub(" ", t)
    return re.sub(r"[^a-z0-9]+", "", t)


def _clean(text: str) -> str:
    t = _PAREN.sub(" ", str(text or ""))
    t = _SUFFIX.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip(" -–—:：|")
    return t


def _load_dict() -> dict[str, str]:
    global _loaded, _memory
    if _loaded:
        return _memory
    _loaded = True
    try:
        with open(DICT_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            _memory = {}
            for raw_key, raw_val in data.items():
                value = str(raw_val).strip()
                key = _normalize(str(raw_key)) or str(raw_key).strip().lower()
                if key and value:
                    _memory[key] = value
    except (OSError, ValueError):
        _memory = {}
    return _memory


def _save_dict(log=None) -> None:
    try:
        os.makedirs(os.path.dirname(DICT_PATH), exist_ok=True)
        with open(DICT_PATH, "w", encoding="utf-8") as fh:
            json.dump(dict(sorted(_memory.items())), fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    except OSError as exc:
        if log:
            log(f"译名缓存写入失败: {type(exc).__name__}")


def _get_json(url: str, timeout: int = 8):
    req = Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _get_text(url: str, timeout: int = 8) -> str:
    req = Request(url, headers={"User-Agent": _UA})
    with urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def _ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if longer.startswith(shorter) or shorter in longer:
        return len(shorter) / len(longer)
    common = sum(1 for ch in set(shorter) if ch in longer)
    return common / max(len(set(a)), len(set(b)))


def _steam_official(title: str) -> str | None:
    query = urlencode({"term": _clean(title) or title, "l": "schinese", "cc": "cn"})
    found = _get_json(f"{_STEAM_SEARCH}?{query}")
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
    name = (best or {}).get("name")
    if isinstance(name, str) and CJK.search(name) and best_ratio >= 0.75:
        return name.strip()
    return None


def _mt_clients5(title: str) -> str | None:
    query = urlencode({"client": "dict-chrome-ex", "sl": "en", "tl": "zh-CN", "q": _clean(title) or title})
    data = _get_json(f"{_GOOGLE_CLIENTS5}?{query}")
    if isinstance(data, list):
        text = "".join(str(x) for x in data if isinstance(x, str))
        if CJK.search(text):
            return text.strip()
    return None


def _mt_gtx(title: str) -> str | None:
    query = urlencode({"client": "gtx", "sl": "en", "tl": "zh-CN", "dt": "t", "q": _clean(title) or title})
    data = _get_json(f"{_GOOGLE_GTX}?{query}")
    try:
        text = "".join(seg[0] for seg in data[0] if seg and seg[0]).strip()
    except (TypeError, IndexError, KeyError):
        return None
    return text if CJK.search(text) else None


_PROVIDERS = (
    ("steam", _steam_official),
    ("mt-clients5", _mt_clients5),
    ("mt-gtx", _mt_gtx),
)


def localize_title(title: str, platform: str = "", log=None) -> str:
    """返回“中文名（English）”；拿不到中文就返回原英文名。"""
    text = str(title or "").strip()
    if not text or not enabled() or CJK.search(text):
        return text
    key = _normalize(text)
    if not key:
        return text

    table = _load_dict()
    zh = table.get(key, "")
    source = "dict" if zh else ""

    if not zh:
        for name, provider in _PROVIDERS:
            try:
                zh = provider(text) or ""
            except Exception as exc:  # 网络/格式异常都不该影响推送
                if log:
                    log(f"中文化跳过 {name}: {type(exc).__name__}")
                zh = ""
            if zh:
                source = name
                table[key] = zh
                _save_dict(log)
                break

    if zh:
        if log:
            log(f"中文化[{source}]: {text} -> {zh}")
        english = _clean(text) or text
        return f"{zh}（{english}）"
    if log:
        log(f"中文化: 未取到译名，保留英文 {text}")
    return text
