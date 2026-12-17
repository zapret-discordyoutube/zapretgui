# orchestra/ui/settings_page.py
"""Страница «Настройки оркестратора»: правила закрепления, подробный лог движка, белый список,
запреты стратегий и сброс обучения. Всё читается и пишется через orchestra.control в фоне."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QButtonGroup, QHBoxLayout, QListWidgetItem
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    InfoBar,
    LineEdit,
    ListWidget,
    PrimaryPushButton,
    PlainTextEdit,
    PushButton,
    RadioButton,
    SpinBox,
)

from orchestra.control import POOL_TITLES
from orchestra.ui.background import Background
from orchestra.ui.widgets import section_card
from ui.accessibility import set_control_accessibility
from ui.fluent_dialog import MessageBox
from ui.pages.base_page import BasePage
from ui.widgets.aligned_switch import AlignedSwitchButton
from app.ui_texts import tr as tr_catalog


def _card(parent, title: str, hint: str = "", icon=None):
    return section_card(parent, title, icon, hint)


class OrchestraSettingsPage(BasePage):
    def __init__(self, parent=None, *, orchestra_feature):
        super().__init__(
            "Настройки оркестратора",
            "Как оркестратор закрепляет стратегии, какие сайты не трогает и какие стратегии запрещены.",
            parent,
            title_key="page.orchestra_settings.title",
            subtitle_key="page.orchestra_settings.subtitle",
        )
        self._orchestra = orchestra_feature
        self._load_bg = Background()
        self._action_bg = Background()
        self._loading = False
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

        card, box = _card(self, self._t("page.orchestra_settings.section.whitelist", "Белый список"), "Сайты, которые оркестратор не трогает: трафик к ним идёт без обхода.", icon=FluentIcon.COMPLETED)
        row = QHBoxLayout()
        self.wl_input = LineEdit(card)
        self.wl_input.setPlaceholderText("example.com")
        self.wl_input.returnPressed.connect(self._wl_add)
        row.addWidget(self.wl_input, 1)
        self.wl_add_btn = PushButton(FluentIcon.ADD, "Добавить", card)
        self.wl_add_btn.clicked.connect(self._wl_add)
        row.addWidget(self.wl_add_btn)
        self.wl_remove_btn = PushButton(FluentIcon.DELETE, "Убрать выбранный", card)
        self.wl_remove_btn.clicked.connect(self._wl_remove)
        row.addWidget(self.wl_remove_btn)
        box.addLayout(row)
        self.wl_list = ListWidget(card)
        # a fixed height: an empty list must not stand as half a screen of blank space (22.0.0.5)
        self.wl_list.setFixedHeight(150)
        box.addWidget(self.wl_list)
        self.wl_system = CaptionLabel("", card)
        self.wl_system.setWordWrap(True)
        box.addWidget(self.wl_system)
        self.layout.addWidget(card)

        card, box = _card(self, self._t("page.orchestra_settings.section.bans", "Запрещённые стратегии"), "Эти стратегии оркестратор не выбирает для сайта. Встроенных запретов нет: на сайтах известных заблокированных сервисов (Discord, YouTube и другие из списков программы) «pass» — без обхода — просто пробуется последним.", icon=FluentIcon.CANCEL)
        self.bans_list = ListWidget(card)
        self.bans_list.setFixedHeight(200)
        box.addWidget(self.bans_list)
        row = QHBoxLayout()
        self.unban_btn = PushButton(FluentIcon.ACCEPT, "Разрешить выбранную", card)
        self.unban_btn.clicked.connect(self._unban)
        row.addWidget(self.unban_btn)
        self.clear_bans_btn = PushButton(FluentIcon.BROOM, "Снять все мои запреты", card)
        self.clear_bans_btn.clicked.connect(self._clear_bans)
        row.addWidget(self.clear_bans_btn)
        row.addStretch(1)
        box.addLayout(row)
        self.layout.addWidget(card)

        card, box = _card(self, self._t("page.orchestra_settings.section.learning", "Обучение"), "Забыть всё, что оркестратор выучил, и все закрепления. Запреты и белый список останутся.", icon=FluentIcon.BROOM)
        row = QHBoxLayout()
        self.reset_btn = PushButton(FluentIcon.SYNC, "Сбросить обучение", card)
        self.reset_btn.clicked.connect(self._reset_learning)
        row.addWidget(self.reset_btn)
        row.addStretch(1)
        box.addLayout(row)
        self.layout.addWidget(card)
        self.layout.addStretch(1)

    # ---------------------------------------------------------------- data
    def on_page_activated(self) -> None:
        self._reload()

    def cleanup(self) -> None:
        self._load_bg.close()
        self._action_bg.close()
        super().cleanup()

    def _reload(self) -> None:
        service = self._service()
        self._load_bg.run(lambda: (service.settings(), service.bans()), self._apply, self._failed)

    def _apply(self, result) -> None:
        settings, bans = result
        self._loading = True
        try:
            self.lock_successes.setValue(settings.lock_successes)
            self.unlock_fails.setValue(settings.unlock_fails)
            self.debug_switch.setChecked(settings.debug_log)
            self._program_modes.get(settings.programs_mode, self._program_modes["off"]).setChecked(True)
            self.programs_edit.setPlainText("\n".join(settings.programs))
        finally:
            self._loading = False
        self.wl_list.clear()
        for domain in settings.whitelist_user:
            self.wl_list.addItem(QListWidgetItem(FluentIcon.GLOBE.icon(), domain))
        if not settings.whitelist_user:
            self.wl_list.addItem(QListWidgetItem("Своих сайтов нет"))
        self.wl_system.setText(f"Встроенные (не убираются): {len(settings.whitelist_system)} — " + ", ".join(settings.whitelist_system[:12]) + (" …" if len(settings.whitelist_system) > 12 else ""))
        self.bans_list.clear()
        for host, pool, strategy, system in bans:
            item = QListWidgetItem(f"{host}   {POOL_TITLES.get(pool, pool)}   {strategy}" + ("   (системный)" if system else ""))
            item.setIcon((FluentIcon.SETTING if system else FluentIcon.CANCEL).icon())
            item.setData(Qt.ItemDataRole.UserRole, (host, pool, strategy, system))
            self.bans_list.addItem(item)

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

    def _wl_add(self) -> None:
        domain = self.wl_input.text().strip().lower()
        if not domain:
            return
        service = self._service()
        self.wl_input.clear()

        def done(added) -> None:
            if added:
                self._done(f"{domain} в белом списке")(False)
            else:
                InfoBar.warning("Уже есть", f"{domain} уже в белом списке", parent=self.window(), duration=2500)

        self._action_bg.run(lambda: service.whitelist_add(domain), done, self._failed)

    def _wl_remove(self) -> None:
        item = self.wl_list.currentItem()
        domain = item.text() if item is not None else ""
        if not domain or " " in domain:
            return
        service = self._service()
        self._action_bg.run(lambda: service.whitelist_remove(domain), self._done(f"{domain} убран из белого списка"), self._failed)

    def _unban(self) -> None:
        item = self.bans_list.currentItem()
        data = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if not data:
            return
        host, pool, strategy, system = data
        if system:
            InfoBar.warning("Системный запрет", "Его не снять: «pass» для этого сайта точно не поможет", parent=self.window(), duration=3000)
            return
        service = self._service()
        self._action_bg.run(lambda: service.unban(host, pool, strategy), self._done(f"{strategy} снова разрешена для {host}"), self._failed)

    def _clear_bans(self) -> None:
        if not self._confirm("Снять все ваши запреты?", "Системные запреты останутся."):
            return
        service = self._service()
        self._action_bg.run(service.clear_bans, self._done("Ваши запреты сняты"), self._failed)

    def _reset_learning(self) -> None:
        if not self._confirm("Сбросить обучение?", "Оркестратор забудет, какие стратегии работают, и снимет все закрепления. Запреты и белый список останутся."):
            return
        service = self._service()
        self._action_bg.run(service.clear_learned, self._done("Обучение сброшено"), self._failed)

    def _confirm(self, title: str, text: str) -> bool:
        box = MessageBox(title, text, self.window())
        box.yesButton.setText("Да")
        box.cancelButton.setText("Отмена")
        return bool(box.exec())
