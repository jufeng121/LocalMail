"""主窗口：侧栏（账户与文件夹）+ 邮件列表 + 阅读窗格。"""

from __future__ import annotations

import logging
import time

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.account import AccountState
from ..core.events import bus
from ..security.proxy import effective_proxy_text
from ..storage.repository import FolderRepository, MessageRepository
from .dialogs import AddAccountDialog, SettingsDialog
from .message_list import Entry, MessageTableModel, MessageTableView
from .message_view import MessageView
from .theme import (
    ACCENT,
    BG_CONTENT,
    BG_SIDEBAR,
    BORDER,
    DANGER,
    I_EDIT,
    I_INBOX,
    I_REFRESH,
    I_SEARCH,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    PLATFORM_COLORS,
    avatar_icon,
    glyph_icon,
    icon_font,
)

ALL_SCOPE = "__all__"

log = logging.getLogger("localmail.ui")

PRIMARY_SPECIAL_USES = {"\\Sent", "\\Drafts", "\\Trash", "\\Junk"}

SPECIAL_LABELS = {
    "\\Sent": "已发送",
    "\\Drafts": "草稿箱",
    "\\Junk": "垃圾邮件",
    "\\Trash": "已删除",
}


class MainWindow(QMainWindow):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.scope = {"kind": "all", "account_id": None, "folder": "INBOX"}
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(280)
        self._search_timer.timeout.connect(self._load_messages)

        # 同步兜底：超时未收到 sync_finished 就把状态栏从"正在同步"里救出来
        self._sync_timer = QTimer(self)
        self._sync_timer.setSingleShot(True)
        self._sync_timer.timeout.connect(self._on_sync_timeout)
        self._pending_new = 0
        self._quiet_sync = False

        # 后台轮询：邮件客户端不该只在启动时同步一次，
        # 否则在网页/手机上发出的邮件在客户端里永远看不到。
        self._auto_sync_timer = QTimer(self)
        self._auto_sync_timer.setInterval(3 * 60 * 1000)
        self._auto_sync_timer.timeout.connect(self._auto_sync)
        self._auto_sync_timer.start()

        self.setWindowTitle("LocalMail")
        self.resize(1280, 820)
        self.setMinimumSize(1000, 620)

        self._build_ui()
        self._connect_bus()
        self._install_shortcuts()
        self._rebuild_sidebar()
        self._load_messages()

    # ------------------------------------------------------------ 构建

    def _build_ui(self) -> None:
        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(1)
        splitter.addWidget(self._build_list_pane())
        splitter.addWidget(self._build_reading_pane())
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 6)
        splitter.setSizes([430, 620])

        central = QWidget()
        row = QHBoxLayout(central)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self._build_sidebar())
        row.addWidget(splitter, 1)
        self.setCentralWidget(central)

        self.status_label = QLabel("就绪")
        self.statusBar().addWidget(self.status_label)
        self.count_label = QLabel("")
        self.statusBar().addPermanentWidget(self.count_label)

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(236)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(10, 14, 10, 10)
        layout.setSpacing(10)

        self.compose_button = QPushButton("撰写")
        self.compose_button.setObjectName("composeButton")
        self.compose_button.setIcon(glyph_icon(I_EDIT, "#FFFFFF", 18))
        self.compose_button.setIconSize(QSize(18, 18))
        self.compose_button.setCursor(Qt.PointingHandCursor)
        self.compose_button.setFixedHeight(40)
        self.compose_button.clicked.connect(self._compose)
        layout.addWidget(self.compose_button)

        self.tree = QTreeWidget()
        self.tree.setObjectName("sidebarTree")
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setIndentation(38)
        self.tree.setUniformRowHeights(True)
        self.tree.setIconSize(self.tree.iconSize().expandedTo(self.tree.iconSize()))
        self.tree.itemClicked.connect(self._on_tree_clicked)
        layout.addWidget(self.tree, 1)

        bottom = QWidget()
        bottom_layout = QVBoxLayout(bottom)
        bottom_layout.setContentsMargins(2, 0, 2, 0)
        bottom_layout.setSpacing(2)

        add_btn = QPushButton("＋  添加账户")
        add_btn.setCursor(Qt.PointingHandCursor)
        add_btn.setStyleSheet(
            f"QPushButton{{text-align:left; padding:8px 10px; color:{ACCENT};"
            f"border:none; background:transparent; border-radius:7px;}}"
            f"QPushButton:hover{{background:{BG_SIDEBAR};}}"
        )
        add_btn.clicked.connect(self._add_account)
        bottom_layout.addWidget(add_btn)

        settings_btn = QPushButton("设置")
        settings_btn.setCursor(Qt.PointingHandCursor)
        settings_btn.setStyleSheet(
            f"QPushButton{{text-align:left; padding:8px 10px; color:{TEXT_SECONDARY};"
            f"border:none; background:transparent; border-radius:7px;}}"
            f"QPushButton:hover{{background:{BG_SIDEBAR};}}"
        )
        settings_btn.clicked.connect(self._open_settings)
        bottom_layout.addWidget(settings_btn)
        layout.addWidget(bottom)
        return sidebar

    def _build_list_pane(self) -> QWidget:
        pane = QWidget()
        pane.setStyleSheet(f"background:{BG_CONTENT};")
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.banner = QLabel("")
        self.banner.setProperty("role", "banner")
        self.banner.setWordWrap(True)
        self.banner.setVisible(False)
        self.banner.mousePressEvent = lambda _e: self.banner.setVisible(False)
        banner_wrap = QWidget()
        banner_row = QVBoxLayout(banner_wrap)
        banner_row.setContentsMargins(14, 10, 14, 0)
        banner_row.addWidget(self.banner)
        banner_wrap.setVisible(False)
        self._banner_wrap = banner_wrap
        layout.addWidget(banner_wrap)

        head = QWidget()
        head_layout = QHBoxLayout(head)
        head_layout.setContentsMargins(16, 12, 12, 10)
        head_layout.setSpacing(8)

        self.list_title = QLabel("所有收件箱")
        self.list_title.setStyleSheet(
            f"color:{TEXT_PRIMARY}; font-size:15px; font-weight:600;"
        )
        head_layout.addWidget(self.list_title)
        head_layout.addStretch(1)

        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("searchBox")
        self.search_edit.setPlaceholderText("搜索")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedWidth(170)
        self.search_edit.addAction(glyph_icon(I_SEARCH, TEXT_MUTED, 15), QLineEdit.LeadingPosition)
        self.search_edit.textChanged.connect(lambda _: self._search_timer.start())
        head_layout.addWidget(self.search_edit)

        self.refresh_button = QPushButton(I_REFRESH)
        self.refresh_button.setObjectName("flatButton")
        self.refresh_button.setFont(icon_font(11))
        self.refresh_button.setToolTip("立即同步 (F5)")
        self.refresh_button.setCursor(Qt.PointingHandCursor)
        self.refresh_button.setFixedSize(32, 30)
        self.refresh_button.clicked.connect(self._sync_now)
        head_layout.addWidget(self.refresh_button)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background:{BORDER};")

        layout.addWidget(head)
        layout.addWidget(line)

        self.model = MessageTableModel(self)
        self.model.show_account_label = True
        self.table = MessageTableView()
        self.table.setModel(self.model)
        delegate = self.table.itemDelegate()
        if hasattr(delegate, "show_account_label"):
            delegate.show_account_label = True
        self.table.selectionModel().currentRowChanged.connect(self._on_row_changed)
        layout.addWidget(self.table, 1)
        return pane

    def _build_reading_pane(self) -> QWidget:
        self.view = MessageView()
        self.view.set_proxy_resolver(self._route_for_account)
        self.view.set_auto_remote_images(self.manager.config.load_remote_images)
        self.view.reply_requested.connect(self._reply)
        self.view.forward_requested.connect(self._forward)
        self.view.delete_requested.connect(self._delete_selected)
        self.view.flag_requested.connect(self._toggle_flag)
        self.view.unread_requested.connect(self._mark_unread)
        return self.view

    def _install_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+N"), self, self._compose)
        QShortcut(QKeySequence("F5"), self, self._sync_now)
        QShortcut(QKeySequence("Ctrl+F"), self, lambda: self.search_edit.setFocus())
        QShortcut(QKeySequence("Delete"), self, self._delete_selected)

    def _connect_bus(self) -> None:
        bus.account_state_changed.connect(self._on_state_changed)
        bus.headers_synced.connect(self._on_headers_synced)
        bus.sync_finished.connect(self._on_sync_finished)
        bus.sync_progress.connect(self._on_progress)
        bus.body_ready.connect(self._on_body_ready)
        bus.notify.connect(self._on_notify)
        bus.send_finished.connect(self._on_send_finished)
        bus.message_removed.connect(self._on_message_removed)
        bus.folders_changed.connect(self._on_folders_changed)

    # ------------------------------------------------------------ 侧栏

    def _rebuild_sidebar(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()

        all_item = QTreeWidgetItem(["所有收件箱"])
        all_item.setIcon(0, glyph_icon(I_INBOX, ACCENT, 18))
        all_item.setData(0, Qt.UserRole, {"kind": "all", "account_id": None, "folder": "INBOX"})
        self.tree.addTopLevelItem(all_item)

        if self.manager.accounts:
            spacer = QTreeWidgetItem([""])
            spacer.setFlags(Qt.NoItemFlags)
            spacer.setSizeHint(0, QSize(0, 10))
            self.tree.addTopLevelItem(spacer)

        for acc in self.manager.accounts:
            item = QTreeWidgetItem([acc.short_title])
            item.setIcon(0, avatar_icon(acc.short_title, 22, PLATFORM_COLORS.get(acc.platform)))
            item.setData(0, Qt.UserRole, {"kind": "account", "account_id": acc.id, "folder": "INBOX"})
            font = item.font(0)
            font.setBold(True)
            item.setFont(0, font)
            item.setForeground(0, QColor(TEXT_PRIMARY))
            item.setToolTip(0, f"{acc.preset.label}\n{acc.email}")
            self.tree.addTopLevelItem(item)

            for folder in self._primary_folders(acc.id):
                child = QTreeWidgetItem([folder.display_name])
                child.setData(
                    0, Qt.UserRole,
                    {"kind": "folder", "account_id": acc.id, "folder": folder.name},
                )
                child.setForeground(0, QColor(TEXT_SECONDARY))
                item.addChild(child)
            item.setExpanded(True)

        self.tree.blockSignals(False)
        self._restore_selection()
        if not self.manager.accounts:
            self.status_label.setText("还没有账户，点击左上角「撰写」旁的添加按钮或打开设置添加")

    def _primary_folders(self, account_id: str):
        worker = self.manager.get(account_id)
        if not worker or not worker.db:
            return []
        try:
            folders = FolderRepository(worker.db).all()
        except Exception:
            return []
        result = []
        for folder in folders:
            if folder.name.upper() == "INBOX":
                folder.display_name = "收件箱"
                result.append(folder)
            elif folder.special_use in PRIMARY_SPECIAL_USES:
                # QQ/163 返回英文文件夹名，统一换成中文
                folder.display_name = SPECIAL_LABELS.get(folder.special_use, folder.display_name)
                result.append(folder)
        order = {"INBOX": 0, "\\Sent": 1, "\\Drafts": 2, "\\Junk": 3, "\\Trash": 4}
        result.sort(key=lambda f: order.get(
            "INBOX" if f.name.upper() == "INBOX" else (f.special_use or ""), 9
        ))
        return result

    def _restore_selection(self) -> None:
        target = self.scope
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            data = top.data(0, Qt.UserRole) or {}
            if data.get("kind") == target.get("kind") and data.get("account_id") == target.get("account_id"):
                if target.get("kind") == "folder":
                    for j in range(top.childCount()):
                        child = top.child(j)
                        cdata = child.data(0, Qt.UserRole) or {}
                        if cdata.get("folder") == target.get("folder"):
                            self.tree.setCurrentItem(child)
                            return
                self.tree.setCurrentItem(top)
                return
        if self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))

    def _on_tree_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        data = item.data(0, Qt.UserRole) or {}
        kind = data.get("kind")
        self.scope = {
            "kind": kind,
            "account_id": data.get("account_id"),
            "folder": data.get("folder") or "INBOX",
        }
        if kind == "all":
            self.list_title.setText("所有收件箱")
        elif kind == "account":
            acc = next((a for a in self.manager.accounts if a.id == data.get("account_id")), None)
            self.list_title.setText(acc.short_title if acc else "收件箱")
        else:
            self.list_title.setText(item.text(0).replace("  ·  ", ""))
        self.view.clear()
        self._load_messages()

    def _on_state_changed(self, account_id: str, state_value: str, detail: str) -> None:
        try:
            state = AccountState(state_value)
        except ValueError:
            state = AccountState.ERROR
        acc = next((a for a in self.manager.accounts if a.id == account_id), None)
        name = acc.short_title if acc else account_id[:6]

        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            data = item.data(0, Qt.UserRole) or {}
            if data.get("account_id") != account_id:
                continue
            suffix = "" if state is AccountState.CONNECTED else f"  ·  {state.label}"
            item.setText(0, name + suffix)
            item.setForeground(0, QColor(DANGER if state in {AccountState.ERROR, AccountState.NEEDS_REAUTH}
                                         else TEXT_PRIMARY))
            item.setToolTip(0, f"{state.label}\n{detail}" if detail else state.label)
            break

        if state in {AccountState.NEEDS_REAUTH, AccountState.ERROR}:
            self._show_banner(f"{name}：{detail or state.label}")
        elif state is AccountState.CONNECTED:
            self._banner_wrap.setVisible(False)
            self._rebuild_sidebar()
        if state in {AccountState.CONNECTED, AccountState.NEEDS_REAUTH, AccountState.ERROR}:
            self._load_messages()

    def _on_folders_changed(self, _account_id: str) -> None:
        self._rebuild_sidebar()

    # ------------------------------------------------------------ 列表

    def _sent_folder_names(self, account_id: str) -> set[str]:
        worker = self.manager.get(account_id)
        if not worker or not worker.db:
            return set()
        try:
            return {
                f.name for f in FolderRepository(worker.db).all()
                if f.special_use == "\\Sent"
            }
        except Exception:
            return set()

    def _scope_targets(self) -> tuple[list[str], str | None]:
        if self.scope.get("kind") == "all":
            return [a.id for a in self.manager.accounts], self.scope.get("folder") or "INBOX"
        account_id = self.scope.get("account_id")
        return ([account_id] if account_id else []), self.scope.get("folder")

    def _load_messages(self) -> None:
        entries: list[Entry] = []
        keyword = self.search_edit.text().strip()
        targets, folder = self._scope_targets()

        for aid in targets:
            worker = self.manager.get(aid)
            if not worker or not worker.db:
                continue
            acc = next((a for a in self.manager.accounts if a.id == aid), None)
            if acc is None:
                continue
            try:
                repo = MessageRepository(worker.db)
                rows = repo.search(keyword, limit=300) if keyword else repo.list(folder, limit=300)
            except Exception as exc:
                log.warning("读取 %s 的邮件失败: %s", aid, exc)
                continue
            sent_names = self._sent_folder_names(aid)
            for row in rows:
                entries.append(
                    Entry(
                        account_id=aid,
                        account_title=acc.short_title,
                        row=row,
                        show_recipient=row.folder in sent_names,
                    )
                )

        entries.sort(key=lambda e: (e.row.date, e.row.uid), reverse=True)
        self.model.set_entries(entries)

        unread = sum(1 for e in entries if not e.row.seen)
        self.count_label.setText(
            f"{len(entries)} 封" + (f" · {unread} 未读" if unread else "")
        )
        if not entries:
            self.view.clear()
            self.view.show_error(
                "还没有邮件。点击右上角刷新开始同步。"
                if self.manager.accounts else "还没有账户，请先在设置中添加。"
            )

    def _on_row_changed(self, current, _previous) -> None:
        entry = self.model.entry_at(current.row()) if current.isValid() else None
        if entry is None:
            return

        worker = self.manager.get(entry.account_id)
        if worker and worker.db:
            try:
                cached = MessageRepository(worker.db).load_body(entry.row.folder, entry.row.uid)
            except Exception:
                cached = None
            if cached is not None and (cached.body_text or cached.body_html):
                self.view.show_message(entry, cached)
            else:
                self.view.show_loading()
                worker.submit(worker.do_fetch_body, entry.row.folder, entry.row.uid)
        else:
            self.view.show_error("账户尚未连接，无法读取正文。")

        if not entry.row.seen:
            self.model.update_entry(entry.account_id, entry.row.folder, entry.row.uid, seen=True)
            if worker:
                worker.submit(worker.do_mark_seen, entry.row.folder, entry.row.uid, True)

    def _current_entry(self) -> Entry | None:
        index = self.table.currentIndex()
        if not index.isValid():
            return None
        return self.model.entry_at(index.row())

    def _on_body_ready(self, account_id: str, folder: str, uid: int) -> None:
        entry = self._current_entry()
        if entry is None:
            return
        if (entry.account_id, entry.row.folder, entry.row.uid) != (account_id, folder, uid):
            return
        worker = self.manager.get(account_id)
        if not worker or not worker.db:
            return
        cached = MessageRepository(worker.db).load_body(folder, uid)
        if cached:
            self.view.show_message(entry, cached)

    def _on_headers_synced(self, _account_id: str, _folder: str, _count: int) -> None:
        self._pending_new += _count
        self._load_messages()

    def _on_sync_finished(self, account_id: str) -> None:
        self._sync_timer.stop()
        new_count, self._pending_new = self._pending_new, 0
        self._load_messages()
        if new_count:
            self.table.scrollToTop()
        acc = next((a for a in self.manager.accounts if a.id == account_id), None)
        name = acc.short_title if acc else ""
        stamp = time.strftime("%H:%M")
        if new_count:
            self.status_label.setText(f"{name} 收到 {new_count} 封新邮件 · {stamp}")
        elif not self._quiet_sync:
            self.status_label.setText(f"{name} 同步完成，无新邮件 · {stamp}")

    def _on_sync_timeout(self) -> None:
        if "正在同步" in self.status_label.text():
            self.status_label.setText(
                "同步未在 45 秒内完成，请检查网络或授权码，然后点右上角刷新重试"
            )

    def _on_message_removed(self, account_id: str, folder: str, uid: int) -> None:
        self.model.remove_entry(account_id, folder, uid)
        self.view.clear()
        self._load_messages()

    def _on_progress(self, account_id: str, folder: str, done: int, total: int) -> None:
        acc = next((a for a in self.manager.accounts if a.id == account_id), None)
        name = acc.short_title if acc else ""
        self.status_label.setText(f"同步中 · {name} · {folder}  {done}/{total}")

    # ------------------------------------------------------------ 操作

    def _auto_sync(self) -> None:
        if not self.manager.accounts:
            return
        self._quiet_sync = True
        for acc in self.manager.accounts:
            worker = self.manager.get(acc.id)
            if worker and worker.state is AccountState.CONNECTED:
                worker.submit(worker.do_sync)

    def _sync_now(self) -> None:
        if not self.manager.accounts:
            self._open_settings()
            return
        self._quiet_sync = False
        count = 0
        for acc in self.manager.accounts:
            worker = self.manager.get(acc.id)
            if worker:
                worker.submit(worker.do_sync)
                count += 1
        self.status_label.setText(f"正在同步 {count} 个账户…")
        self._sync_timer.start(45000)

    def _compose(self) -> None:
        if not self.manager.accounts:
            self._open_settings()
            return
        from .compose_window import ComposeWindow

        current = None
        if self.scope.get("account_id"):
            current = next((a for a in self.manager.accounts
                            if a.id == self.scope["account_id"]), None)
        dialog = ComposeWindow(self.manager.accounts, current, self)
        if dialog.exec():
            self._dispatch_send(dialog)

    def _reply(self) -> None:
        entry = self._current_entry()
        if entry is None:
            return
        from .compose_window import ComposeWindow

        acc = next((a for a in self.manager.accounts if a.id == entry.account_id), None)
        dialog = ComposeWindow(self.manager.accounts, acc, self, reply_to=entry)
        if dialog.exec():
            self._dispatch_send(dialog)

    def _forward(self) -> None:
        entry = self._current_entry()
        if entry is None:
            return
        from .compose_window import ComposeWindow

        acc = next((a for a in self.manager.accounts if a.id == entry.account_id), None)
        dialog = ComposeWindow(self.manager.accounts, acc, self, forward_of=entry)
        if dialog.exec():
            self._dispatch_send(dialog)

    def _dispatch_send(self, dialog) -> None:
        account = dialog.selected_account()
        draft = dialog.build_draft()
        worker = self.manager.get(account.id)
        if worker is None:
            QMessageBox.warning(self, "账户未就绪", f"{account.title} 尚未连接。")
            return
        self.status_label.setText(f"正在通过 {account.title} 发送…")
        worker.submit(worker.do_send, draft)

    def _on_send_finished(self, _account_id: str, ok: bool, detail: str) -> None:
        if ok:
            self.status_label.setText(detail)
        else:
            QMessageBox.warning(self, "发送失败", detail)

    def _toggle_flag(self) -> None:
        entry = self._current_entry()
        if entry is None:
            return
        new_value = not entry.row.flagged
        self.model.update_entry(entry.account_id, entry.row.folder, entry.row.uid, flagged=new_value)
        if self.view._message is not None:
            self.view.show_message(entry, self.view._message)
        worker = self.manager.get(entry.account_id)
        if worker:
            worker.submit(worker.do_mark_flagged, entry.row.folder, entry.row.uid, new_value)

    def _mark_unread(self) -> None:
        entry = self._current_entry()
        if entry is None:
            return
        self.model.update_entry(entry.account_id, entry.row.folder, entry.row.uid, seen=False)
        worker = self.manager.get(entry.account_id)
        if worker:
            worker.submit(worker.do_mark_seen, entry.row.folder, entry.row.uid, False)
        self.status_label.setText("已标为未读")

    def _delete_selected(self) -> None:
        entry = self._current_entry()
        if entry is None:
            return
        acc = next((a for a in self.manager.accounts if a.id == entry.account_id), None)
        action = "移至垃圾箱" if acc and acc.preset.delete_semantics == "remove_label" else "删除"
        answer = QMessageBox.question(
            self, f"确认{action}",
            f"确定要{action}这封邮件吗？\n\n{entry.row.subject}",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        worker = self.manager.get(entry.account_id)
        if worker:
            worker.submit(worker.do_delete, entry.row.folder, entry.row.uid)

    # ------------------------------------------------------------ 其它

    def _add_account(self) -> None:
        dialog = AddAccountDialog(self, self.manager.config.proxy)
        if not dialog.exec():
            return
        account = dialog.result_account()
        try:
            self.manager.add_account(
                account, secret=dialog.result_secret(), oauth_cache=dialog.oauth_cache
            )
        except Exception as exc:
            QMessageBox.critical(self, "添加失败", str(exc))
            return
        self._rebuild_sidebar()
        self.status_label.setText(f"已添加 {account.email}，正在连接…")

    def _route_for_account(self, account_id: str) -> str:
        """某账户实际使用的代理串（图片下载与收信走同一条线路）。"""
        account = next((a for a in self.manager.accounts if a.id == account_id), None)
        if account is None:
            return self.manager.config.proxy
        return effective_proxy_text(account.proxy, self.manager.config.proxy)

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self.manager.config, self.manager, self)
        if dialog.exec():
            self.view.set_auto_remote_images(self.manager.config.load_remote_images)
            self._rebuild_sidebar()
            self.status_label.setText("设置已保存")

    def _show_banner(self, text: str) -> None:
        self.banner.setText(f"{text}　（点击关闭）")
        self.banner.setVisible(True)
        self._banner_wrap.setVisible(True)

    def _on_notify(self, level: str, title: str, detail: str) -> None:
        if level == "error":
            self._show_banner(f"{title}：{detail}")
        elif level == "warn":
            self.status_label.setText(f"{title} · {detail}")
        else:
            self.status_label.setText(title)
