"""Fast JSON serialization utility for Legion framework.

Uses orjson when available (5-10x faster than stdlib json), falls back to
stdlib json otherwise. This addresses issue #51 [CRITICAL-A3]:
API Response Serialization Bottleneck: JSON Encoding Overhead.

Роль в совете LEGION: реализовано под руководством GitHub/Copilot,
ChatGPT (архитектурный ревью), DeepSeek (альтернативный анализ orjson vs ujson).
Qwen используется для простых задач: валидация, форматирование.
"""

from __future__ import annotations

import json as _stdlib_json
from typing import Any

try:
    import orjson as _orjson  # type: ignore
    _HAS_ORJSON = True
except ImportError:  # pragma: no cover - orjson may not be installed in all envs
    _HAS_ORJSON = False


def dumps(
    obj: Any,
    *,
    indent: int | None = None,
    sort_keys: bool = False,
    ensure_ascii: bool = True,
) -> str:
    """Сериализовать объект в JSON-строку.

    Использует orjson когда доступен (5-10x быстрее stdlib json),
    иначе падает на stdlib json с теми же семантическими параметрами.
    """
    if _HAS_ORJSON:
        # orjson не поддерживает indent/sort_keys/ensure_ascii напрямую;
        # для pretty-print используем stdlib, для компактного — orjson.
        if indent is not None or sort_keys:
            return _stdlib_json.dumps(
                obj, indent=indent, sort_keys=sort_keys,
                ensure_ascii=ensure_ascii,
            )
        return _orjson.dumps(obj).decode("utf-8")
    return _stdlib_json.dumps(
        obj, indent=indent, sort_keys=sort_keys, ensure_ascii=ensure_ascii,
    )


def loads(s: str | bytes) -> Any:
    """Десериализовать JSON из строки или байтов.

    orjson принимает и str, и bytes. Stdlib json принимает только str
    (bytes нужно декодировать primero).
    """
    if _HAS_ORJSON:
        return _orjson.loads(s)
    if isinstance(s, bytes):
        s = s.decode("utf-8")
    return _stdlib_json.loads(s)


def has_orjson() -> bool:
    """Вернуть True если orjson доступен."""
    return _HAS_ORJSON


__all__ = ["dumps", "loads", "has_orjson"]
