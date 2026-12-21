"""Карточка «Отчёты разработчикам» на вкладке отправки журналов: автоотчёты (reports), код установки и кнопка
«Отправить журнал сейчас». Данные и действия — через фасад журналов (app.feature_facades.logs)."""

from __future__ import annotations

from dataclasses import dataclass

from ui.accessibility import set_control_accessibility, set_state_text
from ui.fluent_widgets import set_tooltip


@dataclass(slots=True)
class ReportsCardWidgets:
    card: object
    desc_label: object
    toggle: object
    code_label: object
    code_hint_label: object
    copy_btn: object
    send_btn: object
    status_label: object


def build_reports_card(
    *,
    parent_layout,
    tr_fn,
    settings_card_cls,
    qwidget_cls,
    qhbox_layout_cls,
    body_label_cls,
    caption_label_cls,
    strong_body_label_cls,
    push_button_cls,
    code: str,
    enabled: bool,
    on_toggle,
    on_copy,
    on_send,
) -> ReportsCardWidgets:
    from ui.widgets.win11_controls import Win11ToggleRow

    card = settings_card_cls(tr_fn("page.logs.reports.card.title", "Отчёты разработчикам"))
    desc = body_label_cls(tr_fn("page.logs.reports.desc", ""))
    desc.setWordWrap(True)
    card.add_widget(desc)

    toggle = Win11ToggleRow(
        "fa5s.paper-plane",
        tr_fn("page.logs.reports.toggle.title", "Отправлять отчёты автоматически"),
        tr_fn("page.logs.reports.toggle.desc", ""),
    )
    toggle.setChecked(bool(enabled), block_signals=True)
    toggle.toggled.connect(on_toggle)
    card.add_widget(toggle)

    code_row = qwidget_cls()
    row = qhbox_layout_cls(code_row)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(12)
    code_label = strong_body_label_cls(tr_fn("page.logs.reports.code", "Код вашей установки: {code}").format(code=code))
    code_label.setTextInteractionFlags(code_label.textInteractionFlags() | _selectable_flags())
    row.addWidget(code_label)
    row.addStretch(1)
    copy_btn = push_button_cls()
    copy_btn.setText(tr_fn("page.logs.reports.button.copy", "Скопировать код"))
    copy_btn.clicked.connect(on_copy)
    row.addWidget(copy_btn)
    card.add_widget(code_row)

    code_hint = caption_label_cls(tr_fn("page.logs.reports.code.hint", ""))
    code_hint.setWordWrap(True)
    card.add_widget(code_hint)

    send_row = qwidget_cls()
    send_layout = qhbox_layout_cls(send_row)
    send_layout.setContentsMargins(0, 0, 0, 0)
    send_layout.setSpacing(12)
    send_btn = push_button_cls()
    send_btn.setText(tr_fn("page.logs.reports.button.send", "Отправить журнал сейчас"))
    send_btn.clicked.connect(on_send)
    send_layout.addWidget(send_btn)
    status = caption_label_cls("")
    status.setWordWrap(True)
    send_layout.addWidget(status, 1)
    card.add_widget(send_row)

    parent_layout.addWidget(card)
    widgets = ReportsCardWidgets(card, desc, toggle, code_label, code_hint, copy_btn, send_btn, status)
    apply_reports_card_accessibility(widgets, tr_fn)
    return widgets


def _selectable_flags():
    from PyQt6.QtCore import Qt

    return Qt.TextInteractionFlag.TextSelectableByMouse


def apply_reports_card_accessibility(widgets: ReportsCardWidgets, tr_fn) -> None:
    send_name = tr_fn("page.logs.reports.button.send", "Отправить журнал сейчас")
    send_desc = tr_fn("page.logs.reports.button.send.description", "")
    set_control_accessibility(widgets.send_btn, name=send_name, description=send_desc)
    set_state_text(widgets.send_btn, send_name)
    set_tooltip(widgets.send_btn, send_desc)
    copy_name = tr_fn("page.logs.reports.button.copy", "Скопировать код")
    set_control_accessibility(widgets.copy_btn, name=copy_name, description=widgets.code_label.text())
    set_state_text(widgets.copy_btn, copy_name)
    set_control_accessibility(widgets.desc_label, name=tr_fn("page.logs.reports.card.title", ""), description=widgets.desc_label.text())
    set_control_accessibility(widgets.code_label, name=widgets.code_label.text(), description=widgets.code_hint_label.text())


def status_text(tr_fn, result: str, code: str) -> str:
    key = {"done": "page.logs.reports.status.done", "later": "page.logs.reports.status.later",
           "limit": "page.logs.reports.status.limit", "dropped": "page.logs.reports.status.dropped",
           "sending": "page.logs.reports.status.sending", "copied": "page.logs.reports.status.copied"}.get(result)
    return tr_fn(key, "").format(code=code) if key else ""
