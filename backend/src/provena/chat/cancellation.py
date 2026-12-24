from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from uuid import UUID


@dataclass
class ActiveStreamHandle:
    """Tracks cooperative cancellation state for a single in-flight chat SSE stream."""

    message_id: UUID
    conversation_id: UUID
    owner_user_id: UUID | None
    owner_session_id: UUID | None
    stop_event: asyncio.Event = field(default_factory=asyncio.Event)
    done_event: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[Any] | None = None
    stop_requested: bool = False


class ChatCancellationRegistry:
    """In-process registry coordinating POST /messages/{id}/stop and disconnect aborts.

    Matches single-worker ``inprocess_db`` deployment (WEB_CONCURRENCY=1).
    """

    def __init__(self) -> None:
        self._handles: dict[UUID, ActiveStreamHandle] = {}

    @property
    def active_count(self) -> int:
        return len(self._handles)

    def get(self, message_id: UUID) -> ActiveStreamHandle | None:
        return self._handles.get(message_id)

    def register(
        self,
        *,
        message_id: UUID,
        conversation_id: UUID,
        owner_user_id: UUID | None,
        owner_session_id: UUID | None,
    ) -> ActiveStreamHandle:
        handle = ActiveStreamHandle(
            message_id=message_id,
            conversation_id=conversation_id,
            owner_user_id=owner_user_id,
            owner_session_id=owner_session_id,
        )
        self._handles[message_id] = handle
        return handle

    def attach_task(self, message_id: UUID, task: asyncio.Task[Any]) -> None:
        handle = self._handles.get(message_id)
        if handle is None:
            task.cancel()
            return
        handle.task = task
        if handle.stop_requested and not task.done():
            task.cancel()

    def request_stop(self, message_id: UUID) -> ActiveStreamHandle | None:
        handle = self._handles.get(message_id)
        if handle is None:
            return None
        handle.stop_requested = True
        handle.stop_event.set()
        if handle.task is not None and not handle.task.done():
            handle.task.cancel()
        return handle

    def request_stop_conversation(self, conversation_id: UUID) -> list[ActiveStreamHandle]:
        matched = [
            handle for handle in self._handles.values() if handle.conversation_id == conversation_id
        ]
        for handle in matched:
            handle.stop_requested = True
            handle.stop_event.set()
            if handle.task is not None and not handle.task.done():
                handle.task.cancel()
        return matched

    def unregister(self, message_id: UUID) -> ActiveStreamHandle | None:
        handle = self._handles.pop(message_id, None)
        if handle is not None:
            handle.done_event.set()
        return handle
