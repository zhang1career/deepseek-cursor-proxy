from __future__ import annotations

import hashlib
import json
import threading
import time
from typing import Any

from .config import MysqlConfig

try:
    import pymysql
except ImportError:  # pragma: no cover - exercised when pymysql is absent
    pymysql = None  # type: ignore[assignment]

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS reasoning_cache (
    cache_key VARCHAR(768) NOT NULL,
    reasoning MEDIUMTEXT NOT NULL,
    message_json MEDIUMTEXT NOT NULL,
    created_at DOUBLE NOT NULL,
    PRIMARY KEY (cache_key),
    KEY idx_created_at (created_at)
) ENGINE=InnoDB
  DEFAULT CHARSET=utf8mb4
  COLLATE=utf8mb4_unicode_ci
"""

UPSERT_SQL = """
INSERT INTO reasoning_cache (cache_key, reasoning, message_json, created_at)
VALUES (%s, %s, %s, %s)
ON DUPLICATE KEY UPDATE
    reasoning = VALUES(reasoning),
    message_json = VALUES(message_json),
    created_at = VALUES(created_at)
"""


def normalize_tool_call(tool_call: dict[str, Any]) -> dict[str, Any]:
    function = tool_call.get("function") or {}
    if not isinstance(function, dict):
        function = {}

    arguments = function.get("arguments", "")
    if not isinstance(arguments, str):
        arguments = json.dumps(arguments, ensure_ascii=False, sort_keys=True)

    normalized: dict[str, Any] = {
        "id": tool_call.get("id"),
        "type": tool_call.get("type") or "function",
        "function": {
            "name": function.get("name") or "",
            "arguments": arguments,
        },
    }
    return normalized


def tool_call_signature(tool_call: dict[str, Any]) -> str:
    normalized = normalize_tool_call(tool_call)
    normalized.pop("id", None)
    canonical = json.dumps(
        normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def tool_call_ids(message: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    for tool_call in message.get("tool_calls") or []:
        if isinstance(tool_call, dict) and tool_call.get("id"):
            ids.append(str(tool_call["id"]))
    return ids


def tool_call_names(message: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for tool_call in message.get("tool_calls") or []:
        if not isinstance(tool_call, dict):
            continue
        function = tool_call.get("function")
        if isinstance(function, dict) and function.get("name"):
            names.append(str(function["name"]))
    return names


def message_signature(message: dict[str, Any]) -> str:
    tool_calls = [
        normalize_tool_call(tool_call)
        for tool_call in (message.get("tool_calls") or [])
        if isinstance(tool_call, dict)
    ]
    payload = {
        "content": message.get("content") or "",
        "tool_calls": tool_calls,
    }
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _sha256_json(payload: Any) -> str:
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def canonical_scope_message(message: dict[str, Any]) -> dict[str, Any]:
    canonical: dict[str, Any] = {"role": message.get("role")}
    for key in ("content", "name", "tool_call_id", "prefix"):
        if key in message:
            canonical[key] = message[key]
    if message.get("tool_calls"):
        canonical["tool_calls"] = [
            normalize_tool_call(tool_call)
            for tool_call in message.get("tool_calls") or []
            if isinstance(tool_call, dict)
        ]
    return canonical


def conversation_scope(messages: list[dict[str, Any]], namespace: str = "") -> str:
    scope_messages = [canonical_scope_message(message) for message in messages]
    payload: Any = scope_messages
    if namespace:
        payload = {"namespace": namespace, "messages": scope_messages}
    return _sha256_json(payload)


def turn_context_signature(prior_messages: list[dict[str, Any]]) -> str:
    last_user_index = next(
        (
            index
            for index in range(len(prior_messages) - 1, -1, -1)
            if prior_messages[index].get("role") == "user"
        ),
        -1,
    )
    start_index = 0
    if last_user_index != -1:
        start_index = last_user_index
        while start_index > 0 and prior_messages[start_index - 1].get("role") == "user":
            start_index -= 1

    context_messages = [
        canonical_scope_message(message)
        for message in prior_messages[start_index:]
        if message.get("role") != "system"
    ]
    return _sha256_json(context_messages)


def scoped_reasoning_keys(message: dict[str, Any], scope: str) -> list[str]:
    keys = [f"scope:{scope}:signature:{message_signature(message)}"]
    keys.extend(
        f"scope:{scope}:tool_call:{tool_call_id}"
        for tool_call_id in tool_call_ids(message)
    )
    keys.extend(
        f"scope:{scope}:tool_call_signature:{tool_call_signature(tool_call)}"
        for tool_call in (message.get("tool_calls") or [])
        if isinstance(tool_call, dict)
    )
    keys.extend(
        f"scope:{scope}:tool_name:{tool_name}" for tool_name in tool_call_names(message)
    )
    return keys


def portable_reasoning_keys(
    message: dict[str, Any],
    cache_namespace: str,
    prior_messages: list[dict[str, Any]],
) -> list[str]:
    if not cache_namespace:
        return []

    turn_signature = turn_context_signature(prior_messages)
    keys = [
        f"namespace:{cache_namespace}:turn:{turn_signature}:"
        f"signature:{message_signature(message)}"
    ]
    keys.extend(
        f"namespace:{cache_namespace}:turn:{turn_signature}:"
        f"tool_call:{tool_call_id}"
        for tool_call_id in tool_call_ids(message)
    )
    keys.extend(
        f"namespace:{cache_namespace}:turn:{turn_signature}:"
        f"tool_call_signature:{tool_call_signature(tool_call)}"
        for tool_call in (message.get("tool_calls") or [])
        if isinstance(tool_call, dict)
    )
    keys.extend(
        f"namespace:{cache_namespace}:turn:{turn_signature}:tool_name:{tool_name}"
        for tool_name in tool_call_names(message)
    )
    return keys


class _InMemoryBackend:
    def __init__(self) -> None:
        self._rows: dict[str, tuple[str, str, float]] = {}

    def close(self) -> None:
        return

    def put(self, key: str, reasoning: str, message_json: str, created_at: float) -> None:
        self._rows[key] = (reasoning, message_json, created_at)

    def get(self, key: str) -> str | None:
        row = self._rows.get(key)
        if row is None:
            return None
        return row[0]

    def count(self) -> int:
        return len(self._rows)

    def clear(self) -> int:
        count = len(self._rows)
        self._rows.clear()
        return count

    def delete_older_than(self, cutoff: float) -> int:
        expired = [key for key, (_, _, created_at) in self._rows.items() if created_at < cutoff]
        for key in expired:
            del self._rows[key]
        return len(expired)

    def trim_to_max_rows(self, max_rows: int) -> int:
        if len(self._rows) <= max_rows:
            return 0
        keep_keys = {
            key
            for key, _ in sorted(
                self._rows.items(),
                key=lambda item: item[1][2],
                reverse=True,
            )[:max_rows]
        }
        expired = [key for key in self._rows if key not in keep_keys]
        for key in expired:
            del self._rows[key]
        return len(expired)


class _MysqlBackend:
    def __init__(self, mysql_config: MysqlConfig) -> None:
        if pymysql is None:
            raise RuntimeError(
                "PyMySQL is required for MySQL reasoning cache storage. "
                "Install the package dependencies and retry."
            )
        self._conn = pymysql.connect(
            host=mysql_config.host,
            port=mysql_config.port,
            user=mysql_config.user,
            password=mysql_config.password,
            database=mysql_config.database,
            charset="utf8mb4",
            autocommit=False,
        )
        with self._conn.cursor() as cursor:
            cursor.execute(CREATE_TABLE_SQL)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def put(self, key: str, reasoning: str, message_json: str, created_at: float) -> None:
        with self._conn.cursor() as cursor:
            cursor.execute(UPSERT_SQL, (key, reasoning, message_json, created_at))

    def get(self, key: str) -> str | None:
        with self._conn.cursor() as cursor:
            cursor.execute(
                "SELECT reasoning FROM reasoning_cache WHERE cache_key = %s",
                (key,),
            )
            row = cursor.fetchone()
        if row is None:
            return None
        return str(row[0])

    def count(self) -> int:
        with self._conn.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM reasoning_cache")
            row = cursor.fetchone()
        return int(row[0] if row else 0)

    def clear(self) -> int:
        count = self.count()
        with self._conn.cursor() as cursor:
            cursor.execute("DELETE FROM reasoning_cache")
        return count

    def delete_older_than(self, cutoff: float) -> int:
        with self._conn.cursor() as cursor:
            cursor.execute(
                "DELETE FROM reasoning_cache WHERE created_at < %s",
                (cutoff,),
            )
            return cursor.rowcount if cursor.rowcount != -1 else 0

    def trim_to_max_rows(self, max_rows: int) -> int:
        with self._conn.cursor() as cursor:
            cursor.execute(
                """
                DELETE FROM reasoning_cache
                WHERE cache_key NOT IN (
                    SELECT cache_key FROM (
                        SELECT cache_key
                        FROM reasoning_cache
                        ORDER BY created_at DESC
                        LIMIT %s
                    ) AS keep_rows
                )
                """,
                (max_rows,),
            )
            return cursor.rowcount if cursor.rowcount != -1 else 0

    def commit(self) -> None:
        self._conn.commit()


class ReasoningStore:
    def __init__(
        self,
        mysql_config: MysqlConfig | str,
        max_age_seconds: int | None = None,
        max_rows: int | None = None,
    ) -> None:
        self.max_age_seconds = max_age_seconds
        self.max_rows = max_rows
        self._lock = threading.RLock()
        if mysql_config == ":memory:":
            self._backend: _InMemoryBackend | _MysqlBackend = _InMemoryBackend()
        elif isinstance(mysql_config, MysqlConfig):
            self._backend = _MysqlBackend(mysql_config)
        else:
            raise TypeError(
                "ReasoningStore expects MysqlConfig or ':memory:' for tests"
            )
        self.prune()

    def close(self) -> None:
        with self._lock:
            self._backend.close()

    def put(self, key: str, reasoning: str, message: dict[str, Any]) -> None:
        if not isinstance(reasoning, str):
            return
        message_json = json.dumps(message, ensure_ascii=False, sort_keys=True)
        with self._lock:
            self._backend.put(key, reasoning, message_json, time.time())
            self._prune_locked()
            if isinstance(self._backend, _MysqlBackend):
                self._backend.commit()

    def get(self, key: str) -> str | None:
        with self._lock:
            return self._backend.get(key)

    def store_assistant_message(
        self,
        message: dict[str, Any],
        scope: str,
        cache_namespace: str = "",
        prior_messages: list[dict[str, Any]] | None = None,
    ) -> int:
        if message.get("role") != "assistant":
            return 0
        reasoning = message.get("reasoning_content")
        if not isinstance(reasoning, str):
            return 0

        keys = scoped_reasoning_keys(message, scope)
        if prior_messages is not None:
            keys.extend(
                portable_reasoning_keys(message, cache_namespace, prior_messages)
            )
        keys = list(dict.fromkeys(keys))
        for key in keys:
            self.put(key, reasoning, message)
        return len(keys)

    def lookup_for_message(
        self,
        message: dict[str, Any],
        scope: str,
        cache_namespace: str = "",
        prior_messages: list[dict[str, Any]] | None = None,
    ) -> str | None:
        keys = scoped_reasoning_keys(message, scope)
        if prior_messages is not None:
            keys.extend(
                portable_reasoning_keys(message, cache_namespace, prior_messages)
            )
        for key in keys:
            reasoning = self.get(key)
            if reasoning is not None:
                return reasoning
        return None

    def backfill_portable_aliases(
        self,
        message: dict[str, Any],
        reasoning: str,
        cache_namespace: str,
        prior_messages: list[dict[str, Any]],
    ) -> int:
        if not isinstance(reasoning, str):
            return 0
        keys = portable_reasoning_keys(message, cache_namespace, prior_messages)
        if not keys:
            return 0
        message_with_reasoning = dict(message)
        message_with_reasoning["reasoning_content"] = reasoning
        for key in dict.fromkeys(keys):
            self.put(key, reasoning, message_with_reasoning)
        return len(keys)

    def clear(self) -> int:
        with self._lock:
            count = self._backend.clear()
            if isinstance(self._backend, _MysqlBackend):
                self._backend.commit()
        return count

    def prune(self) -> int:
        with self._lock:
            deleted = self._prune_locked()
            if isinstance(self._backend, _MysqlBackend):
                self._backend.commit()
        return deleted

    def _prune_locked(self) -> int:
        deleted = 0
        if self.max_age_seconds is not None and self.max_age_seconds > 0:
            cutoff = time.time() - self.max_age_seconds
            deleted += self._backend.delete_older_than(cutoff)

        if self.max_rows is not None and self.max_rows > 0:
            deleted += self._backend.trim_to_max_rows(self.max_rows)
        return deleted
