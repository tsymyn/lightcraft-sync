import json
import os
from pathlib import Path
import sys
import time
import uuid

from PySide6.QtCore import Qt, QThread, Signal, QStandardPaths, QUrl, QTimer
from PySide6.QtGui import QDesktopServices, QColor
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QLabel, QPushButton, QVBoxLayout,
    QHBoxLayout, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QFileDialog,
    QLineEdit, QMessageBox, QDialog, QProgressBar, QFrame, QCheckBox)
from sync_core import Sync, History
from session import Session

APP = "LightCraft Sync"
BLOCK = {"Conflict", "Review", "Missing", "Blocked", "Local edits"}


def editor(cli):
    for name in (["LightCraft.exe", "lightcraft.exe"] if os.name == "nt" else ["LightCraft", "lightcraft"]):
        p = cli.parent / name
        if p.is_file():
            return p
    raise ValueError("Select the CLI beside the installed LightCraft executable.")


def find_cli():
    if sys.platform == "darwin":
        return "/Applications/LightCraft.app/Contents/MacOS/lightcraft-cli"
    roots = [Path(os.environ.get("ProgramFiles", "C:/Program Files"))]
    if os.environ.get("LOCALAPPDATA"):
        roots.insert(0, Path(os.environ["LOCALAPPDATA"]) / "Programs")
    for directory in roots:
        for parent in (directory / "ArtCraft", directory):
            candidate = parent / "LightCraft" / "lightcraft-cli.exe"
            if candidate.is_file():
                return str(candidate)
    return ""


class Work(QThread):
    progress = Signal(str)
    warning = Signal(str)
    result = Signal(str, bool)

    def __init__(self, engine, mode, selected):
        super().__init__()
        self.e, self.mode, self.selected = engine, mode, selected

    def run(self):
        session = Session(self.e, self.warning.emit)
        try:
            if self.mode == "scan":
                self.e.scan(self.progress.emit)
                msg = "Scan complete • No changes to your catalog"
            else:
                self.progress.emit("Checking shared sessions…")
                session.claim()
                if self.mode == "review":
                    self.e.apply([self.selected], reviewed=True)
                    self.e.scan(self.progress.emit)
                    msg = "Selected XMP loaded and verified"
                else:
                    exe = editor(self.e.cli)
                    rows = self.e.scan(self.progress.emit)
                    pending = [r for r in rows if r.status == "Incoming"]
                    blocked = [r for r in rows if r.status in BLOCK]
                    if self.mode != "open" and blocked:
                        msg = "Launch paused • Review the flagged photos first"
                    else:
                        if self.mode != "open" and pending:
                            self.progress.emit(f"Applying {len(pending)} verified incoming edits…")
                            time.sleep(2)
                            session.check()
                            self.e.apply(pending)
                            rows = self.e.scan(self.progress.emit)
                            if any(r.status not in {"No XMP", "Matched"} for r in rows):
                                raise RuntimeError("New changes detected. Scan again before launching.")
                        self.progress.emit("Waiting for stable sidecars…")
                        time.sleep(2)
                        self.e.verify_launch()
                        session.edit(exe, self.progress.emit)
                        self.e.scan(self.progress.emit)
                        msg = "LightCraft closed • History updated"
            self.result.emit(msg, False)
        except Exception as e:
            self.result.emit(str(e), True)
        finally:
            try:
                session.close()
            except Exception as e:
                self.warning.emit(f"Session marker could not be removed: {e}")


def button(text, action, primary=False):
    b = QPushButton(text)
    b.setProperty("primary", primary)
    b.clicked.connect(action)
    return b


def horizontal(layout):
    row = QHBoxLayout()
    row.setSpacing(10)
    layout.addLayout(row)
    return row


