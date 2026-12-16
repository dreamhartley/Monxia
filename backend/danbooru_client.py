"""
Danbooru 抓取客户端（httpx 驱动）

Danbooru 的 Cloudflare 防护会 challenge 伪装成浏览器或使用默认库 UA 的请求。
按照 Danbooru 官方 API 文档使用应用自己的非浏览器 User-Agent，普通 HTTP 客户端
即可直接通过，无需 Playwright / Chromium。

2026-12 实测（VPS 机房 IP 与本机住宅 IP 结果一致）：
  - 最新版 curl_cffi（0.17.x）的 chrome/safari/firefox 指纹模拟仍被 403
    cf-mitigated: challenge；
  - httpx + 自定义 UA（如 Monxia/1.0）访问 API 与 cdn.donmai.us 图片均返回 200；
  - 浏览器 UA、空 UA、python-requests 默认 UA 会被 challenge。

注意事项：
  - User-Agent 必须使用应用自己的标识，不能伪装成浏览器或留空；默认
    Monxia/1.0，可通过环境变量 DANBOORU_USER_AGENT 覆盖。按官方文档，带
    凭据时建议在 UA 中附带自己的 Danbooru 用户 ID，例如 "Monxia/1.0 (user #123)"。
  - Danbooru API 有令牌桶限流（x-rate-limit 响应头），API 请求在客户端内全局
    串行并按返回的 rate 节流；遇到 429 会退避重试。
  - 图片 CDN 使用同一自定义 UA，不需要 API 凭据。

用法（异步）：
    async with DanbooruClient(username=..., api_key=..., concurrency=5) as client:
        count, posts = await client.get_artist_summary("artist_name", limit=10)
"""
import asyncio
import base64
import json
import logging
import os
import random
import time
from typing import Dict, List, Optional, Union
from urllib.parse import urlencode

import httpx

from booru_base import (
    BACKGROUNDS_DIR,  # noqa: F401  (兼容旧的导入路径)
    IMAGES_DIR,       # noqa: F401  (兼容旧的导入路径)
    BooruAuthError,
    BooruClientBase,
    BooruError,
    BooruRateLimitError,
)

logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

DANBOORU_API_BASE = "https://danbooru.donmai.us"

# 应用自己的非浏览器 UA；Cloudflare 会 challenge 浏览器 UA 与默认库 UA。
DANBOORU_USER_AGENT = (
    os.environ.get("DANBOORU_USER_AGENT", "Monxia/1.0").strip() or "Monxia/1.0"
)

# API 请求的最小间隔（秒）。首个响应会根据 x-rate-limit 中的 rate 自适应调整。
DEFAULT_API_INTERVAL = 1.0
MIN_API_INTERVAL = 0.1
MAX_RATE_LIMIT_RETRIES = 3

# 图片 CDN 请求头（UA 由 AsyncClient 统一带上）
IMAGE_HEADERS = {"Accept": "image/avif,image/webp,image/*,*/*;q=0.8"}


def get_auth_header(username: str, api_key: str) -> Dict[str, str]:
    """
    生成 Danbooru API 认证头
    使用 HTTP Basic Auth: base64(username:api_key)
    """
    if not username or not api_key:
        return {}
    credentials = f"{username}:{api_key}"
    encoded = base64.b64encode(credentials.encode()).decode()
    return {"Authorization": f"Basic {encoded}"}


def _parse_retry_after(value: Optional[str]) -> Optional[float]:
    """解析 Retry-After（秒数），无法解析时返回 None"""
    if not value:
        return None
    try:
        return max(0.0, float(value.strip()))
    except (TypeError, ValueError):
        return None


def _is_challenge(response: httpx.Response) -> bool:
    """判断响应是否为 Cloudflare 人机验证页"""
    if response.headers.get("cf-mitigated", "").lower() == "challenge":
        return True
    if response.status_code not in (403, 503):
        return False
    try:
        return "just a moment" in response.text[:1000].lower()
    except Exception:
        return False


def _parse_rate_limit_header(response: httpx.Response) -> Optional[Dict]:
    """解析 x-rate-limit 响应头，失败时返回 None"""
    raw = response.headers.get("x-rate-limit")
    if not raw:
        return None
    try:
        info = json.loads(raw)
    except ValueError:
        return None
    return info if isinstance(info, dict) else None


