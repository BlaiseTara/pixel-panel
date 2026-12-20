"""Dialog for browsing the phone's storage and downloading selected files."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from . import adb, phone_files

PATH_ROLE = Qt.UserRole
DIR_ROLE = Qt.UserRole + 1


class _FileList(QListWidget):
    enter_pressed = Signal()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            event.accept()
            self.enter_pressed.emit()
            return
        super().keyPressEvent(event)


class PhoneFileDialog(QDialog):
    """Modal file browser for a connected phone.

    On accept, ``selected_files`` holds the chosen remote paths and
    ``destination`` holds the local folder to copy them into.
    """

    def __init__(
        self,
        serial: str,
        start_path: str = "/sdcard/Download",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.serial = serial
        self.current_path = phone_files.normalize_remote_path(start_path)
        self.selected_files: list[str] = []
        self.destination: Path | None = None

        self.setWindowTitle("Phone files")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.resize(640, 480)

        self.places = QComboBox(self)
        for label, path in phone_files.PLACES:
            self.places.addItem(label, path)
        self.places.textActivated.connect(self._place_text_chosen)

        self.up_button = QPushButton("Up", self)
        self.up_button.setEnabled(False)
        self.up_button.clicked.connect(self._go_up)
        self.refresh_button = QPushButton("Refresh", self)
        self.refresh_button.clicked.connect(lambda: self.navigate(self.current_path))

        places_row = QHBoxLayout()
        places_row.addWidget(QLabel("Places:", self))
        places_row.addWidget(self.places, 1)
        places_row.addWidget(self.up_button)
        places_row.addWidget(self.refresh_button)

        self.path_edit = QLineEdit(self)
        self.path_edit.returnPressed.connect(self._go_entered)
        self.go_button = QPushButton("Go", self)
        self.go_button.clicked.connect(self._go_entered)
        path_row = QHBoxLayout()
        path_row.addWidget(QLabel("Folder:", self))
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(self.go_button)

        self.list_widget = _FileList(self)
        self.list_widget.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list_widget.setAlternatingRowColors(True)
        self.list_widget.itemSelectionChanged.connect(self._update_download_button)
        self.list_widget.itemDoubleClicked.connect(
            lambda item, _column: self._activate_item(item)
        )
        self.list_widget.enter_pressed.connect(self._activate_current)

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)
        self.download_button = QPushButton("Download…", self)
        self.download_button.setEnabled(False)
        self.download_button.setAutoDefault(False)
        self.download_button.setDefault(False)
        self.download_button.clicked.connect(self._choose_destination)
        self.cancel_button = QPushButton("Cancel", self)
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.reject)

        button_row = QHBoxLayout()
        button_row.addWidget(self.status_label, 1)
        button_row.addWidget(self.download_button)
        button_row.addWidget(self.cancel_button)

        layout = QVBoxLayout(self)
        layout.addLayout(places_row)
        layout.addLayout(path_row)
        layout.addWidget(self.list_widget, 1)
        layout.addLayout(button_row)

        self.path_edit.setText(self.current_path)
        self.navigate(self.current_path)

    # -- navigation ----------------------------------------------------

    def navigate(self, path: str) -> None:
        target = phone_files.normalize_remote_path(path)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            entries = phone_files.list_directory(self.serial, target)
        except (adb.AdbError, OSError) as exc:
            self.path_edit.setText(self.current_path)
            self.status_label.setText(f"Could not open {target}: {exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()

        self.current_path = target
        self.path_edit.setText(target)
        self.setWindowTitle(f"Phone files — {target}")
        self._sync_places()

        self.list_widget.clear()
        style = self.style()
        for entry in entries:
            remote = phone_files.join_remote(target, entry.name)
            icon = style.standardIcon(
                QStyle.SP_DirIcon if entry.is_dir else QStyle.SP_FileIcon
            )
            item = QListWidgetItem(icon, entry.name + ("/" if entry.is_dir else ""))
            item.setData(PATH_ROLE, remote)
            item.setData(DIR_ROLE, entry.is_dir)
            item.setToolTip(remote)
            self.list_widget.addItem(item)

        self.up_button.setEnabled(target != "/")
        if entries:
            self.status_label.setText(f"{len(entries)} item(s) in {target}")
        else:
            self.status_label.setText(f"{target} is empty")
        self._update_download_button()

    def _sync_places(self) -> None:
        for index in range(self.places.count()):
            if self.places.itemData(index) == self.current_path:
                self.places.setCurrentIndex(index)
                return
        self.places.setCurrentIndex(-1)

    def _place_text_chosen(self, text: str) -> None:
        index = self.places.findText(text)
        if index >= 0:
            self._place_chosen(index)

    def _place_chosen(self, index: int) -> None:
        if index < 0:
            return
        path = self.places.itemData(index)
        if path:
            self.navigate(str(path))

    def _go_up(self) -> None:
        if self.current_path != "/":
            self.navigate(phone_files.parent_remote(self.current_path))

    def _go_entered(self) -> None:
        text = self.path_edit.text().strip()
        if text:
            self.navigate(text)
        else:
            self.path_edit.setText(self.current_path)

    def _activate_current(self) -> None:
        item = self.list_widget.currentItem()
        if item is not None:
            self._activate_item(item)

    def _activate_item(self, item: QListWidgetItem) -> None:
        if item.data(DIR_ROLE):
            self.navigate(str(item.data(PATH_ROLE)))
        else:
            self._choose_destination()

    # -- selection / download -----------------------------------------

    def _selected_file_paths(self) -> list[str]:
        items = sorted(self.list_widget.selectedItems(), key=self.list_widget.row)
        return [
            str(item.data(PATH_ROLE))
            for item in items
            if not item.data(DIR_ROLE)
        ]

    def _update_download_button(self) -> None:
        self.download_button.setEnabled(bool(self._selected_file_paths()))

    def _choose_destination(self) -> None:
        files = self._selected_file_paths()
        if not files:
            return
        default = Path.home() / "Downloads"
        if not default.is_dir():
            default = Path.home()
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Choose a folder for the downloaded file(s)",
            str(default),
        )
        if not chosen:
            return
        destination = Path(chosen)
        if not destination.is_dir():
            return
        self.selected_files = files
        self.destination = destination
        self.accept()
