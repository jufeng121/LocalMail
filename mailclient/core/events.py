"""跨线程事件总线。

基于 Qt 信号，工作线程 emit 后由 Qt 自动排队到 UI 线程执行，避免手写锁。
"""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal


class EventBus(QObject):
    # account_id, state_value, detail
    account_state_changed = Signal(str, str, str)

    # account_id, folder, new_count
    headers_synced = Signal(str, str, int)

    # account_id, folder, done, total
    sync_progress = Signal(str, str, int, int)

    # account_id
    sync_finished = Signal(str)

    # account_id
    folders_changed = Signal(str)

    # account_id, folder, uid
    body_ready = Signal(str, str, int)

    # level(info|warn|error), title, detail
    notify = Signal(str, str, str)

    # account_id, ok, detail
    send_finished = Signal(str, bool, str)

    # account_id, folder, uid
    message_removed = Signal(str, str, int)


bus = EventBus()