def grid(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(36)
    table.setShowGrid(False)
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    table.horizontalHeader().setSectionResizeMode(len(headers)-1, QHeaderView.Stretch)
    return table


class Window(QMainWindow):
    def __init__(self, home):
        super().__init__()
        self.home = home
        home.mkdir(parents=True, exist_ok=True)
        self.config = home / "settings.json"
        cfg = json.loads(self.config.read_text()) if self.config.exists() else {}
        self.device = cfg.get("device", "Studio-" + uuid.uuid4().hex[:6])
        self.work = self.engine = None
        self.rows = []
        self.setWindowTitle(APP)
        self.resize(990, 705)
        page = QWidget()
        self.setCentralWidget(page)
        stack = QVBoxLayout(page)
        stack.setContentsMargins(26, 24, 26, 22)
        stack.setSpacing(14)
        top = horizontal(stack)
        title = QLabel(APP)
        title.setObjectName("title")
        top.addWidget(title)
        top.addStretch()
        top.addWidget(QLabel("THIS DEVICE   " + self.device))
        top.addWidget(button("Version history", self.history))
        form = QFrame()
        form.setObjectName("panel")
        stack.addWidget(form)
        fields = QVBoxLayout(form)
        fields.setContentsMargins(16,14,16,14)
        self.inputs = {}
        self.controls = []
        for key, name, default in [("library","Local library",""),("root","Shared photos",""),("cli","LightCraft CLI",find_cli())]:
            row = horizontal(fields)
            text = QLabel(name)
            text.setFixedWidth(112)
            row.addWidget(text)
            box = QLineEdit(cfg.get(key, default))
            box.setPlaceholderText("Choose an existing folder…" if key != "cli" else "Select lightcraft-cli.exe")
            self.inputs[key] = box
            box.textChanged.connect(self.reset)
            row.addWidget(box)
            browse = button("Browse…", lambda _, k=key: self.browse(k))
            row.addWidget(browse)
            self.controls.extend([box, browse])
        actions = horizontal(stack)
        self.scan = button("Scan only", lambda: self.start("scan"))
        self.launch = button("Sync && launch", lambda: self.start("launch"), True)
        self.manual = button("Open without sync", self.open_manual)
        self.auto = QCheckBox("Sync on companion startup")
        self.auto.setChecked(cfg.get("auto", False))
        self.auto.clicked.connect(self.save)
        actions.addWidget(self.auto)
        actions.addStretch()
        for b in (self.scan,self.manual,self.launch):
            actions.addWidget(b)
            self.controls.append(b)
        self.controls.append(self.auto)
        self.status = QLabel("Choose a local catalog and the folder shared across computers.")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        stack.addWidget(self.status)
        self.busy = QProgressBar()
        self.busy.setRange(0,0)
        self.busy.setFixedHeight(4)
        self.busy.hide()
        stack.addWidget(self.busy)
        self.note = QLabel("Start here with LightCraft closed. Each computer needs its own local library.")
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        stack.addWidget(self.note)
        self.table = grid(["Status", "Photo", "Catalog → sidecar"])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Interactive)
        self.table.setColumnWidth(1, 285)
        self.table.currentCellChanged.connect(self.selection)
        stack.addWidget(self.table,1)
        bottom = horizontal(stack)
        self.summary = QLabel("No scan yet")
        bottom.addWidget(self.summary)
        bottom.addStretch()
        bottom.addWidget(button("Local backups", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.home)))))
        self.apply = button("Read selected XMP", self.read_selected)
        bottom.addWidget(self.apply)
        self.selection()
        if self.auto.isChecked():
            QTimer.singleShot(600, lambda: self.start("launch"))

    def save(self):
        values = {k:v.text().strip() for k,v in self.inputs.items()}
        tmp = self.config.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(values, device=self.device, auto=self.auto.isChecked())))
        tmp.replace(self.config)
        return values

    def browse(self, key):
        if key == "cli":
            path = QFileDialog.getOpenFileName(self, "Locate LightCraft CLI")[0]
        else:
            path = QFileDialog.getExistingDirectory(self, "Select " + key)
        if path:
            self.inputs[key].setText(path)
            self.save()

    def reset(self):
        self.engine = None
        self.rows = []
        self.table.setRowCount(0)
        self.summary.setText("Scan required")
        self.selection()

    def selection(self):
        i = self.table.currentRow()
        self.apply.setEnabled(not self.work and self.engine is not None and self.engine.token is not None
                              and 0 <= i < len(self.rows) and self.rows[i].status in
                              {"Conflict", "Review", "Incoming", "Local edits"})

    def start(self, mode):
        if self.work:
            return
        selected = None
        try:
            values = self.save()
            if not all(values.values()):
                raise ValueError("Choose all three paths first.")
            if Path(values["cli"]).name.lower() not in {"lightcraft-cli", "lightcraft-cli.exe"}:
                raise ValueError("Choose the installed lightcraft-cli executable.")
            if mode == "review":
                selected = self.rows[self.table.currentRow()]
            else:
                self.reset()
                self.engine = Sync(**values, home=self.home, device=self.device)
        except Exception as e:
            self.alert(str(e))
            return
        self.peer_alert = None
        self.work = Work(self.engine, mode, selected)
        self.work.progress.connect(self.status.setText)
        self.work.warning.connect(self.alert)
        self.work.result.connect(self.finish)
        self.work.finished.connect(self.ready)
        self.note.setStyleSheet("")
        self.note.setText("Keep this window open. Shared session warnings depend on cloud sync.")
        self.status.setText("Checking library…")
        self.busy.show()
        for c in self.controls:
            c.setEnabled(False)
        self.selection()
        self.work.start()

    def alert(self, msg):
        self.note.setText(msg)
        self.note.setStyleSheet("color:#ab4016;font-weight:600;")
        QApplication.alert(self)
        if self.work and self.work.isRunning():
            self.raise_()
            if msg.startswith("Session warning:") and not getattr(self,"peer_alert",None):
                self.peer_alert = QMessageBox(QMessageBox.Warning, "Check the other session", msg,
                                              QMessageBox.Ok, self)
                self.peer_alert.setTextFormat(Qt.PlainText)
                self.peer_alert.open()

    def finish(self, text, failed):
        self.status.setText("Sync paused" if failed else text)
        if failed:
            self.alert(text)
            self.engine.token = None
        elif not getattr(self.engine,"auto_write", False):
            self.note.setText("Auto-write is off. Save your edits to XMP in LightCraft before switching devices.")
        else:
            self.note.setText("Auto-write is on. Wait for cloud sync to finish before switching computers.")
        self.rows = sorted(self.engine.rows, key=lambda r:(r.status not in BLOCK, r.status!="Incoming",r.photo))
        self.table.setRowCount(len(self.rows))
        for i,r in enumerate(self.rows):
            for j,value in enumerate((r.status, r.photo, r.detail)):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                if j == 0:
                    item.setForeground(QColor("#af4817" if r.status in BLOCK else "#14695a"))
                self.table.setItem(i,j,item)
        self.summary.setText(f"{len(self.rows)} photos   •   {sum(r.status=='Incoming' for r in self.rows)} incoming   •   {sum(r.status in BLOCK for r in self.rows)} flagged")

    def ready(self):
        self.work = None
        self.busy.hide()
        for c in self.controls:
            c.setEnabled(True)
        self.selection()

    def read_selected(self):
        r = self.rows[self.table.currentRow()]
        if QMessageBox.question(self, "Use the sidecar?", f"{r.photo}\n{r.detail}\n\nReplace catalog metadata and develop settings with the full XMP? Local edits may be lost. A local checkpoint will be saved first.", defaultButton=QMessageBox.No) == QMessageBox.Yes:
            self.start("review")

    def open_manual(self):
        if QMessageBox.question(self, "Open without importing changes?", "The catalog may be older than the XMP. Auto-write or saving edits could overwrite external changes. Continue without reloading?", defaultButton=QMessageBox.No) == QMessageBox.Yes:
            self.start("open")

    def history(self):
        try:
            paths = [Path(self.inputs[k].text()).resolve(strict=True) for k in ("library","root")]
            store = History(self.home,*paths)
            entries = store.versions()
        except Exception as e:
            self.alert(str(e))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Local XMP history")
        dialog.resize(780,480)
        layout = QVBoxLayout(dialog)
        table = grid(["Observed locally", "Version", "Sidecar"])
        table.setRowCount(len(entries))
        for i,(path,stamp,h) in enumerate(entries):
            for j,v in enumerate((time.strftime("%Y-%m-%d %H:%M:%S",time.localtime(stamp)),h[:12],path)):
                table.setItem(i,j,QTableWidgetItem(v))
        layout.addWidget(table)
        def export():
            if table.currentRow()<0:
                return
            path,_,h = entries[table.currentRow()]
            target = QFileDialog.getSaveFileName(dialog,"Export a new copy", Path(path).stem+"-"+h[:8]+".xmp")[0]
            if target:
                try:
                    store.export(h, Path(target))
                except Exception as e:
                    QMessageBox.warning(dialog, "Export failed", str(e))
        layout.addWidget(button("Export selected version as a new file",export))
        dialog.exec()

    def closeEvent(self, event):
        if self.work:
            self.alert("Close LightCraft and wait for the session to finish before quitting Sync.")
            event.ignore()
        else:
            event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP)
    app.setStyle("Fusion")
    app.setStyleSheet("""
    QWidget {color:#183343; background:#f3f6f8; font-size:13px;}
    QLabel#title {font-size:25px; font-weight:700; letter-spacing:-0.5px;}
    QLabel#status {font-size:16px; font-weight:600;}
    QFrame#panel, QTableWidget {background:white; border:1px solid #d6dfe4; border-radius:10px;}
    QFrame#panel QLabel {background:white;}
    QLineEdit {border:1px solid #d4dde4; background:#fafcfd; padding:7px; border-radius:5px;}
    QPushButton {border:1px solid #cdd8df; background:white; border-radius:6px; padding:8px 13px; font-weight:500;}
    QPushButton:hover {background:#e1efef;}
    QPushButton[primary=true] {background:#116557;color:white;border-color:#116557;}
    QPushButton:disabled {background:#e7edf0;color:#72838c;}
    QTableWidget {alternate-background-color:#f7f9fa;selection-background-color:#c6e7e0;selection-color:#152f38;}
    QHeaderView::section {background:#e7edf0;border:none;padding:9px;font-weight:600;}
    QProgressBar::chunk {background:#148578;}
    """)
    home = Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation))
    if "--smoke" in sys.argv:
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        home = Path(tmp.name)
    window = Window(home)
    window.show()
    if "--smoke" in sys.argv:
        QTimer.singleShot(500,app.quit)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
