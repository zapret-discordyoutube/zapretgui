"""Страница «Программы»: общее правило пресета для программ (zapret2 v1.0.9, ``--applist``).

Человек выбирает, кого обход касается: всех программ, только перечисленных, или всех, кроме
перечисленных (игры, торренты, программы банка). Правило пишется в сам пресет первыми профилями
без действий (``profile.program_lists.with_preset_program_rule``) — так, как советует автор zapret2,
и пресет остаётся источником истины: при запуске ничего не подставляется.

Страница только показывает правило и отдаёт готовые действия сервиса потоку
(``profile.program_rule_worker``); файлы она не читает.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from qfluentwidgets import (
    BodyLabel,
    BreadcrumbBar,
    CaptionLabel,
    InfoBar,
    PlainTextEdit,
    PrimaryPushButton,
    RadioButton,
    StrongBodyLabel,
)
from PyQt6.QtWidgets import QButtonGroup, QVBoxLayout, QWidget

from app.ui_texts import tr as tr_catalog
from profile.program_lists import (
    PRESET_RULE_OFF,
    PRESET_RULE_ONLY,
    PRESET_RULE_SKIP,
    normalize_programs,
)
from settings.mode import ZAPRET2_MODE
from ui.accessibility import set_breadcrumb_accessibility, set_control_accessibility, set_state_text
from core.background.one_shot_worker_runtime import OneShotWorkerRuntime
from ui.pages.base_page import BasePage
from utils.hidden_errors import hidden_error


_MODES: tuple[tuple[str, str, str], ...] = (
    (PRESET_RULE_OFF, "Все программы", "Обход работает для всех программ компьютера, как раньше."),
    (
        PRESET_RULE_ONLY,
        "Только эти программы",
        "Обход только для перечисленных программ. Остальные программы и соединения, чью программу не удалось "
        "узнать, идут напрямую.",
    ),
    (
        PRESET_RULE_SKIP,
        "Все, кроме этих программ",
        "Перечисленные программы обход не трогает никогда: например, игры с античитом, торрент-клиент, "
        "программа банка.",
    ),
)


class PresetProgramsPageBase(BasePage):
    launch_method = ZAPRET2_MODE
    title_key = "page.winws2_preset_programs.title"
    control_key = "page.winws2_profile_setup.breadcrumb.control"
    profiles_key = "page.winws2_pages.title"
    profiles_default = "Настройка пресета"

    def __init__(
        self,
        parent=None,
        *,
        create_preset_program_rule_load_worker,
        create_preset_program_rule_save_worker,
        open_profiles,
        open_root,
        ui_state_store=None,
    ):
        super().__init__(title="Программы", parent=parent, title_key=self.title_key)
        self._create_load_worker_fn = create_preset_program_rule_load_worker
        self._create_save_worker_fn = create_preset_program_rule_save_worker
        self._open_profiles = open_profiles
        self._open_root = open_root
        self._load_runtime = OneShotWorkerRuntime()
        self._save_runtime = OneShotWorkerRuntime()
        self._loaded_rule = None
        self._dirty = True
        self._saving = False
        # Человек уже правит выбор или список: перечитанное правило не затирает правку, пока её не сохранят.
        self._edited = False
        self._applying = False
        self._cleanup_in_progress = False
        self._ui_state_store = None
        self._ui_state_unsubscribe = None
        self._mode_buttons: dict[str, RadioButton] = {}
        self._build_content()
        self.bind_ui_state_store(ui_state_store)

    # --- построение ------------------------------------------------------------------------------

    def _build_content(self) -> None:
        if self.title_label is not None:
            self.title_label.hide()
        if self.subtitle_label is not None:
            self.subtitle_label.hide()

        self._breadcrumb = BreadcrumbBar(self)
        self._breadcrumb.currentItemChanged.connect(self._on_breadcrumb_item_changed)
        self.layout.addWidget(self._breadcrumb)

        intro = BodyLabel(
            "Для каких программ компьютера работает обход в этом пресете. Движок узнаёт программу по первому "
            "пакету соединения. Правило записывается в начало пресета первыми профилями без действий."
        )
        intro.setWordWrap(True)
        self._intro = intro
        self.layout.addWidget(intro)

        box = QWidget(self)
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(0, 8, 0, 0)
        box_layout.setSpacing(6)
        self._mode_group = QButtonGroup(self)
        for mode, label, description in _MODES:
            button = RadioButton(label, box)
            set_control_accessibility(button, name=label, description=description)
            hint = CaptionLabel(description, box)
            hint.setWordWrap(True)
            hint.setContentsMargins(28, 0, 0, 6)
            self._mode_group.addButton(button)
            self._mode_buttons[mode] = button
            box_layout.addWidget(button)
            box_layout.addWidget(hint)
            button.toggled.connect(lambda checked, _m=mode: checked and self._on_mode_toggled())
        self._mode_box = box
        self.layout.addWidget(box)

        self.layout.addWidget(StrongBodyLabel("Программы"))
        self._programs_edit = PlainTextEdit(self)
        self._programs_edit.setPlaceholderText("steam.exe\ntankix.exe\nqbittorrent.exe")
        self._programs_edit.setFixedHeight(140)
        set_control_accessibility(
            self._programs_edit,
            name="Программы",
            description="Имена exe по одному в строке или через запятую; папку писать не нужно.",
        )
        self._programs_edit.textChanged.connect(self._mark_edited)
        self.layout.addWidget(self._programs_edit)
        note = CaptionLabel(
            "Имя файла программы, как в Диспетчере задач на вкладке «Подробности», например steam.exe. "
            "Регистр букв не важен. Соединения, открытые до запуска Zapret, программу не узнают."
        )
        note.setWordWrap(True)
        self.layout.addWidget(note)

        self._save_button = PrimaryPushButton("Сохранить в пресет", self)
        self._save_button.clicked.connect(self._on_save_clicked)
        self.layout.addWidget(self._save_button, 0, Qt.AlignmentFlag.AlignLeft)
        self._status = CaptionLabel("", self)
        self._status.setWordWrap(True)
        self.layout.addWidget(self._status)
        self.layout.addStretch(1)

        self._applying = True  # начальный выбор ставит страница, а не человек
        try:
            self._set_mode(PRESET_RULE_OFF)
        finally:
            self._applying = False
        self._rebuild_breadcrumb()

    def onboarding_target(self, name: str):
        if name == "programs_mode":
            return [self._mode_box]
        if name == "programs_list":
            return [self._programs_edit, self._save_button]
        return None

    # --- состояние -------------------------------------------------------------------------------

    def _current_mode(self) -> str:
        for mode, button in self._mode_buttons.items():
            if button.isChecked():
                return mode
        return PRESET_RULE_OFF

    def _set_mode(self, mode: str) -> None:
        button = self._mode_buttons.get(mode) or self._mode_buttons[PRESET_RULE_OFF]
        button.setChecked(True)
        self._sync_editor_enabled()

    def _on_mode_toggled(self) -> None:
        self._sync_editor_enabled()
        self._mark_edited()

    def _mark_edited(self) -> None:
        if not self._applying:
            self._edited = True

    def _sync_editor_enabled(self) -> None:
        # Поле не выключается (на прокручиваемой странице это уводит фокус), а только становится «для чтения».
        self._programs_edit.setReadOnly(self._current_mode() == PRESET_RULE_OFF)

    def _apply_rule(self, rule) -> None:
        self._loaded_rule = rule
        self._applying = True
        try:
            self._set_mode(str(getattr(rule, "mode", PRESET_RULE_OFF) or PRESET_RULE_OFF))
            self._programs_edit.setPlainText("\n".join(getattr(rule, "programs", ()) or ()))
        finally:
            self._applying = False
        self._edited = False
        self._show_status(self._rule_words(rule))

    @staticmethod
    def _rule_words(rule) -> str:
        programs = tuple(getattr(rule, "programs", ()) or ())
        mode = str(getattr(rule, "mode", PRESET_RULE_OFF) or PRESET_RULE_OFF)
        if mode == PRESET_RULE_ONLY:
            return f"Сейчас в пресете: обход только для {len(programs)} программ."
        if mode == PRESET_RULE_SKIP:
            return f"Сейчас в пресете: {len(programs)} программ обход не трогает."
        return "Сейчас в пресете: обход для всех программ."

    def _show_status(self, text: str) -> None:
        self._status.setText(text)
        set_state_text(self._status, text)

    # --- загрузка и запись -----------------------------------------------------------------------

    def on_page_activated(self) -> None:
        if self._dirty:
            self._reload_rule()

    def _reload_rule(self) -> None:
        if self._cleanup_in_progress or self._load_runtime.is_running():
            return
        self._dirty = False
        self._load_runtime.start_qthread_worker(
            worker_factory=lambda request_id: self._create_load_worker_fn(request_id, self.launch_method, self),
            on_loaded=self._on_rule_loaded,
            on_failed=self._on_rule_failed,
            loaded_signal_name="done",
        )

    def _on_rule_loaded(self, _request_id: int, rule) -> None:
        if self._saving:
            return
        if self._edited:
            # Правку человека не трогаем: только говорим, что сейчас записано в пресете.
            self._loaded_rule = rule
            self._show_status(self._rule_words(rule) + " Ваши изменения ещё не сохранены.")
            return
        self._apply_rule(rule)

    def _on_rule_failed(self, _request_id: int, error: str) -> None:
        self._dirty = True
        self._show_status(f"Не удалось прочитать пресет: {error}")

    def _current_programs_text(self) -> str:
        """Текст поля программ: короткий список имён, читается только по нажатию «Сохранить в пресет»."""
        return self._programs_edit.toPlainText()

    def _on_save_clicked(self) -> None:
        if self._saving:
            return  # кнопку не выключаем: фокус на прокручиваемой странице уехал бы вниз
        mode = self._current_mode()
        programs = normalize_programs(self._current_programs_text())
        if mode != PRESET_RULE_OFF and not programs:
            self._show_status("Впишите хотя бы одну программу или выберите «Все программы».")
            return
        self._saving = True
        self._show_status("Сохраняю…")
        self._save_runtime.start_qthread_worker(
            worker_factory=lambda request_id: self._create_save_worker_fn(
                request_id, self.launch_method, mode=mode, programs=programs, parent=self
            ),
            on_loaded=self._on_rule_saved,
            on_failed=self._on_rule_save_failed,
            loaded_signal_name="done",
        )

    def _on_rule_saved(self, _request_id: int, rule) -> None:
        self._saving = False
        self._apply_rule(rule)
        InfoBar.success("Программы", "Правило записано в пресет. Перезапустите Zapret, если он запущен.", parent=self.window())

    def _on_rule_save_failed(self, _request_id: int, error: str) -> None:
        self._saving = False
        self._show_status(f"Не сохранено: {error}")

    # --- пресет сменился или изменён -------------------------------------------------------------

    def bind_ui_state_store(self, store) -> None:
        unsubscribe = self.__dict__.get("_ui_state_unsubscribe")
        if callable(unsubscribe):
            try:
                unsubscribe()
            except Exception:
                hidden_error()
        self._ui_state_store = store
        self._ui_state_unsubscribe = None
        if store is None:
            return
        self._ui_state_unsubscribe = store.subscribe(
            self._on_ui_state_changed,
            fields={"active_preset_revision", "preset_content_revision"},
            emit_initial=False,
        )

    def _on_ui_state_changed(self, _state, changed: frozenset[str]) -> None:
        if self._cleanup_in_progress or self._saving:
            return
        self._dirty = True
        if self.isVisible():
            self._reload_rule()

    # --- навигация -------------------------------------------------------------------------------

    def _rebuild_breadcrumb(self) -> None:
        self._breadcrumb.blockSignals(True)
        try:
            path = (
                tr_catalog(self.control_key, language=self._ui_language, default="Управление"),
                tr_catalog(self.profiles_key, language=self._ui_language, default=self.profiles_default),
                "Программы",
            )
            self._breadcrumb.clear()
            self._breadcrumb.addItem("control", path[0])
            self._breadcrumb.addItem("profiles", path[1])
            self._breadcrumb.addItem("programs", path[2])
            set_breadcrumb_accessibility(self._breadcrumb, path)
        finally:
            self._breadcrumb.blockSignals(False)

    def _on_breadcrumb_item_changed(self, key: str) -> None:
        self._rebuild_breadcrumb()
        if key == "control":
            self._open_root()
        elif key == "profiles":
            self._open_profiles()

    def set_ui_language(self, language: str) -> None:
        super().set_ui_language(language)
        self._rebuild_breadcrumb()

    def cleanup(self) -> None:
        self._cleanup_in_progress = True
        unsubscribe = self.__dict__.get("_ui_state_unsubscribe")
        if callable(unsubscribe):
            try:
                unsubscribe()
            except Exception:
                hidden_error()
        self._ui_state_unsubscribe = None
        for runtime, prefix in ((self._load_runtime, "Program rule load worker"), (self._save_runtime, "Program rule save worker")):
            runtime.stop(blocking=False, warning_prefix=prefix)
            runtime.cancel()
        try:
            super().cleanup()
        except Exception:
            hidden_error()


class Zapret2PresetProgramsPage(PresetProgramsPageBase):
    launch_method = ZAPRET2_MODE


__all__ = ["PresetProgramsPageBase", "Zapret2PresetProgramsPage"]
