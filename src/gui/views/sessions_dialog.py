"""Saved sessions: newest first, with title, duration, speakers and word count; open folder / transcript."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from src.core.session import list_sessions


def _dur(s):
    if not s:
        return "—"
    s = int(s)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


class SessionsDialog(QDialog):
    def __init__(self, root: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Saved sessions")
        self.resize(900, 520)
        self.root = root
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 18)
        head = QLabel(str(root))
        head.setProperty("role", "help")
        v.addWidget(head)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Started", "Title", "Duration", "Speakers", "Words"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(self.open_folder)
        v.addWidget(self.table, 1)
        row = QHBoxLayout()
        for text, fn in (("Open folder", self.open_folder), ("Open transcript", self.open_transcript)):
            b = QPushButton(text)
            b.setProperty("kind", "outline")
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        v.addLayout(row)
        self.rows = list_sessions(root)
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            vals = [r["started"], r["title"] or "—", _dur(r["duration_s"]), ", ".join(filter(None, r["speakers"])) or "—",
                    "—" if r["words"] is None else str(r["words"])]
            for j, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if j in (2, 4):
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(i, j, it)
        if self.rows:
            self.table.selectRow(0)

    def _selected(self):
        i = self.table.currentRow()
        return Path(self.rows[i]["folder"]) if 0 <= i < len(self.rows) else None

    def open_folder(self):
        d = self._selected()
        if d:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    def open_transcript(self):
        d = self._selected()
        if not d:
            return
        for name in ("transcript/transcript_bilingual.txt", "transcript/transcript.json"):
            f = d / name
            if f.exists():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(f)))
                return
        tdir = d / "transcript"
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(tdir if tdir.exists() else d)))
