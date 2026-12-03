"""嵌入主界面的红外录制回放页组件（支持逐帧回放、倍速、双语与立体卡片布局）。"""

import json
import os
import sys
import time
from pathlib import Path
from PyQt5 import QtCore as C, QtGui as G, QtWidgets as W

from renderer import draw_skeleton_overlay

REPO = Path(__file__).resolve().parents[2]
PYTHON_DIR = REPO / "station" / "python"
SERVICE_DIR = REPO / "station" / "python" / "service"
for _p in (PYTHON_DIR, SERVICE_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


def _format_duration(ms):
    sec = max(0.0, float(ms) / 1000.0)
    m = int(sec // 60)
    s = sec - m * 60
    return f"{m:02d}:{s:04.1f}"


def _format_size(num_bytes):
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.1f} MB"
    return f"{max(1, round(num_bytes / 1024.0))} KB"


def _numpy_to_qimage(arr):
    if arr is None:
        return G.QImage()
    try:
        h, w = arr.shape[:2]
        if arr.ndim == 2:
            raw = arr.tobytes()
            return G.QImage(raw, w, h, w, G.QImage.Format_Grayscale8).copy()
        if arr.ndim == 3 and arr.shape[2] >= 3:
            rgb = arr[:, :, :3].copy()
            return G.QImage(rgb.data, w, h, w * 3, G.QImage.Format_RGB888).copy()
    except Exception:
        pass
    return G.QImage()


class ReplayPageWidget(W.QWidget):
    """在主界面回放页签内列出录制会话并支持逐帧、倍速播放与叠加骨骼。"""

    def __init__(self, sessions_root_fn, parent=None):
        super().__init__(parent)
        self._sessions_root_fn = sessions_root_fn
        self._reader = None
        self._started = 0.0
        self._session_paths = []
        self._lang = "zh"
        self.setObjectName("subPage")

        root = W.QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        # 左侧会话列表立体卡片
        left_card = W.QFrame()
        left_card.setObjectName("glassCard")
        left_card.setFixedWidth(322)
        left = W.QVBoxLayout(left_card)
        left.setContentsMargins(12, 12, 12, 12)
        left.setSpacing(8)

        self.title_lbl = W.QLabel("会话录制")
        self.title_lbl.setStyleSheet("font-size: 11.5pt; font-weight: bold; color: #F8FAFC; background: transparent;")
        self.hint_lbl = W.QLabel('录制在“实时感知”右侧面板：点“● 开始录制”')
        self.hint_lbl.setWordWrap(True)
        self.hint_lbl.setStyleSheet("font-size: 8.5pt; color: #8CAAC0; background: transparent;")
        left.addWidget(self.title_lbl)
        left.addWidget(self.hint_lbl)

        self.session_table = W.QTableWidget(0, 4)
        self.session_table.setObjectName("jointTable")
        self.session_table.setHorizontalHeaderLabels(["会话", "帧", "时长", "大小"])
        self.session_table.verticalHeader().setVisible(False)
        self.session_table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.session_table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.session_table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        hdr = self.session_table.horizontalHeader()
        hdr.setSectionResizeMode(0, W.QHeaderView.Stretch)
        hdr.setSectionResizeMode(1, W.QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(2, W.QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(3, W.QHeaderView.ResizeToContents)
        self.session_table.itemSelectionChanged.connect(self._on_select_row)
        left.addWidget(self.session_table, 1)

        btn_row = W.QHBoxLayout()
        btn_row.setSpacing(8)
        self.refresh_btn = W.QPushButton("刷新列表")
        self.refresh_btn.setObjectName("secondaryBtn")
        self.refresh_btn.clicked.connect(self.refresh_sessions)
        self.open_dir_btn = W.QPushButton("打开目录")
        self.open_dir_btn.setObjectName("secondaryBtn")
        self.open_dir_btn.clicked.connect(self._open_sessions_dir)
        btn_row.addWidget(self.refresh_btn, 1)
        btn_row.addWidget(self.open_dir_btn, 1)
        left.addLayout(btn_row)
        root.addWidget(left_card)

        # 右侧回放画面与控制条立体卡片
        right_card = W.QFrame()
        right_card.setObjectName("glassCard")
        right = W.QVBoxLayout(right_card)
        right.setContentsMargins(14, 12, 14, 12)
        right.setSpacing(8)

        self.meta_lbl = W.QLabel("IR jpeg 8 位 · 深度 uint16 未标定（SDK 原始单位）")
        self.meta_lbl.setStyleSheet("color: #7DD3FC; font-size: 9pt; font-weight: bold; background: transparent;")
        right.addWidget(self.meta_lbl)

        self.image_lbl = W.QLabel("请先在右侧“● 开始录制”生成会话，或选择左侧已有会话。")
        self.image_lbl.setAlignment(C.Qt.AlignCenter)
        self.image_lbl.setMinimumSize(360, 280)
        self.image_lbl.setStyleSheet(
            "background-color: #040912; border: 1px solid #1C385A; border-radius: 6px; color: #8CAAC0;"
        )
        right.addWidget(self.image_lbl, 1)

        ctrl = W.QHBoxLayout()
        ctrl.setSpacing(6)
        self.first_btn = W.QPushButton("|◀")
        self.prev_btn = W.QPushButton("◀")
        self.play_btn = W.QPushButton("播放 ▶")
        self.next_btn = W.QPushButton("▶")
        self.last_btn = W.QPushButton("▶|")
        for b in (self.first_btn, self.prev_btn, self.next_btn, self.last_btn):
            b.setObjectName("secondaryBtn")
            b.setFixedSize(36, 30)
            b.setEnabled(False)
        self.play_btn.setObjectName("primaryBtn")
        self.play_btn.setFixedSize(88, 30)
        self.play_btn.setEnabled(False)

        self.first_btn.clicked.connect(lambda: self._step_to(0))
        self.prev_btn.clicked.connect(lambda: self._step_to(self.timeline.value() - 1))
        self.play_btn.clicked.connect(self.toggle)
        self.next_btn.clicked.connect(lambda: self._step_to(self.timeline.value() + 1))
        self.last_btn.clicked.connect(lambda: self._step_to(self.timeline.maximum()))

        self.speed_combo = W.QComboBox()
        self.speed_combo.addItems(["1.0x", "0.5x", "2.0x"])
        self.speed_combo.setFixedWidth(72)
        self.overlay_chk = W.QCheckBox("叠加骨骼")
        self.overlay_chk.setChecked(True)
        self.overlay_chk.setStyleSheet("color: #DCEAF6; margin-left: 8px; background: transparent;")
        self.overlay_chk.toggled.connect(lambda: self.show_frame(self.timeline.value()))

        ctrl.addStretch(1)
        for w in (self.first_btn, self.prev_btn, self.play_btn, self.next_btn, self.last_btn, self.speed_combo, self.overlay_chk):
            ctrl.addWidget(w)
        ctrl.addStretch(1)
        right.addLayout(ctrl)

        self.timeline = W.QSlider(C.Qt.Horizontal)
        self.timeline.setObjectName("confSlider")
        self.timeline.setEnabled(False)
        self.timeline.valueChanged.connect(self.show_frame)
        self.timeline.sliderPressed.connect(self.pause)
        right.addWidget(self.timeline)

        self.info_lbl = W.QLabel("未加载回放会话")
        self.info_lbl.setStyleSheet("color: #96B4C8; font-size: 8.5pt; background: transparent;")
        right.addWidget(self.info_lbl)
        root.addWidget(right_card, 1)

        self.clock = C.QTimer(self)
        self.clock.setInterval(25)
        self.clock.timeout.connect(self.advance)

    def _tr(self, zh, en):
        return en if self._lang == "en" else zh

    def _sessions_dir(self):
        base = Path(self._sessions_root_fn())
        return base / "sessions" if (base / "sessions").is_dir() else base

    def _open_sessions_dir(self):
        target = self._sessions_dir()
        target.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(target))

    def refresh_sessions(self):
        self.pause()
        self._close_reader()
        self.session_table.setRowCount(0)
        self._session_paths = []
        base = Path(self._sessions_root_fn())
        candidates = []
        for folder in (base, base / "sessions"):
            if folder.is_dir():
                for child in folder.iterdir():
                    if child.is_dir() and ((child / "session.json").is_file() or (child / "index.json").is_file()):
                        candidates.append(child)
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for path in candidates:
            self._session_paths.append(path)
            r = self.session_table.rowCount()
            self.session_table.insertRow(r)
            frames_cnt, dur_text, size_text = self._session_summary(path)
            for c, val in enumerate((path.name, frames_cnt, dur_text, size_text)):
                self.session_table.setItem(r, c, W.QTableWidgetItem(val))
        if self._session_paths:
            self.session_table.selectRow(0)
        else:
            self.image_lbl.setPixmap(G.QPixmap())
            self.image_lbl.setText(self._tr("当前目录下还没有录制会话。", "No recorded sessions found in current folder."))
            self.info_lbl.setText(self._tr("未发现回放会话", "No replay sessions found"))
            self._set_controls_enabled(False)

    def _session_summary(self, path):
        frames_cnt = "--"
        dur_text = "00:00.0"
        size_bytes = sum(f.stat().st_size for f in path.iterdir() if f.is_file())
        manifest = path / "session.json"
        if manifest.is_file():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
                frames_cnt = str(data.get("frames", "--"))
                if "duration_ms" in data and data["duration_ms"] is not None:
                    dur_text = _format_duration(data["duration_ms"])
                elif "duration_s" in data and data["duration_s"] is not None:
                    dur_text = _format_duration(float(data["duration_s"]) * 1000.0)
            except Exception:
                pass
        return frames_cnt, dur_text, _format_size(size_bytes)

    def _set_controls_enabled(self, enabled):
        self.timeline.setEnabled(enabled)
        for b in (self.first_btn, self.prev_btn, self.play_btn, self.next_btn, self.last_btn):
            b.setEnabled(enabled)

    def _close_reader(self):
        if self._reader is not None:
            try:
                self._reader.close()
            except Exception:
                pass
            self._reader = None

    def _on_select_row(self):
        row = self.session_table.currentRow()
        self.pause()
        self._close_reader()
        if row < 0 or row >= len(self._session_paths):
            return
        try:
            from session_recorder import SessionReader
            reader = SessionReader(self._session_paths[row])
        except Exception as err:
            self.info_lbl.setText(self._tr(f"打开会话失败：{err}", f"Failed to open session: {err}"))
            self._set_controls_enabled(False)
            return
        if len(reader) == 0:
            reader.close()
            self.info_lbl.setText(self._tr("该会话暂无有效帧", "Session contains no valid frames"))
            self._set_controls_enabled(False)
            return
        self._reader = reader
        self._set_controls_enabled(True)
        self.timeline.blockSignals(True)
        self.timeline.setRange(0, len(reader) - 1)
        self.timeline.setValue(0)
        self.timeline.blockSignals(False)
        self.show_frame(0)

    def _step_to(self, index):
        if self._reader is None:
            return
        self.pause()
        idx = max(0, min(len(self._reader) - 1, index))
        self.timeline.setValue(idx)

    def _read_ir_qimage(self, index):
        if hasattr(self._reader, "ir_jpeg"):
            raw = self._reader.ir_jpeg(index)
            if raw:
                qimg = G.QImage.fromData(raw)
                if not qimg.isNull():
                    return qimg
        if hasattr(self._reader, "ir"):
            return _numpy_to_qimage(self._reader.ir(index))
        return G.QImage()

    def show_frame(self, index):
        if self._reader is None or index < 0 or index >= len(self._reader):
            return
        try:
            image = self._read_ir_qimage(index)
            count = self._reader.people(index)
            kp = self._reader.keypoints(index) if hasattr(self._reader, "keypoints") else None
        except Exception:
            image, count, kp = G.QImage(), None, None

        if not image.isNull() and self.overlay_chk.isChecked() and isinstance(kp, dict):
            image = self._draw_skeleton_overlay(image, kp)

        if image.isNull():
            self.image_lbl.setPixmap(G.QPixmap())
            self.image_lbl.setText(self._tr("这一帧无法读取", "Unable to decode this frame"))
        else:
            self.image_lbl.setPixmap(
                G.QPixmap.fromImage(image).scaled(
                    self.image_lbl.size(), C.Qt.KeepAspectRatio, C.Qt.SmoothTransformation
                )
            )
        time_ms = self._reader.timestamp_ms(index)
        total_ms = self._reader.timestamp_ms(len(self._reader) - 1)
        people_txt = count if count is not None else "—"
        if self._lang == "en":
            self.info_lbl.setText(
                f"Frame {index + 1}/{len(self._reader)} · {_format_duration(time_ms)} / {_format_duration(total_ms)} · "
                f"{people_txt} people · Uncalibrated raw SDK depth"
            )
        else:
            self.info_lbl.setText(
                f"帧 {index + 1}/{len(self._reader)} · {_format_duration(time_ms)} / {_format_duration(total_ms)} · "
                f"{people_txt} 人 · 距离未标定，深度按 SDK 原始单位"
            )

    def _draw_skeleton_overlay(self, image, kp):
        return draw_skeleton_overlay(image, kp, conf_threshold=0.4)

    def set_language(self, lang):
        self._lang = "en" if lang == "en" else "zh"
        en = self._lang == "en"
        self.title_lbl.setText("Recorded Sessions" if en else "会话录制")
        self.hint_lbl.setText(
            'Record in Live View panel: click "● Start Rec"'
            if en
            else '录制在“实时感知”右侧面板：点“● 开始录制”'
        )
        self.session_table.setHorizontalHeaderLabels(
            ["Session", "Frames", "Duration", "Size"] if en else ["会话", "帧", "时长", "大小"]
        )
        self.refresh_btn.setText("Refresh" if en else "刷新列表")
        self.open_dir_btn.setText("Open Folder" if en else "打开目录")
        self.meta_lbl.setText(
            "IR 8-bit · Depth uint16 uncalibrated (raw SDK units)"
            if en
            else "IR jpeg 8 位 · 深度 uint16 未标定（SDK 原始单位）"
        )
        self.overlay_chk.setText("Skeleton Overlay" if en else "叠加骨骼")
        self.play_btn.setText(("Pause" if en else "暂停") if self.clock.isActive() else ("Play ▶" if en else "播放 ▶"))
        if self._reader is None:
            self.image_lbl.setText(
                "Record a session first or pick one on the left."
                if en
                else "请先在右侧“● 开始录制”生成会话，或选择左侧已有会话。"
            )
            self.info_lbl.setText("No session loaded" if en else "未加载回放会话")
        else:
            self.show_frame(self.timeline.value())

    def pause(self):
        self.clock.stop()
        self.play_btn.setText("Play ▶" if self._lang == "en" else "播放 ▶")

    def toggle(self):
        if self._reader is None:
            return
        if self.clock.isActive():
            self.pause()
            return
        if self.timeline.value() >= self.timeline.maximum():
            self.timeline.setValue(0)
        rate = float(self.speed_combo.currentText().rstrip("x"))
        self._started = time.monotonic() - self._reader.timestamp_ms(self.timeline.value()) / (1000.0 * rate)
        self.clock.start()
        self.play_btn.setText("Pause" if self._lang == "en" else "暂停")

    def advance(self):
        if self._reader is None:
            self.pause()
            return
        rate = float(self.speed_combo.currentText().rstrip("x"))
        idx = self._reader.index_at_time((time.monotonic() - self._started) * 1000.0 * rate)
        self.timeline.setValue(idx)
        if idx >= self.timeline.maximum():
            self.pause()

    def closeEvent(self, event):
        self.pause()
        self._close_reader()
        super().closeEvent(event)
