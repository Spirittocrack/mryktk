"""进程内事件总线（tech-spec §5.1）。

in-process pub/sub，事件带 trace_id 串联时间线。预留替换为 Redis Streams（拆进程时）。
支持同步回调（引擎单事件循环内）；异常隔离：单个订阅者异常不影响其他订阅者。
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from common.enums import EventType
from pkg.logging import get_logger

log = get_logger(__name__)


@dataclass
class Event:
    """总线事件。"""

    type: EventType
    trace_id: str
    payload: Any = None
    meta: dict[str, Any] = field(default_factory=dict)


Handler = Callable[[Event], None]


class EventBus:
    """同步事件总线。"""

    def __init__(self) -> None:
        self._handlers: dict[EventType, list[Handler]] = defaultdict(list)
        self._log: list[Event] = []

    def subscribe(self, event_type: EventType, handler: Handler) -> None:
        self._handlers[event_type].append(handler)

    def publish(self, event: Event) -> None:
        """发布事件；记录到内存日志便于时间线回溯，订阅者异常隔离。"""
        self._log.append(event)
        for handler in self._handlers.get(event.type, []):
            try:
                handler(event)
            except Exception as exc:  # 订阅者异常不影响总线与其他订阅者
                log.warning(
                    "event handler failed type=%s trace_id=%s err=%s",
                    event.type.value,
                    event.trace_id,
                    exc,
                )

    def timeline(self, trace_id: str) -> list[Event]:
        """按 trace_id 取事件时间线（审计用）。"""
        return [e for e in self._log if e.trace_id == trace_id]
