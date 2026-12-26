# orchestra/ui/settings_page.py
"""Страница «Настройки оркестратора»: правила закрепления, программы, подробный лог движка,
передача знаний и сброс обучения. Белый список и запреты стратегий — свои страницы (whitelist_page, bans_page).
Всё читается и пишется через orchestra.control в фоне.

Ниже — настройки самой программы, которые в режимах Zapret 1 и 2 стоят на странице управления: «Запуск и поведение»
(автозапуск, трей, перезапуск Discord) и «Windows и блокировки». Страницы управления у оркестратора нет, и при
переписывании его страниц они пропали из этого режима (владелец 2026-12-20: «вернуть, чтобы Discord не перезапускался»).
Те же группы, те же сохранения: app.feature_facades.program_settings и discord.discord_restart."""

from __future__ import annotations

from datetime import datetime, timedelta

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QFont, QGuiApplication
from PyQt6.QtWidgets import QButtonGroup, QHBoxLayout
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    InfoBar,
    LineEdit,
    PrimaryPushButton,
    PlainTextEdit,
    PushButton,
    RadioButton,
    SpinBox,
)

from orchestra.ui.background import Background
from orchestra.ui.widgets import section_card
from ui.accessibility import set_control_accessibility
from ui.fluent_dialog import MessageBox
from ui.pages.base_page import BasePage
from ui.widgets.aligned_switch import AlignedSwitchButton
from app.ui_texts import tr as tr_catalog
from presets.ui.control.control_page_runtime_shared import apply_program_settings_toggles, set_toggle_checked
from presets.ui.control.windows_features.runtime import ControlPageWindowsFeatureMixin


def _card(parent, title: str, hint: str = "", icon=None):
    return section_card(parent, title, icon, hint)


