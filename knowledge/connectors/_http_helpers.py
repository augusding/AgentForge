"""
知识连接器 — 共享 HTTP 工具层

提供:
- TokenManager: 短期 Token 缓存与自动过期管理
- APIClient: 异步 HTTP 客户端（重试 + 限流）
- extract_json_path: 简易 JSON 路径提取
- strip_html: HTML/XHTML → 纯文本
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)


# ── Token 管理 ─────────────────────────────────────

class _TokenEntry:
    __slots__ = ("token", "expire_at")

    def __init__(self, token: str, expire_at: float):
        self.token = token
        self.expire_at = expire_at


class TokenManager:
    """
    缓存并自动管理短期 Token（飞书/钉钉/OAuth2 Client Credentials）。

    线程安全说明: Python GIL + 单事件循环，dict 读写安全。
    """

    _SAFETY_MARGIN = 300  # 提前 5 分钟视为过期

    def __init__(self) -> None:
        self._tokens: dict[str, _TokenEntry] = {}

    def get_token(self, cache_key: str) -> str | None:
        """返回有效 token；已过期或不存在返回 None。"""
        entry = self._tokens.get(cache_key)
        if entry is None:
            return None
        if time.time() >= entry.expire_at:
            del self._tokens[cache_key]
            return None
        return entry.token

    def set_token(self, cache_key: str, token: str, expires_in: int) -> None:
        """存入 token，TTL 减去安全余量。"""
        ttl = max(expires_in - self._SAFETY_MARGIN, 60)
        self._tokens[cache_key] = _TokenEntry(token, time.time() + ttl)
        logger.debug("Token 已缓存: %s (TTL=%ds)", cache_key, ttl)

    def invalidate(self, cache_key: str) -> None:
        """强制移除缓存的 token。"""
        self._tokens.pop(cache_key, None)


# 模块级单例
token_manager = TokenManager()


# ── 异步 HTTP 客户端 ──────────────────────────────

class APIClient:
    """
    轻量异步 HTTP 客户端，基于 httpx。

    特性:
    - 自动重试 429 / 5xx / 连接错误
    - 指数退避（1s → 2s → 4s ...）
    - 429 时尊重 Retry-After header
    """

    RETRYABLE_STATUS = {429, 500, 502, 503, 504}

    def __init__(
        self,
        base_url: str = "",
        default_headers: dict | None = None,
        timeout: float = 30.0,
        max_retries: int = 3,
        retry_backoff: float = 1.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._headers = default_headers or {}
        self._timeout = timeout
        self._max_retries = max_retries
        self._retry_backoff = retry_backoff

    async def request(
        self,
        method: str,
        path: str,
        *,
        headers: dict | None = None,
        params: dict | None = None,
        json_body: dict | None = None,
    ) -> dict:
        """
        发送 HTTP 请求并返回解析后的 JSON dict。

        Raises:
            RuntimeError: 所有重试失败后
        """
        url = f"{self._base_url}/{path.lstrip('/')}" if self._base_url else path
        merged_headers = {**self._headers, **(headers or {})}

        last_error: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    resp = await client.request(
                        method,
                        url,
                        headers=merged_headers,
                        params=params,
                        json=json_body,
                    )

                if resp.status_code < 400:
                    try:
                        return resp.json()
                    except Exception:
                        return {"_raw_text": resp.text, "_status": resp.status_code}

                if resp.status_code not in self.RETRYABLE_STATUS:
                    # 不可重试的错误
                    error_body = ""
                    try:
                        error_body = resp.text[:500]
                    except Exception:
                        pass
                    raise RuntimeError(
                        f"HTTP {resp.status_code}: {error_body}"
                    )

                # 可重试
                wait = self._retry_backoff * (2 ** attempt)
                if resp.status_code == 429:
                    retry_after = resp.headers.get("Retry-After")
                    if retry_after:
                        try:
                            wait = max(float(retry_after), wait)
                        except ValueError:
                            pass
                logger.warning(
                    "HTTP %d from %s, retry %d/%d in %.1fs",
                    resp.status_code, url, attempt + 1, self._max_retries, wait,
                )
                last_error = RuntimeError(f"HTTP {resp.status_code}")
                await asyncio.sleep(wait)

            except (httpx.ConnectError, httpx.TimeoutException, httpx.ReadTimeout) as exc:
                wait = self._retry_backoff * (2 ** attempt)
                logger.warning(
                    "连接错误 %s: %s, retry %d/%d in %.1fs",
                    url, exc, attempt + 1, self._max_retries, wait,
                )
                last_error = exc
                await asyncio.sleep(wait)

        raise RuntimeError(
            f"请求 {url} 失败（已重试 {self._max_retries} 次）: {last_error}"
        )

    async def get(self, path: str, **kwargs: Any) -> dict:
        return await self.request("GET", path, **kwargs)

    async def post(self, path: str, **kwargs: Any) -> dict:
        return await self.request("POST", path, **kwargs)

    async def put(self, path: str, **kwargs: Any) -> dict:
        return await self.request("PUT", path, **kwargs)

    async def delete(self, path: str, **kwargs: Any) -> dict:
        return await self.request("DELETE", path, **kwargs)


# ── JSON 路径提取 ──────────────────────────────────

def extract_json_path(data: Any, path: str) -> Any:
    """
    简易 JSON 路径提取（点号分隔）。

    支持:
    - "data.items"          → data["data"]["items"]
    - "data.items[0]"       → data["data"]["items"][0]
    - "data.items[*].name"  → [item["name"] for item in data["data"]["items"]]
    - "$"                   → data (root)
    - ""                    → data (root)

    Returns:
        提取的值，路径无效时返回 None
    """
    if not path or path == "$":
        return data

    current = data
    parts = _split_path(path)

    for part in parts:
        if current is None:
            return None

        # 数组通配符 [*]
        if part == "[*]":
            if not isinstance(current, list):
                return None
            # 后续 parts 应用于列表的每个元素
            remaining = ".".join(parts[parts.index(part) + 1:])
            if remaining:
                return [extract_json_path(item, remaining) for item in current]
            return current

        # 数组索引 [N]
        idx_match = re.match(r"^\[(\d+)]$", part)
        if idx_match:
            idx = int(idx_match.group(1))
            if isinstance(current, list) and idx < len(current):
                current = current[idx]
            else:
                return None
            continue

        # 字段名（可能包含 [N] 后缀，如 "items[0]"）
        field_with_idx = re.match(r"^(.+?)\[(\d+)]$", part)
        if field_with_idx:
            field = field_with_idx.group(1)
            idx = int(field_with_idx.group(2))
            if isinstance(current, dict) and field in current:
                current = current[field]
                if isinstance(current, list) and idx < len(current):
                    current = current[idx]
                else:
                    return None
            else:
                return None
            continue

        # 普通字段名
        if isinstance(current, dict):
            current = current.get(part)
        else:
            return None

    return current


def _split_path(path: str) -> list[str]:
    """将路径拆分为段，处理 [*] 和 [N] 标记。"""
    result: list[str] = []
    for segment in path.split("."):
        if not segment:
            continue
        # 检查是否包含独立的 [*]
        if "[*]" in segment:
            before, _, after = segment.partition("[*]")
            if before:
                result.append(before)
            result.append("[*]")
            if after and after.startswith("."):
                after = after[1:]
            if after:
                result.append(after)
        else:
            result.append(segment)
    return result


# ── HTML 转纯文本 ──────────────────────────────────

def strip_html(html_content: str) -> str:
    """
    将 HTML/XHTML 转换为纯文本。

    优先使用 BeautifulSoup4，回退到正则清理。
    用于 Confluence storage format、飞书富文本等。
    """
    if not html_content:
        return ""

    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html_content, "html.parser")
        # 移除 script 和 style 标签
        for tag in soup(["script", "style"]):
            tag.decompose()
        text = soup.get_text(separator="\n")
    except ImportError:
        # 回退：正则清理
        text = re.sub(r"<script[^>]*>.*?</script>", "", html_content, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r"<style[^>]*>.*?</style>", "", text, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"&nbsp;", " ", text)
        text = re.sub(r"&amp;", "&", text)
        text = re.sub(r"&lt;", "<", text)
        text = re.sub(r"&gt;", ">", text)

    # 清理多余空白
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


# ── 辅助 ──────────────────────────────────────────

def make_cache_key(prefix: str, *args: str) -> str:
    """生成 token 缓存键。"""
    raw = "_".join(args)
    if len(raw) > 64:
        raw = hashlib.md5(raw.encode()).hexdigest()[:16]
    return f"{prefix}_{raw}"
