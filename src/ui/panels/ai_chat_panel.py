# -*- coding: utf-8 -*-
from PySide6.QtWidgets import (
    QGroupBox, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QTextEdit, QWidget, QFrame
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor

from src.ui.viewmodels.ai_chat_vm import AIChatViewModel


class AIChatPanel(QGroupBox):
    """
    Component Khung Chat AI - Chuẩn Passive View:
    - Zero Concurrency & File I/O: Không chứa Threading, Queue hay JSON Read/Write.
    - Toàn bộ điều phối kết nối AI do AIChatViewModel phụ trách.
    """

    def __init__(self, parent=None, title="Trợ lý AI", base_dir: str | None = None):
        super().__init__(title, parent)
        self.base_dir = base_dir
        self._api_key_visible = False
        self._is_input_expanded = False
        self._is_api_config_expanded = False

        # Khởi tạo ViewModel trung tâm
        self.vm = AIChatViewModel(base_dir=self.base_dir, parent=self)

        self._build_ui()
        self._bind_view_model()
        self.vm.load_api_config()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 12, 6, 6)
        layout.setSpacing(6)

        # 1. Khung Cấu hình API
        self._build_api_config_ui(layout)

        # 2. Khung Lịch sử Chat
        self.chat_history = QTextEdit(self)
        self.chat_history.setReadOnly(True)
        self.chat_history.append("<span style='color: #64748b; font-style: italic;'>Hệ thống: Trợ lý AI đã sẵn sàng hỗ trợ bạn...</span><br>")
        layout.addWidget(self.chat_history, 1)

        # 3. Khung Nhập liệu
        input_frame = QWidget(self)
        input_layout = QHBoxLayout(input_frame)
        input_layout.setContentsMargins(0, 0, 0, 0)

        self.text_message = QTextEdit(input_frame)
        self.text_message.setFixedHeight(50)
        input_layout.addWidget(self.text_message, 1)

        btn_box = QWidget(input_frame)
        btn_layout = QVBoxLayout(btn_box)
        btn_layout.setContentsMargins(0, 0, 0, 0)

        self.btn_expand_input = QPushButton("Mở rộng", btn_box)
        self.btn_expand_input.setFixedWidth(60)
        self.btn_expand_input.clicked.connect(self._toggle_input_expand)

        self.btn_send = QPushButton("Gửi", btn_box)
        self.btn_send.setObjectName("primaryButton")
        self.btn_send.setFixedWidth(60)
        self.btn_send.clicked.connect(self._on_send)

        btn_layout.addWidget(self.btn_expand_input)
        btn_layout.addWidget(self.btn_send)

        input_layout.addWidget(btn_box)
        layout.addWidget(input_frame)

    def _build_api_config_ui(self, main_layout):
        self.api_container = QFrame(self)
        api_layout = QVBoxLayout(self.api_container)
        api_layout.setContentsMargins(0, 0, 0, 0)

        header = QWidget(self.api_container)
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(0, 0, 0, 0)

        h_layout.addWidget(QLabel("<b>Cấu hình API AI</b>", header))
        h_layout.addStretch()

        self.btn_toggle_api = QPushButton("Mở rộng", header)
        self.btn_toggle_api.clicked.connect(self._toggle_api_config_section)
        h_layout.addWidget(self.btn_toggle_api)

        self.btn_clear_chat = QPushButton("Xóa lịch sử", header)
        self.btn_clear_chat.clicked.connect(self.clear_chat_history)
        h_layout.addWidget(self.btn_clear_chat)

        api_layout.addWidget(header)

        # Config Body
        self.api_body_frame = QWidget(self.api_container)
        body_layout = QVBoxLayout(self.api_body_frame)
        body_layout.setContentsMargins(0, 4, 0, 4)

        # Base URL
        row1 = QHBoxLayout()
        lbl_base = QLabel("Base URL:")
        lbl_base.setFixedWidth(80)
        row1.addWidget(lbl_base)
        self.entry_base_url = QLineEdit("http://localhost:1234/v1")
        row1.addWidget(self.entry_base_url)
        body_layout.addLayout(row1)

        # Model Name
        row2 = QHBoxLayout()
        lbl_model = QLabel("Model Name:")
        lbl_model.setFixedWidth(80)
        row2.addWidget(lbl_model)
        self.entry_model_name = QLineEdit("local-model")
        row2.addWidget(self.entry_model_name)
        body_layout.addLayout(row2)

        # API Key
        row3 = QHBoxLayout()
        lbl_key = QLabel("API Key:")
        lbl_key.setFixedWidth(80)
        row3.addWidget(lbl_key)
        self.entry_api_key = QLineEdit("lm-studio")
        self.entry_api_key.setEchoMode(QLineEdit.Password)
        row3.addWidget(self.entry_api_key)

        self.btn_toggle_key = QPushButton("Xem")
        self.btn_toggle_key.setFixedWidth(40)
        self.btn_toggle_key.clicked.connect(self._toggle_api_key_visibility)
        row3.addWidget(self.btn_toggle_key)

        self.btn_save_api = QPushButton("Lưu")
        self.btn_save_api.clicked.connect(self._save_api_config)
        row3.addWidget(self.btn_save_api)

        body_layout.addLayout(row3)
        self.api_body_frame.hide()
        api_layout.addWidget(self.api_body_frame)

        main_layout.addWidget(self.api_container)

    def _bind_view_model(self):
        self.vm.token_received.connect(self._on_token_received)
        self.vm.stream_started.connect(self._on_stream_started)
        self.vm.stream_finished.connect(self._on_stream_finished)
        self.vm.system_message.connect(self.append_message)
        self.vm.config_loaded.connect(self._on_config_loaded)
        self.vm.prompt_injected.connect(self._on_prompt_injected)

    # ==============================================================
    # PASSIVE UI SLOTS (Driven by ViewModel)
    # ==============================================================
    def _on_config_loaded(self, base_url: str, model_name: str, api_key: str):
        self.entry_base_url.setText(base_url)
        self.entry_model_name.setText(model_name)
        self.entry_api_key.setText(api_key)

    def reload_api_config(self):
        """Nạp lại cấu hình API sau khi người dùng lưu trong Cài đặt > Cấu hình AI."""
        self.vm.load_api_config()

    def _on_prompt_injected(self, prompt_text: str, auto_send: bool):
        self.text_message.setPlainText(prompt_text)
        self.text_message.setFocus()
        if auto_send:
            self._on_send()

    def _on_stream_started(self):
        self.btn_send.setEnabled(False)
        self.chat_history.append("<b style='color: #0284c7;'>AI:</b> ")

    def _on_token_received(self, token: str):
        cursor = self.chat_history.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(token)
        self.chat_history.setTextCursor(cursor)

    def _on_stream_finished(self, _full_reply: str):
        self.chat_history.append("<br>")
        self.btn_send.setEnabled(True)

    def append_message(self, sender: str, text: str, tag: str = "user"):
        color = "#0284c7" if tag == "user" else ("#059669" if tag == "ai" else "#64748b")
        self.chat_history.append(f"<b style='color: {color};'>{sender}:</b> {text}<br>")

    def clear_chat_history(self):
        self.chat_history.clear()
        self.chat_history.append("<span style='color: #64748b; font-style: italic;'>Hệ thống: Trợ lý AI đã sẵn sàng hỗ trợ bạn...</span><br>")

    # ==============================================================
    # PASSIVE USER INTERACTIONS (Forward to ViewModel)
    # ==============================================================
    def _on_send(self, on_complete_callback=None, is_replace_mode: bool = False):
        if not self.btn_send.isEnabled():
            return
        msg = self.text_message.toPlainText().strip()
        if not msg:
            return

        success = self.vm.send_prompt(
            prompt=msg,
            base_url=self.entry_base_url.text(),
            model_name=self.entry_model_name.text(),
            api_key=self.entry_api_key.text(),
            is_replace_mode=is_replace_mode,
            on_complete_callback=on_complete_callback
        )
        if success:
            self.text_message.clear()

    def _save_api_config(self):
        self.vm.save_api_config(
            self.entry_base_url.text(),
            self.entry_model_name.text(),
            self.entry_api_key.text()
        )

    def _toggle_api_key_visibility(self):
        self._api_key_visible = not self._api_key_visible
        self.entry_api_key.setEchoMode(QLineEdit.Normal if self._api_key_visible else QLineEdit.Password)

    def _toggle_input_expand(self):
        self._is_input_expanded = not self._is_input_expanded
        self.text_message.setFixedHeight(120 if self._is_input_expanded else 50)
        self.btn_expand_input.setText("Thu gọn" if self._is_input_expanded else "Mở rộng")

    def _toggle_api_config_section(self):
        self._is_api_config_expanded = not self._is_api_config_expanded
        if self._is_api_config_expanded:
            self.api_body_frame.show()
            self.btn_toggle_api.setText("Thu gọn")
        else:
            self.api_body_frame.hide()
            self.btn_toggle_api.setText("Mở rộng")

    def get_api_config(self) -> dict:
        return {
            "base_url": self.entry_base_url.text().strip(),
            "model_name": self.entry_model_name.text().strip(),
            "api_key": self.entry_api_key.text().strip(),
        }

    def inject_prompt_and_focus(self, prompt_text: str, auto_send: bool = False, on_complete_callback=None, is_replace_mode: bool = False):
        """Facade API tương thích ngược cho AppWindow và EventBus."""
        self.vm.inject_prompt_and_prepare(
            prompt_text=prompt_text,
            is_replace_mode=is_replace_mode,
            auto_send=auto_send,
            on_complete_callback=on_complete_callback
        )