class OrchestraSettingsPage(ControlPageWindowsFeatureMixin, BasePage):
    def __init__(self, parent=None, *, orchestra_feature, program_settings_feature=None):
        super().__init__(
            "Настройки оркестратора",
            "Как оркестратор закрепляет стратегии, какие программы обходит и как передать его знания другому устройству.",
            parent,
            title_key="page.orchestra_settings.title",
            subtitle_key="page.orchestra_settings.subtitle",
        )
        self._orchestra = orchestra_feature
        self._program_settings = program_settings_feature
        self._load_bg = Background()
        self._action_bg = Background()
        self._transfer_bg = Background()
        self._code_timer = QTimer(self)
        self._code_timer.setSingleShot(True)
        self._code_timer.timeout.connect(self._hide_code)
        self._program_load_bg = Background()
        self._program_save_bg = Background()
        self._loading = False
        self.gui_autostart_toggle = self.auto_dpi_toggle = self.tray_close_mode_combo = None
        self.discord_restart_toggle = None
        self.defender_toggle = self.max_block_toggle = self.state_media_block_toggle = None
        self._build_ui()

    def _service(self):
        return self._orchestra.service()

    def _t(self, key: str, default: str) -> str:
        return tr_catalog(key, language=self._ui_language, default=default)

    # ---------------------------------------------------------------- build
    def _build_ui(self) -> None:
        card, box = _card(self, self._t("page.orchestra_settings.section.rules", "Закрепление"), "Сколько успехов подряд закрепляют стратегию за сайтом и сколько неудач подряд её снимают. Закрепления, сделанные вами, не снимаются сами.", icon=FluentIcon.PIN)
        row = QHBoxLayout()
        row.addWidget(BodyLabel("Успехов для закрепления", card))
        self.lock_successes = SpinBox(card)
        self.lock_successes.setRange(1, 10)
        row.addWidget(self.lock_successes)
        row.addSpacing(24)
        row.addWidget(BodyLabel("Неудач для снятия", card))
        self.unlock_fails = SpinBox(card)
        self.unlock_fails.setRange(1, 10)
        row.addWidget(self.unlock_fails)
        row.addStretch(1)
        self.save_rules_btn = PrimaryPushButton("Сохранить", card)
        self.save_rules_btn.clicked.connect(self._save_rules)
        row.addWidget(self.save_rules_btn)
        box.addLayout(row)
        set_control_accessibility(self.lock_successes, name="Успехов подряд для закрепления стратегии")
        set_control_accessibility(self.unlock_fails, name="Неудач подряд для снятия закрепления")
        self.layout.addWidget(card)

        # which programs the orchestrator handles: the same rule as the preset «Программы» page (zapret2 v1.0.9 --applist)
        card, box = _card(self, self._t("page.orchestra_settings.section.programs", "Программы"), "Какие программы обходит оркестратор. Программы пишутся по имени файла, как в Диспетчере задач: steam.exe, через запятую или с новой строки. Включается со следующего запуска.", icon=FluentIcon.APPLICATION)
        self.programs_group = QButtonGroup(card)
        self._program_modes = {}
        for mode, title in (("off", "Все программы"), ("only", "Только эти программы"), ("skip", "Все, кроме этих программ")):
            button = RadioButton(title, card)
            self.programs_group.addButton(button)
            self._program_modes[mode] = button
            box.addWidget(button)
        self._program_modes["off"].setChecked(True)
        self.programs_edit = PlainTextEdit(card)
        self.programs_edit.setPlaceholderText("Например: steam.exe, tankix.exe, qbittorrent.exe")
        self.programs_edit.setFixedHeight(72)
        box.addWidget(self.programs_edit)
        row = QHBoxLayout()
        row.addWidget(CaptionLabel("«Все, кроме этих» — для игр с античитом, торрент-клиента, программы банка: их соединения обход не трогает.", card), 1)
        self.save_programs_btn = PrimaryPushButton("Сохранить", card)
        self.save_programs_btn.clicked.connect(self._save_programs)
        row.addWidget(self.save_programs_btn)
        box.addLayout(row)
        set_control_accessibility(self.programs_edit, name="Программы для правила оркестратора", description="Имена файлов программ через запятую или с новой строки")
        self.layout.addWidget(card)

        card, box = _card(self, self._t("page.orchestra_settings.section.speed", "Скорость больших передач"), "Если сервер открывается без обхода, большая загрузка или отдача идёт к нему мимо движка: быстрее и почти без нагрузки на процессор. Адрес выбирается сам: три соединения с ним подряд прошли без обхода, и обход там не понадобился ни разу. Если обход нужен, мимо движка идёт только само скачивание, а обход остаётся. Новое соединение движок снова проверяет.", icon=FluentIcon.SPEED_HIGH)
        row = QHBoxLayout()
        row.addWidget(BodyLabel("Пускать большие передачи мимо движка", card))
        row.addStretch(1)
        self.direct_switch = AlignedSwitchButton(card)
        self.direct_switch.checkedChanged.connect(self._save_direct)
        row.addWidget(self.direct_switch)
        box.addLayout(row)
        set_control_accessibility(self.direct_switch, name="Большие передачи без обхода идут мимо движка оркестратора")
        self.layout.addWidget(card)

        card, box = _card(self, self._t("page.orchestra_settings.section.debug", "Подробный лог движка"), "Для техподдержки: winws2 пишет подробный журнал в папку logs. Включается со следующего запуска; журнал большой, держите выключенным.", icon=FluentIcon.DEVELOPER_TOOLS)
        row = QHBoxLayout()
        row.addWidget(BodyLabel("Писать подробный лог", card))
        row.addStretch(1)
        self.debug_switch = AlignedSwitchButton(card)
        self.debug_switch.checkedChanged.connect(self._save_debug)
        row.addWidget(self.debug_switch)
        box.addLayout(row)
        set_control_accessibility(self.debug_switch, name="Подробный лог движка оркестратора")
        self.layout.addWidget(card)

        self._build_transfer()

        card, box = _card(self, self._t("page.orchestra_settings.section.learning", "Обучение"), "Забыть всё, что оркестратор выучил, и все закрепления. Запреты и белый список останутся, а прежние знания сохранятся в копии.", icon=FluentIcon.BROOM)
        row = QHBoxLayout()
        self.reset_btn = PushButton(FluentIcon.SYNC, "Сбросить обучение", card)
        self.reset_btn.clicked.connect(self._reset_learning)
        row.addWidget(self.reset_btn)
        row.addStretch(1)
        box.addLayout(row)
        self.layout.addWidget(card)
        if self._program_settings is not None:
            self._build_program_settings()
        self.layout.addStretch(1)

    def _build_transfer(self) -> None:
        """Передача знаний на другое устройство по одноразовому коду (владелец 2026-12-22)."""
        card, box = _card(self, self._t("page.orchestra_settings.section.transfer", "Передача знаний"), "Другое устройство с Zapret сразу получит всё, чему научился этот оркестратор: рабочие стратегии для сайтов, закрепления и запреты. Устройства могут быть где угодно. Знания идут через сервер Zapret в зашифрованном виде: ключ — сам код, прочитать их сервер не может.", icon=FluentIcon.SHARE)
        row = QHBoxLayout()
        row.addWidget(BodyLabel("Передать с этого устройства", card))
        row.addStretch(1)
        self.send_knowledge_btn = PrimaryPushButton(FluentIcon.SEND, "Создать код", card)
        self.send_knowledge_btn.clicked.connect(self._send_knowledge)
        row.addWidget(self.send_knowledge_btn)
        box.addLayout(row)
        # код — отдельная плашка, нажатие копирует его
        self.code_btn = PushButton(FluentIcon.COPY, "", card)
        font = QFont("Consolas")
        font.setPixelSize(24)
        font.setBold(True)
        self.code_btn.setFont(font)
        self.code_btn.setMinimumHeight(56)
        self.code_btn.setToolTip("Нажмите, чтобы скопировать код")
        self.code_btn.clicked.connect(self._copy_code)
        self.code_btn.hide()
        box.addWidget(self.code_btn)
        self.code_hint = CaptionLabel("", card)
        self.code_hint.setWordWrap(True)
        self.code_hint.hide()
        box.addWidget(self.code_hint)
        row = QHBoxLayout()
        row.addWidget(BodyLabel("Принять на это устройство", card))
        row.addStretch(1)
        self.code_edit = LineEdit(card)
        self.code_edit.setPlaceholderText("Код, например 7K3M-Q9XA-42TB")
        self.code_edit.setMinimumWidth(260)
        self.code_edit.returnPressed.connect(self._receive_knowledge)
        row.addWidget(self.code_edit)
        self.receive_knowledge_btn = PushButton(FluentIcon.DOWNLOAD, "Принять", card)
        self.receive_knowledge_btn.clicked.connect(self._receive_knowledge)
        row.addWidget(self.receive_knowledge_btn)
        box.addLayout(row)
        # прежние знания: копия делается сама перед приёмом чужих и перед сбросом (orchestra.knowledge_copy)
        row = QHBoxLayout()
        self.copy_label = BodyLabel("", card)
        self.copy_label.setWordWrap(True)
        row.addWidget(self.copy_label, 1)
        self.bring_back_btn = PushButton(FluentIcon.HISTORY, "Вернуть прежние", card)
        self.bring_back_btn.clicked.connect(self._bring_back_knowledge)
        row.addWidget(self.bring_back_btn)
        box.addLayout(row)
        self._show_copy(None)
        set_control_accessibility(self.bring_back_btn, name="Вернуть прежние знания оркестратора")
        set_control_accessibility(self.send_knowledge_btn, name="Создать код для передачи знаний оркестратора")
        set_control_accessibility(self.code_edit, name="Код передачи знаний с другого устройства")
        set_control_accessibility(self.receive_knowledge_btn, name="Принять знания оркестратора по коду")
        self.layout.addWidget(card)

    def _build_program_settings(self) -> None:
        from qfluentwidgets import SettingCardGroup

        from platforms import Cap, current as current_platform
        from presets.ui.control.zapret2.sections_build import build_program_settings_group
        from ui.widgets.win11_controls import Win11ComboRow, Win11ToggleRow

        group = build_program_settings_group(
            tr_fn=self._t,
            content_parent=self.content,
            setting_card_group_cls=SettingCardGroup,
            win11_toggle_row_cls=Win11ToggleRow,
            win11_combo_row_cls=Win11ComboRow,
            on_gui_autostart_toggled=lambda on: self._request_program_settings_save("gui_autostart", bool(on)),
            on_auto_dpi_toggled=lambda on: self._request_program_settings_save("auto_dpi", bool(on)),
            on_tray_close_mode_changed=lambda mode: self._request_program_settings_save("tray_close_mode", str(mode or "normal")),
            on_discord_restart_changed=self._save_discord_restart,
        )
        self.gui_autostart_toggle = group.gui_autostart_toggle
        self.auto_dpi_toggle = group.auto_dpi_toggle
        self.tray_close_mode_combo = group.tray_close_mode_combo
        self.discord_restart_toggle = group.discord_restart_toggle
        # у оркестратора стратегию сам выбирает движок: Discord перезапускается при запуске и остановке обхода
        self.discord_restart_toggle.set_texts(
            self._t("page.dpi_settings.discord_restart.title", "Перезапуск Discord"),
            "Перезапускать Discord, когда обход включается или выключается",
        )
        self.layout.addWidget(group.card)

        if not current_platform().has(Cap.DEFENDER):
            return  # Defender, MAX и блокировки через hosts есть только в Windows
        from presets.ui.control.windows_features.build import build_windows_settings_group

        windows = build_windows_settings_group(
            tr_fn=self._t,
            content_parent=self.content,
            setting_card_group_cls=SettingCardGroup,
            win11_toggle_row_cls=Win11ToggleRow,
            on_defender_toggled=self._on_defender_toggled,
            on_max_blocker_toggled=self._on_max_blocker_toggled,
            on_state_media_block_toggled=self._on_state_media_block_toggled,
        )
        self.defender_toggle = windows.defender_toggle
        self.max_block_toggle = windows.max_block_toggle
        self.state_media_block_toggle = windows.state_media_block_toggle
        self.layout.addWidget(windows.card)

    # ---------------------------------------------------------------- data
    def on_page_activated(self) -> None:
        self._reload()
        self._sync_program_settings()

    def cleanup(self) -> None:
        self._load_bg.close()
        self._action_bg.close()
        self._transfer_bg.close()
        self._code_timer.stop()
        self._program_load_bg.close()
        self._program_save_bg.close()
        super().cleanup()

    # ------------------------------------------------- program settings (the same ones as on the control pages)
    def _sync_program_settings(self) -> None:
        feature = self._program_settings
        if feature is None:
            return

        def load():
            from discord.discord_restart import get_discord_restart_setting

            return feature.load_program_settings_snapshot(), bool(get_discord_restart_setting(default=True))

        self._program_load_bg.run(load, self._apply_program_settings, self._failed)

    def _apply_program_settings(self, result) -> None:
        snapshot, discord_restart = result
        apply_program_settings_toggles(
            snapshot,
            auto_dpi_toggle=self.auto_dpi_toggle,
            gui_autostart_toggle=self.gui_autostart_toggle,
            tray_close_mode_combo=self.tray_close_mode_combo,
            defender_toggle=self.defender_toggle,
            max_block_toggle=self.max_block_toggle,
            state_media_block_toggle=self.state_media_block_toggle,
        )
        if self.discord_restart_toggle is not None:
            set_toggle_checked(self.discord_restart_toggle, discord_restart)

    def _save_discord_restart(self, enabled: bool) -> None:
        text = "Discord будет перезапускаться при включении и выключении обхода" if enabled else "Discord больше не перезапускается"
        self._program_save_bg.run(lambda: self._program_settings.save_program_setting("discord_restart", bool(enabled)), self._done_program(text), self._failed_program)

    def _request_program_settings_save(self, action: str, value: object) -> None:
        feature = self._program_settings
        if feature is None:
            return
        self._program_save_bg.run(
            lambda: feature.save_program_setting(action, value),
            lambda result: self._on_program_setting_saved(action, result),
            self._failed_program,
        )

    def _on_program_setting_saved(self, action: str, result) -> None:
        try:
            if action == "auto_dpi":
                InfoBar.success(str(getattr(result, "title", "") or "Автозапуск DPI"), str(getattr(result, "message", "") or ""), parent=self.window(), duration=2500)
            elif action == "tray_close_mode":
                self._program_settings.remember_tray_close_mode(str(result or "normal"))
            else:
                toggle = {"gui_autostart": self.gui_autostart_toggle, "defender_disabled": self.defender_toggle,
                          "max_block": self.max_block_toggle, "state_media_block": self.state_media_block_toggle}.get(action)
                self._show_windows_feature_action_result(result, toggle)
        finally:
            self._sync_program_settings()

    def _done_program(self, text: str):
        def done(_result) -> None:
            InfoBar.success("Готово", text, parent=self.window(), duration=2500)
            self._sync_program_settings()
        return done

    def _failed_program(self, error: str) -> None:
        InfoBar.warning("Ошибка", f"Не удалось сохранить настройку: {error}", parent=self.window(), duration=5000)
        self._sync_program_settings()

    # what ControlPageWindowsFeatureMixin asks of a page
    def _create_program_settings_admin_check_worker(self, request_id: int, *, parent=None):
        return self._program_settings.create_program_settings_admin_check_worker(request_id, parent=parent)

    def _set_status(self, msg: str) -> None:
        pass  # у страницы нет строки состояния: итог показывает всплывающее сообщение

    def _set_toggle_checked(self, toggle, checked: bool) -> None:
        if toggle is not None:
            set_toggle_checked(toggle, checked)

    def _reload(self) -> None:
        service = self._service()
        self._load_bg.run(service.settings, self._apply, self._failed)

    def _apply(self, settings) -> None:
        self._loading = True
        try:
            self.lock_successes.setValue(settings.lock_successes)
            self.unlock_fails.setValue(settings.unlock_fails)
            self.debug_switch.setChecked(settings.debug_log)
            self.direct_switch.setChecked(settings.heavy_direct)
            self._program_modes.get(settings.programs_mode, self._program_modes["off"]).setChecked(True)
            self.programs_edit.setPlainText("\n".join(settings.programs))
            self._show_copy(settings.knowledge_copy)
        finally:
            self._loading = False

    def _failed(self, error: str) -> None:
        InfoBar.error("Не получилось", error, parent=self.window(), duration=5000)

    def _done(self, text: str):
        def done(restarted) -> None:
            suffix = " Оркестратор перезапущен." if restarted is True else ""
            InfoBar.success("Готово", text + suffix, parent=self.window(), duration=2500)
            self._reload()
        return done

    # ---------------------------------------------------------------- actions
    def _save_rules(self) -> None:
        service = self._service()
        successes, fails = self.lock_successes.value(), self.unlock_fails.value()
        self._action_bg.run(lambda: service.set_rules(successes, fails), self._done("Правила закрепления сохранены"), self._failed)

    def _save_programs(self) -> None:
        service = self._service()
        mode = next((m for m, button in self._program_modes.items() if button.isChecked()), "off")
        text = self.programs_edit.toPlainText()
        if mode != "off" and not text.strip():
            self._failed("Впишите хотя бы одну программу, например steam.exe")
            return
        self._action_bg.run(lambda: service.set_programs(mode, text), self._done("Правило программ сохранено"), self._failed)

    def _save_debug(self, checked: bool) -> None:
        if self._loading:
            return
        service = self._service()
        self._action_bg.run(lambda: service.set_debug_log(bool(checked)), self._done("Подробный лог " + ("включится со следующего запуска" if checked else "выключен")), self._failed)

    def _save_direct(self, checked: bool) -> None:
        if self._loading:
            return
        service = self._service()
        self._action_bg.run(lambda: service.set_heavy_direct(bool(checked)), self._done("Большие передачи " + ("идут мимо движка" if checked else "идут через движок")), self._failed)

    # ------------------------------------------------- передача знаний
    def _transfer_busy(self, busy: bool) -> None:
        for control in (self.send_knowledge_btn, self.receive_knowledge_btn, self.code_edit):
            control.setEnabled(not busy)
        if not busy:
            self.send_knowledge_btn.setText("Создать код")
            self.receive_knowledge_btn.setText("Принять")

    def _transfer_failed(self, error: str) -> None:
        self._transfer_busy(False)
        self._failed(error)

    def _send_knowledge(self) -> None:
        self._hide_code()
        self._transfer_busy(True)
        self.send_knowledge_btn.setText("Отправляю…")
        self._transfer_bg.run(self._service().send_knowledge, self._show_code, self._transfer_failed)

    def _show_code(self, sent) -> None:
        self._transfer_busy(False)
        until = (datetime.now() + timedelta(seconds=sent.seconds_left)).strftime("%H:%M")
        self.code_btn.setText(sent.code)
        set_control_accessibility(self.code_btn, name=f"Код передачи {sent.code}", description="Нажмите, чтобы скопировать")
        self.code_hint.setText(f"Сайтов в посылке: {sent.sites}. На другом устройстве откройте «Настройки оркестратора» → «Передача знаний», введите код и нажмите «Принять». Код действует до {until} и срабатывает один раз.")
        self.code_btn.show()
        self.code_hint.show()
        self._code_timer.start(max(1, sent.seconds_left) * 1000)

    def _hide_code(self) -> None:
        self._code_timer.stop()
        self.code_btn.hide()
        self.code_btn.setText("")
        self.code_hint.hide()

    def _copy_code(self) -> None:
        QGuiApplication.clipboard().setText(self.code_btn.text())
        InfoBar.success("Код скопирован", "Введите его на другом устройстве", parent=self.window(), duration=2500)

    def _receive_knowledge(self) -> None:
        code = self.code_edit.text().strip()
        if not code:
            self._failed("Введите код с другого устройства")
            return
        service = self._service()
        self._transfer_busy(True)
        self.receive_knowledge_btn.setText("Принимаю…")
        self._transfer_bg.run(lambda: service.receive_knowledge(code), self._knowledge_received, self._transfer_failed)

    def _knowledge_received(self, got) -> None:
        self._transfer_busy(False)
        self.code_edit.clear()
        InfoBar.success("Знания приняты", got.text + (" Оркестратор перезапущен." if got.restarted else ""), parent=self.window(), duration=8000)
        self._reload()

    def _show_copy(self, copy) -> None:
        self._copy = copy
        self.copy_label.setText(f"Прежние знания сохранены: {copy.text}" if copy else "")
        self.copy_label.setVisible(copy is not None)
        self.bring_back_btn.setVisible(copy is not None)

    def _bring_back_knowledge(self) -> None:
        if self._copy is None or not self._confirm(
            "Вернуть прежние знания?",
            f"Оркестратор снова будет знать то, что знал в этот момент: {self._copy.text}. Всё, что он выучил после этого, забудется.",
        ):
            return
        self._action_bg.run(self._service().bring_back_knowledge, self._done("Прежние знания возвращены."), self._failed)

    def _reset_learning(self) -> None:
        if not self._confirm("Сбросить обучение?", "Оркестратор забудет, какие стратегии работают, и снимет все закрепления. Запреты и белый список останутся. Прежние знания сохранятся в копии, их можно будет вернуть."):
            return
        service = self._service()
        self._action_bg.run(service.clear_learned, self._done("Обучение сброшено"), self._failed)

    def _confirm(self, title: str, text: str) -> bool:
        box = MessageBox(title, text, self.window())
        box.yesButton.setText("Да")
        box.cancelButton.setText("Отмена")
        return bool(box.exec())
