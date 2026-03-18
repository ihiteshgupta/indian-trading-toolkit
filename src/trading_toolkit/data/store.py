"""
store.py — Drop-in Redis replacement using memory + JSON files.

Replaces Redis entirely. Supports the async Redis interface used across
the backend so no other file needs to change except main.py (which
instantiates the connection).

Persistence: key-value data is flushed to ~/.kite-mcp/store.json on every
write, so state survives restarts. Pub/sub is in-memory only (fine — it's
only used for live WebSocket streaming within the same process).

Usage:
    from trading_toolkit.data.store import LocalStore
    store = LocalStore()
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

STORE_FILE = Path(os.environ.get("TOKEN_DIR", str(Path.home() / ".kite-mcp"))) / "store.json"


class LocalPubSub:
    """In-memory pub/sub that mimics aioredis PubSub."""

    def __init__(self, store: "LocalStore"):
        self._store = store
        self._channels: dict[str, asyncio.Queue] = {}

    async def subscribe(self, *channels: str) -> None:
        for ch in channels:
            if ch not in self._channels:
                self._channels[ch] = asyncio.Queue()
            self._store._subscribers.setdefault(ch, []).append(self._channels[ch])

    async def unsubscribe(self, *channels: str) -> None:
        for ch in channels:
            q = self._channels.pop(ch, None)
            if q and ch in self._store._subscribers:
                try:
                    self._store._subscribers[ch].remove(q)
                except ValueError:
                    pass

    async def get_message(self, ignore_subscribe_messages: bool = True, timeout: float = 0.01):
        for ch, q in self._channels.items():
            try:
                data = q.get_nowait()
                return {"type": "message", "channel": ch, "data": data}
            except asyncio.QueueEmpty:
                continue
        await asyncio.sleep(timeout)
        return None

    async def close(self) -> None:
        await self.unsubscribe(*list(self._channels.keys()))


class LocalStore:
    """
    Async key-value store that mimics the aioredis.Redis interface.

    Supports: get, set, delete, exists, expire, hset, hget, hgetall,
              sadd, srem, smembers, keys, ping, publish, pubsub, aclose.

    Persistence: all string/hash/set data is saved to STORE_FILE on write.
    """

    def __init__(self):
        self._data: dict[str, Any] = {}          # key -> value (str/dict/set)
        self._expiry: dict[str, float] = {}       # key -> unix timestamp
        self._subscribers: dict[str, list[asyncio.Queue]] = {}
        self._load()

    # -- Persistence -----------------------------------------------------------

    def _load(self) -> None:
        try:
            if STORE_FILE.exists():
                raw = json.loads(STORE_FILE.read_text())
                # Restore sets as Python sets
                for k, v in raw.get("data", {}).items():
                    if isinstance(v, list):
                        self._data[k] = set(v)
                    else:
                        self._data[k] = v
                self._expiry = raw.get("expiry", {})
                logger.debug("LocalStore loaded %d keys from %s", len(self._data), STORE_FILE)
        except Exception as e:
            logger.warning("LocalStore load failed: %s", e)

    def _save(self) -> None:
        try:
            STORE_FILE.parent.mkdir(parents=True, exist_ok=True)
            serialisable = {
                k: list(v) if isinstance(v, set) else v
                for k, v in self._data.items()
            }
            STORE_FILE.write_text(json.dumps(
                {"data": serialisable, "expiry": self._expiry}, default=str
            ))
        except Exception as e:
            logger.warning("LocalStore save failed: %s", e)

    def _is_expired(self, key: str) -> bool:
        exp = self._expiry.get(key)
        if exp and time.time() > exp:
            self._data.pop(key, None)
            self._expiry.pop(key, None)
            return True
        return False

    # -- Core ops --------------------------------------------------------------

    async def ping(self) -> bool:
        return True

    async def get(self, key: str) -> Optional[str]:
        if self._is_expired(key):
            return None
        val = self._data.get(key)
        return val if isinstance(val, str) else None

    async def set(self, key: str, value: str, ex: Optional[int] = None) -> bool:
        self._data[key] = value
        if ex:
            self._expiry[key] = time.time() + ex
        self._save()
        return True

    async def setex(self, key: str, seconds: int, value: str) -> bool:
        """Redis-compatible setex(key, ttl, value) alias."""
        return await self.set(key, value, ex=seconds)

    async def delete(self, *keys: str) -> int:
        count = 0
        for k in keys:
            if k in self._data:
                del self._data[k]
                self._expiry.pop(k, None)
                count += 1
        self._save()
        return count

    async def exists(self, *keys: str) -> int:
        return sum(1 for k in keys if k in self._data and not self._is_expired(k))

    async def expire(self, key: str, seconds: int) -> bool:
        if key in self._data:
            self._expiry[key] = time.time() + seconds
            return True
        return False

    async def keys(self, pattern: str = "*") -> list[str]:
        import fnmatch
        return [k for k in self._data if not self._is_expired(k) and fnmatch.fnmatch(k, pattern)]

    # -- Hash ops --------------------------------------------------------------

    async def hset(self, key: str, field: str = None, value: str = None,
                   mapping: dict = None) -> int:
        if not isinstance(self._data.get(key), dict):
            self._data[key] = {}
        if mapping:
            self._data[key].update({str(k): str(v) for k, v in mapping.items()})
            self._save()
            return len(mapping)
        if field is not None:
            self._data[key][str(field)] = str(value) if value is not None else ""
            self._save()
            return 1
        return 0

    async def hget(self, key: str, field: str) -> Optional[str]:
        if self._is_expired(key):
            return None
        return self._data.get(key, {}).get(str(field))

    async def hgetall(self, key: str) -> dict:
        if self._is_expired(key):
            return {}
        val = self._data.get(key, {})
        return val if isinstance(val, dict) else {}

    async def hdel(self, key: str, *fields: str) -> int:
        h = self._data.get(key, {})
        count = sum(1 for f in fields if h.pop(str(f), None) is not None)
        if count:
            self._save()
        return count

    # -- Set ops ---------------------------------------------------------------

    async def sadd(self, key: str, *values: str) -> int:
        if not isinstance(self._data.get(key), set):
            self._data[key] = set()
        before = len(self._data[key])
        self._data[key].update(str(v) for v in values)
        self._save()
        return len(self._data[key]) - before

    async def srem(self, key: str, *values: str) -> int:
        s = self._data.get(key, set())
        count = sum(1 for v in values if str(v) in s)
        for v in values:
            s.discard(str(v))
        if count:
            self._save()
        return count

    async def smembers(self, key: str) -> set:
        if self._is_expired(key):
            return set()
        val = self._data.get(key, set())
        return val if isinstance(val, set) else set()

    # -- Pub/Sub ---------------------------------------------------------------

    async def publish(self, channel: str, message: str) -> int:
        queues = self._subscribers.get(channel, [])
        for q in queues:
            try:
                q.put_nowait(message)
            except asyncio.QueueFull:
                pass
        return len(queues)

    def pubsub(self) -> LocalPubSub:
        return LocalPubSub(self)

    # -- Cleanup ---------------------------------------------------------------

    async def aclose(self) -> None:
        self._save()
        logger.info("LocalStore closed and saved.")
