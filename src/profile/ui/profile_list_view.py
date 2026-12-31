from __future__ import annotations

import json

from PyQt6.QtCore import QPoint, Qt, pyqtSignal
from PyQt6.QtWidgets import QApplication
from qfluentwidgets import ListView

from .profile_list_model import ProfileListModel
from ui.accessibility import set_state_text
from ui.widgets.fluent_item_tooltip import FluentItemToolTipController
from ui.widgets.tile_layout import TILE_ROW_HEADER, TILE_ROW_ITEM, TILE_ROW_WIDE
from ui.widgets.tile_list_view import TileListViewMixin
from utils.hidden_errors import hidden_error


PROFILE_DROP_MARKER_PROPERTY = "profileDropMarker"
SCREEN_READER_LIST_NAME_PROPERTY = "screenReaderListName"


def set_current_index_if_changed(view, index) -> bool:
    try:
        if view.currentIndex() == index:
            return False
    except Exception:
        hidden_error()
    view.setCurrentIndex(index)
    return True


def profile_drop_marker_for_target(row: int, destination_kind: str) -> dict[str, object]:
    kind = str(destination_kind or "").strip()
    try:
        row_index = int(row)
    except Exception:
        hidden_error()
        row_index = -1
    if row_index < 0:
        return {"row": -1, "mode": ""}
    if kind == "folder":
        return {"row": row_index, "mode": "folder"}
    if kind == "profile":
        return {"row": row_index, "mode": "before"}
    if kind == "profile_after":
        return {"row": row_index, "mode": "after"}
    return {"row": -1, "mode": ""}


def profile_drop_target_for_position(
    row: int,
    destination_kind: str,
    *,
    y: int,
    row_top: int,
    row_height: int,
) -> dict[str, object]:
    kind = str(destination_kind or "").strip()
    try:
        row_index = int(row)
    except Exception:
        hidden_error()
        row_index = -1
    if row_index < 0:
        return {"marker": {"row": -1, "mode": ""}, "destination_kind": "end", "destination_row": -1}
    if kind == "folder":
        return {"marker": {"row": row_index, "mode": "folder"}, "destination_kind": "folder", "destination_row": row_index}
    if kind == "profile":
        try:
            lower_half = int(y) >= int(row_top) + max(1, int(row_height)) / 2
        except Exception:
            hidden_error()
            lower_half = False
        if lower_half:
            return {"marker": {"row": row_index, "mode": "after"}, "destination_kind": "profile_after", "destination_row": row_index}
        return {"marker": {"row": row_index, "mode": "before"}, "destination_kind": "profile", "destination_row": row_index}
    return {"marker": {"row": -1, "mode": ""}, "destination_kind": "end", "destination_row": -1}


def profile_canonical_drop_target_for_next_row(
    target: dict[str, object],
    *,
    next_row: int,
    next_kind: str,
) -> dict[str, object]:
    if str((target or {}).get("destination_kind") or "") != "profile_after":
        return dict(target or {})
    if str(next_kind or "").strip() != "profile":
        return dict(target or {})
    try:
        row_index = int(next_row)
    except Exception:
        hidden_error()
        row_index = -1
    if row_index < 0:
        return dict(target or {})
    return {"marker": {"row": row_index, "mode": "before"}, "destination_kind": "profile", "destination_row": row_index}


