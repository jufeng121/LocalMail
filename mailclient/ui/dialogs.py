"""添加账户与偏好设置对话框。"""

from __future__ import annotations

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..core.account import Account
from ..providers.outlook_oauth import (
    OAuthConfigError,
    complete_device_flow,
    start_device_flow,
)
from ..providers.presets import PLATFORM_ORDER, PRESETS
from ..security.proxy import (
    check_proxy,
    effective_proxy_text,
    is_direct_token,
    parse_proxy,
)


class _DeviceFlowWorker(QThread):
    finished_result = Signal(bool, str, str)

    def __init__(self, client_id: str, flow: dict, parent=None):
        super().__init__(parent)
        self.client_id = client_id
        self.flow = flow

    def run(self) -> None:
        try:
            result = complete_device_flow(self.client_id, self.flow)
            self.finished_result.emit(True, result["username"], result["cache"])
        except Exception as exc:
            self.finished_result.emit(False, "", str(exc))


class AddAccountDialog(QDialog):
    def __init__(self, parent=None, global_proxy: str = ""):
        super().__init__(parent)
        self.setWindowTitle("添加邮箱账户")
        self.setMinimumWidth(560)
        self.oauth_cache = ""
        self._flow: dict | None = None
        self._worker: _DeviceFlowWorker | None = None
        self._global_proxy = (global_proxy or "").strip()
        self._proxy_dirty = False

        self.platform_box = QComboBox()
        for key in PLATFORM_ORDER:
            self.platform_box.addItem(PRESETS[key].label, key)
        self.platform_box.currentIndexChanged.connect(self._on_platform_changed)

        self.email_edit = QLineEdit()
        self.email_edit.setPlaceholderText("name@example.com")
        self.secret_edit = QLineEdit()
        self.secret_edit.setEchoMode(QLineEdit.Password)

        self.client_id_edit = QLineEdit()
        self.client_id_edit.setPlaceholderText("Azure 门户 → 应用注册 → 应用程序(客户端) ID")

        self.proxy_edit = QLineEdit()
        self.proxy_edit.setText("")
        self.proxy_edit.textEdited.connect(self._on_proxy_typed)
        self.proxy_hint = QLabel()
        self.proxy_hint.setWordWrap(True)
        self.proxy_hint.setProperty("role", "muted")

        self.help_label = QLabel()
        self.help_label.setWordWrap(True)
        self.help_label.setStyleSheet(
            "color:#5f6368; background:#f7f8fa; border-radius:6px; padding:10px; font-size:12px;"
        )

        form = QFormLayout()
        form.setSpacing(10)
        form.addRow("平台", self.platform_box)
        form.addRow("邮箱地址", self.email_edit)
        self.secret_label = QLabel("授权码")
        form.addRow(self.secret_label, self.secret_edit)
        self.client_label = QLabel("应用 ID")
        form.addRow(self.client_label, self.client_id_edit)
        form.addRow("线路", self.proxy_edit)
        form.addRow(self.proxy_hint)

        self.auth_btn = QPushButton("开始 OAuth 授权")
        self.auth_btn.clicked.connect(self._start_oauth)
        self.auth_status = QLabel("")
        self.auth_status.setWordWrap(True)
        auth_row = QHBoxLayout()
        auth_row.addWidget(self.auth_btn)
        auth_row.addWidget(self.auth_status, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("添加")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(12)
        layout.addLayout(form)
        layout.addLayout(auth_row)
        layout.addWidget(self.help_label)
        layout.addStretch(1)
        layout.addWidget(buttons)

        self._on_platform_changed()

    def _current_platform(self) -> str:
        return self.platform_box.currentData()

    def _on_platform_changed(self) -> None:
        preset = PRESETS[self._current_platform()]
        self.help_label.setText(preset.help_text.replace("\n", "<br>"))
        is_oauth = preset.needs_oauth

        self.secret_label.setVisible(not is_oauth)
        self.secret_edit.setVisible(not is_oauth)
        self.client_label.setVisible(is_oauth)
        self.client_id_edit.setVisible(is_oauth)
        self.auth_btn.setVisible(is_oauth)
        self.auth_status.setVisible(is_oauth)
        self.secret_label.setText(preset.credential_label)
        self.auth_status.setText("")
        self.setWindowTitle(f"添加 {preset.label} 账户")
        self._apply_default_proxy()

    # -------------------------------------------------- 线路

    def _on_proxy_typed(self, _text: str) -> None:
        self._proxy_dirty = True
        self._refresh_proxy_hint()

    def _default_proxy(self) -> str:
        """有默认代理时：Gmail 跟随默认，其余平台默认强制直连。"""
        if not self._global_proxy:
            return ""
        return "" if self._current_platform() == "gmail" else "direct"

    def _apply_default_proxy(self) -> None:
        if not self._proxy_dirty:
            self.proxy_edit.setText(self._default_proxy())
        if self._global_proxy:
            self.proxy_edit.setPlaceholderText(f"留空=跟随默认（{self._global_proxy}）；direct=直连")
        else:
            self.proxy_edit.setPlaceholderText("留空=直连；需要代理时填 socks5://127.0.0.1:7897")
        self._refresh_proxy_hint()

    def _refresh_proxy_hint(self) -> None:
        eff = effective_proxy_text(self.proxy_edit.text(), self._global_proxy)
        if eff:
            self.proxy_hint.setText(f"该账户经 {eff} 连接。")
        else:
            self.proxy_hint.setText("该账户直连，不走代理。")

    # -------------------------------------------------- OAuth

    def _start_oauth(self) -> None:
        client_id = self.client_id_edit.text().strip()
        try:
            flow = start_device_flow(client_id)
        except OAuthConfigError as exc:
            QMessageBox.warning(self, "无法发起授权", str(exc))
            return

        self._flow = flow
        code = flow.get("user_code", "")
        uri = flow.get("verification_uri", "https://microsoft.com/devicelogin")
        self.auth_status.setText(
            f"请在浏览器打开 <b>{uri}</b>，输入代码 <b style='font-size:15px;'>{code}</b>，"
            "完成后回到此窗口等待自动确认。"
        )
        QDesktopServices.openUrl(QUrl(uri))

        self._worker = _DeviceFlowWorker(client_id, flow, self)
        self._worker.finished_result.connect(self._on_oauth_done)
        self._worker.start()
        self.auth_btn.setEnabled(False)

    def _on_oauth_done(self, ok: bool, email: str, payload: str) -> None:
        self.auth_btn.setEnabled(True)
        if not ok:
            self.auth_status.setText(f"<span style='color:#d93025;'>授权失败：{payload}</span>")
            return
        self.oauth_cache = payload
        self.email_edit.setText(email)
        self.auth_status.setText(f"<span style='color:#1e8e3e;'>授权成功：{email}</span>")

    # -------------------------------------------------- 提交

    def _on_accept(self) -> None:
        email = self.email_edit.text().strip()
        if "@" not in email:
            QMessageBox.warning(self, "邮箱格式不正确", "请填写完整的邮箱地址，例如 name@qq.com")
            return

        preset = PRESETS[self._current_platform()]
        if preset.needs_oauth:
            if not self.client_id_edit.text().strip():
                QMessageBox.warning(self, "缺少应用 ID", "Outlook 需要填写 Azure 应用（客户端）ID。")
                return
            if not self.oauth_cache:
                QMessageBox.warning(
                    self, "尚未授权",
                    "请先点击「开始 OAuth 授权」并在浏览器完成登录。",
                )
                return
        else:
            if len(self.secret_edit.text().replace(" ", "")) < 6:
                QMessageBox.warning(
                    self, "授权码无效",
                    f"请填写 {preset.credential_label}（不是登录密码）。\n\n{preset.help_text}",
                )
                return
        raw_proxy = self.proxy_edit.text().strip()
        if raw_proxy and not is_direct_token(raw_proxy):
            try:
                parse_proxy(raw_proxy)
            except ValueError as exc:
                QMessageBox.warning(self, "代理地址无效", str(exc))
                return
        self.accept()

    def result_account(self) -> Account:
        return Account(
            platform=self._current_platform(),
            email=self.email_edit.text().strip(),
            oauth_client_id=self.client_id_edit.text().strip(),
            proxy=self.proxy_edit.text().strip(),
        )

    def result_secret(self) -> str:
        return self.secret_edit.text().replace(" ", "").strip()


class SettingsDialog(QDialog):
    def __init__(self, config, manager, parent=None):
        super().__init__(parent)
        self.config = config
        self.manager = manager
        self.setWindowTitle("设置")
        self.setMinimumWidth(560)
        self._initial_routes = {a.id: (a.proxy or "").strip() for a in config.accounts}
        self._initial_global = (config.proxy or "").strip()

        proxy_box = QGroupBox("网络与隐私")
        proxy_form = QFormLayout(proxy_box)
        self.proxy_edit = QLineEdit(config.proxy)
        self.proxy_edit.setPlaceholderText("如 socks5://127.0.0.1:7897（留空为直连）")
        self.proxy_edit.textEdited.connect(lambda _: self._update_account_proxy_hint())
        test_btn = QPushButton("测试")
        test_btn.clicked.connect(self._test_proxy)
        proxy_row = QHBoxLayout()
        proxy_row.addWidget(self.proxy_edit, 1)
        proxy_row.addWidget(test_btn)
        proxy_form.addRow("默认线路", proxy_row)
        proxy_hint = QLabel(
            "默认线路对所有「跟随默认」的账户生效（Gmail 通常需要）。"
            "想只让 Gmail 走代理、QQ 直连，用下面的「一键分配」或逐个账户填 direct。"
        )
        proxy_hint.setWordWrap(True)
        proxy_hint.setProperty("role", "muted")
        proxy_form.addRow(proxy_hint)

        self.limit_box = QComboBox()
        for value in (200, 500, 1000, 2000, 5000):
            self.limit_box.addItem(f"{value} 封", value)
        index = self.limit_box.findData(config.initial_limit)
        if index < 0:
            self.limit_box.addItem(f"{config.initial_limit} 封", config.initial_limit)
            index = self.limit_box.count() - 1
        self.limit_box.setCurrentIndex(index)
        self.limit_box.setFixedWidth(130)
        proxy_form.addRow("首次同步邮件数", self.limit_box)

        self.images_box = QComboBox()
        self.images_box.addItem("阻止（推荐，防跟踪）", False)
        self.images_box.addItem("自动加载", True)
        index = self.images_box.findData(bool(config.load_remote_images))
        self.images_box.setCurrentIndex(max(0, index))
        self.images_box.setFixedWidth(190)
        proxy_form.addRow("邮件远程图片", self.images_box)

        account_box = QGroupBox("账户")
        account_layout = QVBoxLayout(account_box)
        self.account_list = QListWidget()
        self.account_list.setObjectName("accountList")
        self.account_list.setMaximumHeight(140)
        for acc in config.accounts:
            item = QListWidgetItem(self._account_text(acc))
            item.setData(Qt.UserRole, acc.id)
            self.account_list.addItem(item)
        self.account_list.currentItemChanged.connect(self._on_account_selected)

        self.account_proxy_edit = QLineEdit()
        self.account_proxy_edit.setPlaceholderText("留空=跟随默认；direct=强制直连")
        self.account_proxy_edit.setEnabled(False)
        self.account_proxy_edit.textEdited.connect(self._on_account_proxy_edited)
        test_acc_btn = QPushButton("测试")
        test_acc_btn.clicked.connect(self._test_account_proxy)
        route_row = QHBoxLayout()
        route_row.addWidget(QLabel("选中账户线路"))
        route_row.addWidget(self.account_proxy_edit, 1)
        route_row.addWidget(test_acc_btn)

        self.account_proxy_hint = QLabel("在上方选择账户后可单独设置线路。")
        self.account_proxy_hint.setProperty("role", "muted")
        self.account_proxy_hint.setWordWrap(True)

        remove_btn = QPushButton("移除选中账户")
        remove_btn.clicked.connect(self._remove_account)
        add_btn = QPushButton("添加账户")
        add_btn.clicked.connect(self._add_account)
        auto_btn = QPushButton("一键分配")
        auto_btn.setToolTip("Gmail 走默认代理，QQ/163/Outlook 改为直连")
        auto_btn.clicked.connect(self._auto_assign_routes)
        account_buttons = QHBoxLayout()
        account_buttons.addWidget(add_btn)
        account_buttons.addWidget(remove_btn)
        account_buttons.addWidget(auto_btn)
        account_buttons.addStretch(1)
        account_layout.addWidget(self.account_list)
        account_layout.addLayout(route_row)
        account_layout.addWidget(self.account_proxy_hint)
        account_layout.addLayout(account_buttons)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("保存")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(12)
        layout.addWidget(proxy_box)
        layout.addWidget(account_box)
        layout.addWidget(buttons)

    # -------------------------------------------------- 账户级线路

    def _selected_account(self):
        item = self.account_list.currentItem()
        if item is None:
            return None
        account_id = item.data(Qt.UserRole)
        return next((a for a in self.config.accounts if a.id == account_id), None)

    def _route_desc(self, acc) -> str:
        raw = (acc.proxy or "").strip()
        if not raw:
            eff = (self.proxy_edit.text() or "").strip()
            return f"默认 · {eff}" if eff else "直连"
        if is_direct_token(raw):
            return "直连"
        return raw

    def _account_text(self, acc) -> str:
        return f"{acc.preset.label}  ·  {acc.email}　［{self._route_desc(acc)}］"

    def _refresh_account_item(self, acc) -> None:
        for index in range(self.account_list.count()):
            item = self.account_list.item(index)
            if item.data(Qt.UserRole) == acc.id:
                item.setText(self._account_text(acc))
                break

    def _on_account_selected(self, current=None, previous=None) -> None:
        acc = self._selected_account()
        self.account_proxy_edit.setEnabled(acc is not None)
        self.account_proxy_edit.setText((acc.proxy or "") if acc else "")
        self._update_account_proxy_hint()

    def _on_account_proxy_edited(self, text: str) -> None:
        acc = self._selected_account()
        if acc is None:
            return
        acc.proxy = text.strip()
        self._refresh_account_item(acc)
        self._update_account_proxy_hint()

    def _update_account_proxy_hint(self) -> None:
        acc = self._selected_account()
        if acc is None:
            self.account_proxy_hint.setText("在上方选择账户后可单独设置线路。")
            return
        eff = effective_proxy_text(acc.proxy, self.proxy_edit.text())
        self.account_proxy_hint.setText(
            f"{acc.email}：经 {eff} 连接" if eff else f"{acc.email}：直连，不走代理"
        )

    def _test_account_proxy(self) -> None:
        acc = self._selected_account()
        if acc is None:
            return
        raw = effective_proxy_text(acc.proxy, self.proxy_edit.text())
        if not raw:
            QMessageBox.information(self, "直连", "该账户当前不走代理，将直接连接邮件服务器。")
            return
        try:
            cfg = parse_proxy(raw)
        except ValueError as exc:
            QMessageBox.warning(self, "代理地址无效", str(exc))
            return
        ok, message = check_proxy(cfg, target_host=acc.preset.imap_host, port=acc.preset.imap_port)
        if ok:
            QMessageBox.information(self, "测试通过", message)
        else:
            QMessageBox.warning(self, "测试失败", message)

    def _auto_assign_routes(self) -> None:
        global_proxy = (self.proxy_edit.text() or "").strip()
        if not global_proxy:
            QMessageBox.information(
                self, "先填默认线路", "请先在上方填写代理地址，例如 socks5://127.0.0.1:7897。"
            )
            return
        for acc in self.config.accounts:
            acc.proxy = "" if acc.platform == "gmail" else "direct"
        for acc in self.config.accounts:
            self._refresh_account_item(acc)
        self._on_account_selected()
        QMessageBox.information(
            self, "已分配", "Gmail 走默认代理，QQ / 163 / Outlook 改为直连。点「保存」后生效。"
        )

    def _test_proxy(self) -> None:
        try:
            cfg = parse_proxy(self.proxy_edit.text())
        except ValueError as exc:
            QMessageBox.warning(self, "代理地址无效", str(exc))
            return
        if cfg is None:
            QMessageBox.information(self, "未配置代理", "当前为直连模式。")
            return
        ok, message = check_proxy(cfg)
        if ok:
            QMessageBox.information(self, "测试通过", message)
        else:
            QMessageBox.warning(self, "测试失败", message)

    def _add_account(self) -> None:
        dialog = AddAccountDialog(self, self.proxy_edit.text() or self.config.proxy)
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
        item = QListWidgetItem(self._account_text(account))
        item.setData(Qt.UserRole, account.id)
        self.account_list.addItem(item)
        self.account_list.setCurrentItem(item)

    def _remove_account(self) -> None:
        item = self.account_list.currentItem()
        if item is None:
            return
        account_id = item.data(Qt.UserRole)
        answer = QMessageBox.question(
            self, "确认移除",
            "将删除该账户的本地配置、凭据与邮件缓存。此操作不可撤销。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.manager.remove_account(account_id)
        self.account_list.takeItem(self.account_list.row(item))

    def _save(self) -> None:
        try:
            parse_proxy(self.proxy_edit.text())
        except ValueError as exc:
            QMessageBox.warning(self, "默认线路无效", str(exc))
            return
        for acc in self.config.accounts:
            raw = (acc.proxy or "").strip()
            if raw and not is_direct_token(raw):
                try:
                    parse_proxy(raw)
                except ValueError as exc:
                    QMessageBox.warning(self, "账户线路无效", f"{acc.email}：{exc}")
                    return

        global_before = self._initial_global
        self.config.proxy = self.proxy_edit.text().strip()
        self.config.initial_limit = int(self.limit_box.currentData())
        self.config.load_remote_images = bool(self.images_box.currentData())
        self.config.save()

        # 线路变化立即生效：重启受影响账户的工作线程（会按新线路重连）
        global_changed = global_before != self.config.proxy
        for acc in list(self.config.accounts):
            route_after = (acc.proxy or "").strip()
            if not (global_changed or self._initial_routes.get(acc.id, "") != route_after):
                continue
            if acc.id not in self.manager.workers:
                continue
            try:
                self.manager.reload_account(acc.id)
            except Exception:
                pass
        self.accept()