def _rate_limit_wait_seconds(response: httpx.Response) -> float:
    """根据 x-rate-limit 中的欠账与 Retry-After 估算 429 后应等待的时间"""
    info = _parse_rate_limit_header(response)
    waits = []
    if info:
        try:
            rate = float(info.get("rate", 0))
            cost = float(info.get("cost", 1))
        except (TypeError, ValueError):
            rate, cost = 0.0, 1.0
        limits = info.get("limits")
        if rate > 0 and isinstance(limits, dict) and limits:
            try:
                minimum = min(float(v) for v in limits.values())
            except (TypeError, ValueError):
                minimum = None
            if minimum is not None:
                waits.append((cost - minimum) / rate + 0.5)
    retry_after = _parse_retry_after(response.headers.get("Retry-After"))
    if retry_after is not None:
        waits.append(retry_after)
    if waits:
        return min(max(max(waits), 1.0), 120.0)
    return 5.0


class DanbooruClient(BooruClientBase):
    """httpx 驱动的 Danbooru API 客户端，一个实例对应一次抓取任务。"""

    source = "danbooru"

    def __init__(self, concurrency: int = 5, username: str = "", api_key: str = "",
                 user_agent: Optional[str] = None):
        super().__init__(concurrency=concurrency)
        self.auth_header = get_auth_header(username, api_key)
        self.user_agent = (user_agent or DANBOORU_USER_AGENT).strip() or "Monxia/1.0"
        self._client: Optional[httpx.AsyncClient] = None
        self._api_lock: Optional[asyncio.Lock] = None
        self._api_interval = DEFAULT_API_INTERVAL
        self._last_api_at = 0.0
        self._cooldown_until = 0.0

    @property
    def is_ready(self) -> bool:
        return self._client is not None

    # -------------------------------
    # 生命周期
    # -------------------------------

    async def start(self) -> None:
        if self._client is not None:
            return
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout, connect=10.0),
            follow_redirects=True,
            headers={"User-Agent": self.user_agent},
            limits=httpx.Limits(
                max_connections=max(4, self.concurrency * 2),
                max_keepalive_connections=self.concurrency,
            ),
        )
        self._api_lock = asyncio.Lock()
        self._api_interval = DEFAULT_API_INTERVAL
        self._last_api_at = 0.0
        self._cooldown_until = 0.0
        logging.info("Danbooru HTTP 客户端已就绪（User-Agent: %s）", self.user_agent)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        self._api_lock = None

    # -------------------------------
    # 限流与公共请求
    # -------------------------------

    def _apply_rate_limit(self, response: httpx.Response) -> None:
        """根据 x-rate-limit 响应头自适应 API 请求间隔"""
        info = _parse_rate_limit_header(response)
        if not info:
            return
        try:
            rate = float(info.get("rate", 0))
        except (TypeError, ValueError):
            return
        if rate > 0:
            # 留一点余量，避免卡在令牌桶边界上
            self._api_interval = max(MIN_API_INTERVAL, 1.1 / rate)

    async def _wait_for_api_slot(self) -> None:
        """全局串行地为下一次 API 请求排队（锁内睡眠，保证不并发打 API）"""
        assert self._api_lock is not None
        async with self._api_lock:
            now = time.monotonic()
            target = max(self._last_api_at + self._api_interval, self._cooldown_until)
            if target > now:
                await asyncio.sleep(target - now)
            self._last_api_at = time.monotonic() + random.uniform(0, 0.03)

    # -------------------------------
    # API 请求
    # -------------------------------

    async def get_json(
        self,
        url_path: str,
        params: Optional[Dict[str, str]] = None,
        auth_header: Optional[Dict[str, str]] = None,
        timeout: int = 30,
    ) -> Optional[Union[Dict, List]]:
        """
        GET Danbooru API 并解析 JSON。
        url_path 示例: "/counts/posts.json"、"/posts.json"
        被 Cloudflare 拦截时抛出 BooruError；429 限流时退避重试；失败返回 None。
        """
        if self._client is None:
            raise BooruError("Danbooru 客户端尚未启动")

        url = f"{DANBOORU_API_BASE}{url_path}"
        if params:
            url = f"{url}?{urlencode(params)}"
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
        }
        headers.update(auth_header or self.auth_header or {})

        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            await self._wait_for_api_slot()
            try:
                response = await self._client.get(
                    url,
                    headers=headers,
                    timeout=httpx.Timeout(timeout, connect=10.0),
                )
            except httpx.HTTPError as e:
                logging.warning(f"Danbooru 请求失败: {e}")
                return None

            self._apply_rate_limit(response)

            if _is_challenge(response):
                message = (
                    "Danbooru 请求被 Cloudflare 人机验证拦截。请确认 User-Agent "
                    f"（当前: {self.user_agent}）是应用自己的非浏览器标识，"
                    "而不是浏览器或默认库标识；可通过 DANBOORU_USER_AGENT 覆盖"
                )
                logging.error(message)
                raise BooruError(message)

            if response.status_code == 200:
                try:
                    return response.json()
                except ValueError as e:
                    logging.warning(f"解析 JSON 失败 {url_path}: {e}")
                    return None

            if response.status_code == 401:
                raise BooruAuthError(
                    "Danbooru 凭据无效（401），请到设置页检查用户名与 API Key"
                )

            if response.status_code == 429:
                if attempt >= MAX_RATE_LIMIT_RETRIES:
                    raise BooruRateLimitError(
                        "Danbooru 持续返回 429（API 限流），重试次数已用尽"
                    )
                wait_seconds = _rate_limit_wait_seconds(response)
                wait_seconds = min(max(wait_seconds, 1.0), 120.0)
                self._cooldown_until = max(
                    self._cooldown_until, time.monotonic() + wait_seconds
                )
                logging.warning(
                    "Danbooru 触发 API 限流（429），暂停 %.1f 秒后重试（第 %d/%d 次）",
                    wait_seconds, attempt + 1, MAX_RATE_LIMIT_RETRIES,
                )
                continue

            logging.warning(f"Danbooru 请求失败: HTTP {response.status_code} {url_path}")
            return None

        return None

    async def get_post_count(self, artist_tag: str) -> Optional[int]:
        """获取画师作品数量: GET /counts/posts.json?tags={artist_tag}"""
        data = await self.get_json("/counts/posts.json", {"tags": artist_tag})
        if isinstance(data, dict):
            return data.get("counts", {}).get("posts")
        return None

    async def get_posts(self, artist_tag: str, limit: int = 10) -> List[Dict]:
        """
        获取帖子列表: GET /posts.json?tags={artist_tag}&limit={limit}
        返回统一结构: {'id', 'image_url', 'preview_url', 'tags'}
        """
        data = await self.get_json("/posts.json", {"tags": artist_tag, "limit": limit})
        posts = data if isinstance(data, list) else []
        normalized = []
        for post in posts:
            if not isinstance(post, dict):
                continue
            image_url = post.get("large_file_url") or post.get("file_url") or ""
            if not image_url:
                continue
            normalized.append({
                "id": post.get("id"),
                "image_url": image_url,
                "preview_url": post.get("preview_file_url") or image_url,
                "tags": post.get("tag_string", ""),
            })
        return normalized

    # -------------------------------
    # 图片下载
    # -------------------------------

    async def _fetch_bytes(self, url: str, timeout: int = 30) -> Optional[bytes]:
        """下载图片字节；429 时稍等重试一次，被 Cloudflare 拦截时放弃该图"""
        if self._client is None:
            raise BooruError("Danbooru 客户端尚未启动")

        for attempt in range(2):
            try:
                response = await self._client.get(
                    url,
                    headers=IMAGE_HEADERS,
                    timeout=httpx.Timeout(timeout, connect=10.0),
                )
            except httpx.HTTPError as e:
                logging.warning(f"下载图片失败: {url[:80]} - {e}")
                return None

            if response.status_code == 200:
                content_type = response.headers.get("content-type", "")
                if not content_type.startswith("image/"):
                    logging.warning(
                        "Danbooru CDN 返回非图片内容（%s），已跳过: %s",
                        content_type, url[:80],
                    )
                    return None
                return response.content

            if response.status_code == 429 and attempt == 0:
                wait_seconds = (
                    _parse_retry_after(response.headers.get("Retry-After")) or 2.0
                )
                logging.warning(
                    "Danbooru 图片 CDN 限流（429），等待 %.1f 秒后重试: %s",
                    wait_seconds, url[:80],
                )
                await asyncio.sleep(wait_seconds)
                continue

            if _is_challenge(response):
                logging.warning(f"图片下载被 Cloudflare 拦截: {url[:80]}...")
                return None

            logging.warning(f"图片下载失败: HTTP {response.status_code} {url[:80]}...")
            return None

        return None


__all__ = [
    "DanbooruClient", "get_auth_header", "DANBOORU_API_BASE",
    "DANBOORU_USER_AGENT", "IMAGES_DIR", "BACKGROUNDS_DIR", "BooruAuthError",
]