class ProfileListView(TileListViewMixin, ListView):
    profile_activated = pyqtSignal(str)
    profile_context_requested = pyqtSignal(str, QPoint)
    folder_context_requested = pyqtSignal(str, QPoint)
    folder_toggle_requested = pyqtSignal(str)
    profile_move_requested = pyqtSignal(str, str, str)
    profile_move_after_requested = pyqtSignal(str, str, str)
    profile_move_to_folder_requested = pyqtSignal(str, str)
    profile_move_to_end_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._drag_start_pos: QPoint | None = None
        self._drag_source: tuple[str, str] | None = None
        # Подсказка, которая едет за курсором, пока профиль тащат: что именно
        # меняет перетаскивание в этом списке. Пусто — подсказки нет.
        self._drag_hint_text = ""
        self._drag_hint: FluentItemToolTipController | None = None
        self.set_drop_marker(-1, "")

    def set_drag_hint_text(self, text: str) -> None:
        self._drag_hint_text = str(text or "").strip()
        if not self._drag_hint_text:
            self._hide_drag_hint()

    def _show_drag_hint(self, point: QPoint) -> None:
        if not self._drag_hint_text:
            return
        if self._drag_hint is None:
            self._drag_hint = FluentItemToolTipController(self.viewport())
        self._drag_hint.show_text(self._drag_hint_text, self.viewport().mapToGlobal(point))

    def _hide_drag_hint(self) -> None:
        if self._drag_hint is not None:
            self._drag_hint.hide()

    def tile_row_kind(self, index) -> str:
        # В режиме плиток (set_tile_layout_enabled) папка становится плиткой.
        kind = str(index.data(ProfileListModel.KindRole) or "")
        if kind == "folder":
            return TILE_ROW_HEADER
        if kind == "empty":
            return TILE_ROW_WIDE
        return TILE_ROW_ITEM

    def set_screen_reader_list_name(self, name: str) -> None:
        value = " ".join(str(name or "").strip().split())
        if value:
            self.setProperty(SCREEN_READER_LIST_NAME_PROPERTY, value)
        self._update_current_row_accessibility(self.currentIndex())

    def currentChanged(self, current, previous):  # noqa: N802
        super().currentChanged(current, previous)
        self._update_current_row_accessibility(current)

    def _update_current_row_accessibility(self, index) -> None:
        list_name = str(self.property(SCREEN_READER_LIST_NAME_PROPERTY) or "").strip()
        if not list_name:
            list_name = str(self.accessibleName() or "").strip()
        row_text = ""
        try:
            if index is not None and index.isValid():
                row_text = str(index.data(Qt.ItemDataRole.AccessibleTextRole) or "").strip()
        except Exception:
            hidden_error()
            row_text = ""
        if list_name and row_text:
            set_state_text(self, f"{list_name}: {row_text}")
        elif list_name:
            set_state_text(self, list_name)

    def set_drop_marker(self, row: int, destination_kind: str) -> None:
        marker = profile_drop_marker_for_target(row, destination_kind)
        self.set_drop_marker_payload(marker)

    def set_drop_marker_payload(self, marker: dict[str, object]) -> None:
        previous_marker = self.property(PROFILE_DROP_MARKER_PROPERTY)
        if previous_marker == marker:
            return
        self.setProperty(PROFILE_DROP_MARKER_PROPERTY, marker)
        self._update_drop_marker_rows(previous_marker, marker)

    def _update_drop_marker_rows(self, previous_marker, next_marker) -> None:
        model = self.model()
        if model is None:
            return
        updated_rows: set[int] = set()
        for marker in (previous_marker, next_marker):
            if not isinstance(marker, dict):
                continue
            try:
                row = int(marker.get("row", -1))
            except Exception:
                hidden_error()
                continue
            if row < 0 or row >= model.rowCount():
                continue
            if row in updated_rows:
                continue
            updated_rows.add(row)
            index = model.index(row, 0)
            if not index.isValid():
                continue
            rect = self.visualRect(index).adjusted(0, -4, 0, 4)
            if rect.isValid():
                self.viewport().update(rect)

    def _drop_target_at(self, point: QPoint) -> tuple[dict[str, object], str, str]:
        drop_index = self.tile_index_near(point)
        if not drop_index.isValid():
            return {"marker": {"row": -1, "mode": ""}, "destination_kind": "end", "destination_row": -1}, "", ""
        destination_kind = str(drop_index.data(ProfileListModel.KindRole) or "")
        rect = self.visualRect(drop_index)
        target = profile_drop_target_for_position(
            drop_index.row(),
            destination_kind,
            y=point.y(),
            row_top=rect.top(),
            row_height=rect.height(),
        )
        if target["destination_kind"] == "profile_after":
            model = self.model()
            next_row = drop_index.row() + 1
            next_index = model.index(next_row, 0) if model is not None and next_row < model.rowCount() else None
            if next_index is not None and next_index.isValid():
                target = profile_canonical_drop_target_for_next_row(
                    target,
                    next_row=next_row,
                    next_kind=str(next_index.data(ProfileListModel.KindRole) or ""),
                )
                drop_index = next_index if target["destination_kind"] == "profile" else drop_index
        if target["destination_kind"] in {"profile", "profile_after"}:
            return (
                target,
                str(drop_index.data(ProfileListModel.ProfileKeyRole) or ""),
                str(drop_index.data(ProfileListModel.GroupRole) or ""),
            )
        if target["destination_kind"] == "folder":
            group_key = str(drop_index.data(ProfileListModel.GroupRole) or "")
            return target, group_key, group_key
        return target, "", ""

    def wheelEvent(self, event):  # noqa: N802
        scrollbar = self.verticalScrollBar()
        if scrollbar is None:
            super().wheelEvent(event)
            return

        delta = event.angleDelta().y()
        at_top = scrollbar.value() <= scrollbar.minimum()
        at_bottom = scrollbar.value() >= scrollbar.maximum()
        if (delta > 0 and at_top) or (delta < 0 and at_bottom):
            event.accept()
            return

        super().wheelEvent(event)
        event.accept()

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            super().mouseMoveEvent(event)
            return

        if self._drag_source is not None:
            self._update_internal_drag(event.position().toPoint())
            event.accept()
            return

        if self._drag_start_pos is None:
            super().mouseMoveEvent(event)
            return
        if (event.position().toPoint() - self._drag_start_pos).manhattanLength() < QApplication.startDragDistance():
            super().mouseMoveEvent(event)
            return

        index = self.indexAt(self._drag_start_pos)
        if not index.isValid() or str(index.data(ProfileListModel.KindRole) or "") != "profile":
            super().mouseMoveEvent(event)
            return

        source_key = str(index.data(ProfileListModel.ProfileKeyRole) or "").strip()
        if not source_key:
            super().mouseMoveEvent(event)
            return

        # Внутреннее перемещение профиля не должно зависеть от системного OLE
        # drag-and-drop. В повышенном окне Windows OLE отключён для приёма
        # файлов из Проводника, поэтому перемещаем строки обычными событиями
        # мыши и отправляем уже готовые сигналы перемещения.
        self._drag_source = ("profile", source_key)
        self._drag_start_pos = None
        self._update_internal_drag(event.position().toPoint())
        event.accept()

    def mouseReleaseEvent(self, event):  # noqa: N802
        pos = event.position().toPoint()
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_pos = None
            if self._drag_source is not None:
                self._finish_internal_drag(pos)
                event.accept()
                return
        index = self.indexAt(pos)
        if event.button() == Qt.MouseButton.RightButton:
            if index.isValid() and str(index.data(ProfileListModel.KindRole) or "") == "folder":
                group_key = str(index.data(ProfileListModel.GroupRole) or "")
                if group_key:
                    set_current_index_if_changed(self, index)
                    self.folder_context_requested.emit(group_key, self.viewport().mapToGlobal(pos))
                    event.accept()
                    return
            if index.isValid() and str(index.data(ProfileListModel.KindRole) or "") == "profile":
                profile_key = str(index.data(ProfileListModel.ProfileKeyRole) or "")
                if profile_key:
                    set_current_index_if_changed(self, index)
                    self.profile_context_requested.emit(profile_key, self.viewport().mapToGlobal(pos))
                    event.accept()
                    return
        super().mouseReleaseEvent(event)

    def _update_internal_drag(self, point: QPoint) -> None:
        if not self.viewport().rect().contains(point):
            self.set_drop_marker(-1, "")
            self._hide_drag_hint()
            return
        target, _destination_id, _destination_group_key = self._drop_target_at(point)
        self.set_drop_marker_payload(dict(target.get("marker") or {}))
        self._show_drag_hint(point)

    def _finish_internal_drag(self, point: QPoint) -> bool:
        source = self._drag_source
        self._drag_source = None
        self.set_drop_marker(-1, "")
        self._hide_drag_hint()
        if source is None or not self.viewport().rect().contains(point):
            return False

        _source_kind, source_key = source
        target, destination_id, destination_group_key = self._drop_target_at(point)
        destination_kind = str(target.get("destination_kind") or "end")
        if destination_kind == "folder" and destination_id:
            self.profile_move_to_folder_requested.emit(source_key, destination_id)
            return True
        if destination_kind == "profile" and destination_id and destination_id != source_key:
            self.profile_move_requested.emit(source_key, destination_id, destination_group_key)
            return True
        if destination_kind == "profile_after" and destination_id and destination_id != source_key:
            self.profile_move_after_requested.emit(source_key, destination_id, destination_group_key)
            return True
        if destination_kind in {"profile", "profile_after"} and destination_id == source_key:
            return True

        self.profile_move_to_end_requested.emit(source_key)
        return True

    def keyPressEvent(self, event):  # noqa: N802
        if self._move_current_index_from_keyboard(event.key()):
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if self._activate_current_index_from_keyboard():
                event.accept()
                return
        if event.key() == Qt.Key.Key_Menu or (
            event.key() == Qt.Key.Key_F10 and event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            if self._emit_context_requested_for_current_index():
                event.accept()
                return
        super().keyPressEvent(event)

    def _move_current_index_from_keyboard(self, key: int) -> bool:
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            return self._move_current_index_to_neighbor_column(1 if key == Qt.Key.Key_Right else -1)
        if key not in (
            Qt.Key.Key_Down,
            Qt.Key.Key_Up,
            Qt.Key.Key_Home,
            Qt.Key.Key_End,
            Qt.Key.Key_PageDown,
            Qt.Key.Key_PageUp,
        ):
            return False
        model = self.model()
        if model is None:
            return False
        count = model.rowCount()
        if count <= 0:
            return False

        index = self.currentIndex()
        row = index.row() if index.isValid() else -1
        if key == Qt.Key.Key_Home or row < 0:
            row = 0
        elif key == Qt.Key.Key_End:
            row = count - 1
        elif key == Qt.Key.Key_Down:
            row = min(count - 1, row + 1)
        elif key == Qt.Key.Key_Up:
            row = max(0, row - 1)
        elif key == Qt.Key.Key_PageDown:
            row = min(count - 1, row + 10)
        else:
            row = max(0, row - 10)

        next_index = model.index(row, 0)
        if not next_index.isValid():
            return False
        set_current_index_if_changed(self, next_index)
        self.scrollTo(next_index)
        return True

    def _move_current_index_to_neighbor_column(self, direction: int) -> bool:
        # Стрелки влево и вправо в плитках переходят в соседний столбец.
        next_index = self.tile_neighbor_index(self.currentIndex(), direction)
        if not next_index.isValid():
            return False
        set_current_index_if_changed(self, next_index)
        self.scrollTo(next_index)
        return True

    def _activate_current_index_from_keyboard(self) -> bool:
        index = self.currentIndex()
        if not index.isValid():
            return False
        kind = str(index.data(ProfileListModel.KindRole) or "")
        if kind == "profile":
            profile_key = str(index.data(ProfileListModel.ProfileKeyRole) or "")
            if not profile_key:
                return False
            self.profile_activated.emit(profile_key)
            return True
        if kind == "folder":
            group_key = str(index.data(ProfileListModel.GroupRole) or "")
            if not group_key:
                return False
            self.folder_toggle_requested.emit(group_key)
            return True
        return False

    def _emit_context_requested_for_current_index(self) -> bool:
        index = self.currentIndex()
        if not index.isValid():
            return False
        kind = str(index.data(ProfileListModel.KindRole) or "")
        if kind not in {"profile", "folder"}:
            return False
        rect = self.visualRect(index)
        if rect.isValid():
            point = rect.center()
        else:
            point = QPoint(0, 0)
        global_point = self.viewport().mapToGlobal(point)
        if kind == "profile":
            profile_key = str(index.data(ProfileListModel.ProfileKeyRole) or "")
            if not profile_key:
                return False
            self.profile_context_requested.emit(profile_key, global_point)
            return True
        group_key = str(index.data(ProfileListModel.GroupRole) or "")
        if not group_key:
            return False
        self.folder_context_requested.emit(group_key, global_point)
        return True

    def dragEnterEvent(self, event):  # noqa: N802
        if event.mimeData().hasFormat(ProfileListModel.MIME_TYPE):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event):  # noqa: N802
        if event.mimeData().hasFormat(ProfileListModel.MIME_TYPE):
            target, _destination_id, _destination_group_key = self._drop_target_at(event.position().toPoint())
            self.set_drop_marker_payload(dict(target.get("marker") or {}))
            self._show_drag_hint(event.position().toPoint())
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dragLeaveEvent(self, event):  # noqa: N802
        self.set_drop_marker(-1, "")
        self._hide_drag_hint()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):  # noqa: N802
        self._hide_drag_hint()
        if not event.mimeData().hasFormat(ProfileListModel.MIME_TYPE):
            self.set_drop_marker(-1, "")
            super().dropEvent(event)
            return
        source_key = _profile_key_from_mime(event.mimeData())
        if not source_key:
            self.set_drop_marker(-1, "")
            event.ignore()
            return

        target, destination_id, destination_group_key = self._drop_target_at(event.position().toPoint())
        destination_kind = str(target.get("destination_kind") or "")
        if destination_kind == "folder" and destination_id:
            self.profile_move_to_folder_requested.emit(source_key, destination_id)
            self.set_drop_marker(-1, "")
            event.acceptProposedAction()
            return
        if destination_kind == "profile" and destination_id and destination_id != source_key:
            self.profile_move_requested.emit(source_key, destination_id, destination_group_key)
            self.set_drop_marker(-1, "")
            event.acceptProposedAction()
            return
        if destination_kind == "profile_after" and destination_id and destination_id != source_key:
            self.profile_move_after_requested.emit(source_key, destination_id, destination_group_key)
            self.set_drop_marker(-1, "")
            event.acceptProposedAction()
            return
        if destination_kind in {"profile", "profile_after"} and destination_id == source_key:
            self.set_drop_marker(-1, "")
            event.acceptProposedAction()
            return

        self.profile_move_to_end_requested.emit(source_key)
        self.set_drop_marker(-1, "")
        event.acceptProposedAction()


def _profile_key_from_mime(mime) -> str:
    try:
        payload = json.loads(bytes(mime.data(ProfileListModel.MIME_TYPE)).decode("utf-8"))
    except Exception:
        hidden_error()
        return ""
    return str(payload.get("profile_key") or "").strip()


__all__ = [
    "PROFILE_DROP_MARKER_PROPERTY",
    "ProfileListView",
    "profile_canonical_drop_target_for_next_row",
    "profile_drop_marker_for_target",
    "profile_drop_target_for_position",
]
