from __future__ import annotations

import difflib
from typing import Callable

from PyQt6.QtCore import QEvent, QObject, QTimer
from PyQt6.QtGui import QTextCursor

from ui.accessibility import set_control_accessibility, set_state_text
from ui.code_editor.editor import CodeEditor, build_cursor_status_text
from ui.code_editor.find_bar import FindReplaceBar
from ui.code_editor.find_controller import FindController
from ui.code_editor.syntax import PresetSyntaxHighlighter
from ui.fluent_widgets import set_tooltip
from utils.hidden_errors import hidden_error


def map_line_after_rewrite(old_text: str, new_text: str, line: int) -> int:
    """Номер строки в new_text, на которую попадает строка ``line`` из old_text.

    Нужен, чтобы курсор остался на той же строке пресета, когда сохранение
    вставило строки выше (например, обязательный блок --lua-init).
    """
    old_lines = str(old_text or "").split("\n")
    new_lines = str(new_text or "").split("\n")
    last_line = max(len(new_lines) - 1, 0)
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    for tag, old_start, old_end, new_start, _new_end in matcher.get_opcodes():
        if old_start <= line < old_end:
            if tag == "equal":
                return min(new_start + (line - old_start), last_line)
            return min(new_start, last_line)
    return last_line


class RawPresetTextEditor(QObject):
    """Текстовый редактор preset-а: поиск, кэш текста и автосохранение."""

    def __init__(
        self,
        parent,
        *,
        request_save: Callable[..., bool],
        set_footer: Callable[[str], None],
        cleanup_in_progress: Callable[[], bool],
        set_cursor_status: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(None)
        self._request_save = request_save
        self._set_footer = set_footer
        self._cleanup_in_progress = cleanup_in_progress
        self._set_cursor_status = set_cursor_status
        self.text_snapshot: str | None = None
        self.content_loaded_once = False
        self.content_dirty = True
        self.content_publish_pending = False
        self.cache_update_suspended = False
        self.show_scheduled = False

        self.find_bar = FindReplaceBar(parent)
        self.search_input = self.find_bar.search_input
        set_tooltip(self.search_input, "Найти строку в тексте открытого пресета (Ctrl+F).")
        search_input_name = "Поиск по тексту пресета"
        set_control_accessibility(
            self.search_input,
            name=search_input_name,
            description=(
                "Введите текст, чтобы найти строку внутри открытого пресета. "
                "Enter ищет дальше, Shift+Enter ищет назад, F3 повторяет поиск. "
                "После ввода перейдите к тексту пресета клавишей Tab или нажмите Стрелка вниз."
            ),
        )
        set_state_text(self.search_input, search_input_name)

        self.editor = CodeEditor(
            parent,
            highlighter_factory=lambda document: PresetSyntaxHighlighter(document),
        )
        editor_name = "Текст открытого пресета"
        set_control_accessibility(
            self.editor,
            name=editor_name,
            description=(
                "Здесь можно читать и редактировать содержимое открытого пресета. "
                "Ctrl+F — поиск, Ctrl+H — замена, Ctrl+G — переход к строке, "
                "Ctrl+D — дублировать строку, Ctrl+/ — комментарий, "
                "Alt со стрелками — перенос строки, Ctrl с колесом мыши — масштаб."
            ),
        )
        set_state_text(self.editor, editor_name)
        # contentEdited, а не textChanged: перекраска синтаксиса при смене темы
        # тоже эмитит textChanged, и пресет ложно становился «изменённым».
        self.editor.contentEdited.connect(self.on_text_changed)
        self.editor.cursorStatusChanged.connect(self.on_cursor_status_changed)
        self.editor.installEventFilter(self)
        try:
            self.editor.viewport().installEventFilter(self)
        except Exception:
            hidden_error()

        self.find_controller = FindController(self.editor, self.find_bar, parent=self)
        # Как и в остальных редакторах программы, строка поиска не занимает
        # место постоянно: её открывает Ctrl+F (или Ctrl+H) и закрывает Esc.
        self.find_bar.setVisible(False)

        self.save_timer = QTimer(parent)
        self.save_timer.setSingleShot(True)
        self.save_timer.timeout.connect(lambda: self.request_save(publish_content_changed=False))
        self.commit_timer = QTimer(parent)
        self.commit_timer.setSingleShot(True)
        self.commit_timer.timeout.connect(self.commit_pending_content_change)
        self.setParent(parent)

    def open_find_panel(self) -> None:
        """Показывает строку поиска и ставит в неё курсор (то же, что Ctrl+F в тексте)."""
        self.find_controller.open_panel()

    def install_application_event_filter(self, app) -> bool:
        if app is None:
            return False
        app.installEventFilter(self)
        return True

    def remove_application_event_filter(self, app) -> None:
        if app is None:
            return
        try:
            app.removeEventFilter(self)
        except Exception:
            hidden_error()

    def request_save(self, *, publish_content_changed: bool = False) -> bool:
        return bool(self._request_save(publish_content_changed=bool(publish_content_changed)))

    def reset_for_new_file(self) -> None:
        self.text_snapshot = None
        self.content_dirty = True
        self.content_publish_pending = False

    def apply_loaded_text(self, text: str) -> bool:
        value = str(text or "")
        if self.current_text() == value:
            return False
        self.cache_update_suspended = True
        try:
            self.editor.setPlainText(value)
        finally:
            self.cache_update_suspended = False
        self.text_snapshot = value
        return True

    def show_saved_text(self, requested_text: str, saved_text: str) -> bool:
        """Показывает текст файла после сохранения, если сохранение его изменило.

        Сохранение нормализует пресет (presets.preset_contract): например,
        дописывает обязательный блок --lua-init. Редактор должен показывать то,
        что реально лежит в файле. Текст не трогается, если пользователь уже
        печатает дальше (в редакторе не тот текст, что ушёл на сохранение, или
        запланировано новое сохранение), а разница только в переводе строки в
        конце файла не стоит перерисовки документа.
        """
        requested = str(requested_text or "")
        saved = str(saved_text or "")
        if requested.rstrip("\n") == saved.rstrip("\n"):
            return False
        if self.current_text() != requested:
            return False
        try:
            if self.save_timer.isActive() or self.commit_timer.isActive():
                return False
        except Exception:
            hidden_error()

        cursor = self.editor.textCursor()
        line = cursor.blockNumber()
        column = cursor.positionInBlock()
        scroll_bar = self.editor.verticalScrollBar()
        scroll_value = scroll_bar.value()
        new_line = map_line_after_rewrite(requested, saved, line)

        self.apply_loaded_text(saved)

        block = self.editor.document().findBlockByNumber(new_line)
        if block.isValid():
            restored = QTextCursor(block)
            restored.movePosition(
                QTextCursor.MoveOperation.Right,
                QTextCursor.MoveMode.MoveAnchor,
                min(column, max(block.length() - 1, 0)),
            )
            self.editor.setTextCursor(restored)
        scroll_bar.setValue(scroll_value + (new_line - line))
        return True

    def apply_external_text_update(self, text: str) -> bool:
        if self.has_local_unpublished_changes():
            self.report_external_update_skipped()
            return False
        self.apply_loaded_text(text)
        self.content_loaded_once = True
        self.content_dirty = False
        return True

    def report_external_update_skipped(self) -> None:
        self.content_dirty = True
        self._set_footer("Файл изменился снаружи. Ваши правки не перезаписаны.")

    def has_local_unpublished_changes(self) -> bool:
        if self.content_publish_pending:
            return True
        try:
            if self.save_timer.isActive() or self.commit_timer.isActive():
                return True
        except Exception:
            hidden_error()
        return False

    def resolve_save_text(self, source_text) -> str:
        if source_text is not None:
            return str(source_text or "")
        return self.current_text()

    def current_text(self) -> str:
        """Текущий текст редактора пресета.

        Документ QPlainTextEdit — единственный источник правды; кэш — только
        мемоизация с инвалидацией по textChanged. Инкрементального патчинга по
        contentsChange здесь быть не должно: Qt учитывает финальный разделитель
        блока в charsAdded/charsRemoved, и позиционная математика молча теряла
        вставленный из буфера текст."""
        cached = self.text_snapshot
        if cached is not None:
            return str(cached or "")
        try:
            text = str(self.editor.toPlainText() or "")
        except Exception:
            hidden_error()
            return ""
        self.text_snapshot = text
        return text

    def search_text(self, text: str) -> bool:
        """Поиск по вводу в поле: переход к первому совпадению от начала."""
        query = str(text or "")
        if query != str(self.search_input.text() or ""):
            self.search_input.setText(query)
            return bool(self.find_controller.result.count)
        return bool(self.find_controller.search_text(query))

    def find_next(self, *, reverse: bool = False) -> bool:
        return bool(self.find_controller.find_next(reverse=bool(reverse)))

    def on_cursor_status_changed(self, status) -> None:
        callback = self._set_cursor_status
        if callback is None:
            return
        try:
            callback(build_cursor_status_text(status))
        except Exception:
            hidden_error()

    def on_text_changed(self) -> None:
        # Правка инвалидирует мемо: текст перечитывается из документа целиком
        # при следующем обращении (current_text).
        self.text_snapshot = None
        if self.cache_update_suspended:
            return
        if self._cleanup_in_progress():
            return
        self.content_dirty = True
        self.content_publish_pending = True
        self.save_timer.stop()
        self.commit_timer.stop()
        self.save_timer.start(900)
        self._set_footer("Изменения...")

    def commit_pending_content_change(self) -> None:
        if self._cleanup_in_progress() or not self.content_publish_pending:
            return
        if self.save_timer.isActive():
            self.save_timer.stop()
        self.request_save(publish_content_changed=True)

    def schedule_pending_content_commit(self) -> None:
        if self._cleanup_in_progress() or not self.content_publish_pending:
            return
        self.commit_timer.start(0)

    def hide_for_next_switch(self) -> None:
        try:
            self.editor.setVisible(False)
        except Exception:
            hidden_error()
        self.show_scheduled = False

    def schedule_show_after_page_switch(self) -> None:
        if self._cleanup_in_progress() or self.show_scheduled:
            return
        self.show_scheduled = True
        try:
            QTimer.singleShot(0, self.show_after_page_switch)
        except Exception:
            hidden_error()
            self.show_after_page_switch()

    def show_after_page_switch(self) -> None:
        self.show_scheduled = False
        if self._cleanup_in_progress():
            return
        try:
            self.editor.setVisible(True)
        except Exception:
            hidden_error()

    def is_editor_object(self, obj) -> bool:
        if obj is None:
            return False
        current = obj
        while current is not None:
            if current is self.editor:
                return True
            try:
                current = current.parent()
            except Exception:
                hidden_error()
                return False
        return False

    def eventFilter(self, obj, event):  # noqa: N802
        return self.handle_event(obj, event)

    def handle_event(self, obj, event) -> bool:
        # Клавиши поля поиска (Enter/Shift+Enter/Стрелка вниз/F3/Esc) обрабатывает
        # сама панель FindReplaceBar — здесь остаётся только коммит правок.
        event_type = event.type()
        if event_type in {QEvent.Type.FocusOut, QEvent.Type.Leave} and self.is_editor_object(obj):
            self.schedule_pending_content_commit()
        elif (
            event_type == QEvent.Type.MouseButtonPress
            and self.content_publish_pending
            and not self.is_editor_object(obj)
        ):
            self.schedule_pending_content_commit()
        return False

    def cleanup(self, app=None) -> None:
        try:
            self.commit_pending_content_change()
        except Exception:
            hidden_error()
        try:
            self.find_controller.cleanup()
        except Exception:
            hidden_error()
        try:
            self.editor.removeEventFilter(self)
        except Exception:
            hidden_error()
        try:
            self.editor.viewport().removeEventFilter(self)
        except Exception:
            hidden_error()
        self.save_timer.stop()
        self.commit_timer.stop()
        self.show_scheduled = False
        self.remove_application_event_filter(app)
