"""泰合 Taihe · TH-MS03 红外感知台 Qt 前端（17 点骨骼、精简连接、S02 标志、深空科技风）。"""

import argparse
import csv
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from PyQt5 import QtCore as C, QtGui as G, QtWidgets as W

QT_DIR = Path(__file__).resolve().parent
ASSETS_DIR = QT_DIR / "assets"
if str(QT_DIR) not in sys.path:
    sys.path.insert(0, str(QT_DIR))

from renderer import (
    BODY17_NAMES,
    ViewportWidget,
    compute_joint_angles,
    draw_skeleton_overlay,
    extract_pose17,
    range_reason_text,
    render_skeleton_image,
)
from replay_view import ReplayPageWidget
import session as S


def _load_logo_pixmap(size=24):
    for name in ("logo_th.png", "logo_th.ico", "logo_s02_hd.png"):
        p = ASSETS_DIR / name
        if p.is_file():
            pix = G.QPixmap(str(p))
            if not pix.isNull():
                return pix.scaled(size, size, C.Qt.KeepAspectRatio, C.Qt.SmoothTransformation)
    return G.QPixmap()


def _load_window_icon():
    png_path = ASSETS_DIR / "logo_th_icon.png"
    if png_path.is_file():
        src = G.QPixmap(str(png_path))
        if not src.isNull():
            icon = G.QIcon()
            for sz in (16, 24, 32, 48, 64, 128, 256):
                icon.addPixmap(src.scaled(sz, sz, C.Qt.KeepAspectRatio, C.Qt.SmoothTransformation))
            return icon
    for name in ("logo_th_icon.ico", "logo_th.ico", "logo_th.png", "logo_s02.ico"):
        p = ASSETS_DIR / name
        if p.is_file():
            return G.QIcon(str(p))
    return G.QIcon()


class DeviceDialog(W.QDialog):
    """精简「连接设备」弹窗：下拉选择相机、默认 GPU 优先（自动回退 CPU），无冗余地址输入框。"""

    def __init__(self, station):
        super().__init__(station)
        self._station = station
        self._lang = "zh"
        self.setWindowTitle("连接设备")
        self.setWindowIcon(_load_window_icon())
        self.setFixedSize(450, 365)
        self.setWindowFlags(self.windowFlags() & ~C.Qt.WindowContextHelpButtonHint)

        outer = W.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        body = W.QWidget()
        body.setObjectName("deviceDialogBody")
        col = W.QVBoxLayout(body)
        col.setContentsMargins(16, 14, 16, 14)
        col.setSpacing(10)

        hdr_row = W.QHBoxLayout()
        hdr_row.setSpacing(10)
        logo = W.QLabel()
        pix = _load_logo_pixmap(30)
        if not pix.isNull():
            logo.setPixmap(pix)
        self.hdr_lbl = W.QLabel("TH-MS03 相机连接")
        self.hdr_lbl.setStyleSheet("color: #F8FAFC; font-weight: bold; font-size: 11pt; background: transparent;")
        hdr_row.addWidget(logo)
        hdr_row.addWidget(self.hdr_lbl)
        hdr_row.addStretch(1)
        self.refresh_dev_btn = W.QPushButton("刷新设备")
        self.refresh_dev_btn.setObjectName("secondaryBtn")
        self.refresh_dev_btn.setFixedHeight(26)
        self.refresh_dev_btn.clicked.connect(self.populate_devices)
        hdr_row.addWidget(self.refresh_dev_btn)
        col.addLayout(hdr_row)

        def mk_lbl(txt):
            l = W.QLabel(txt)
            l.setStyleSheet("color: #93C5FD; font-size: 8.5pt; background: transparent;")
            return l

        self.device_lbl = mk_lbl("选择连接设备")
        col.addWidget(self.device_lbl)
        self.device_combo = W.QComboBox()
        self.device_combo.view().setMinimumWidth(380)
        col.addWidget(self.device_combo)

        grid = W.QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)

        self.body_model_combo = W.QComboBox()
        self.hand_model_combo = W.QComboBox()
        self.perf_combo = W.QComboBox()
        self.perf_combo.addItems([m[0] for m in S.PERF_MODES])
        self.perf_combo.setCurrentIndex(0)
        self.fps_combo = W.QComboBox()
        self.fps_combo.addItems(["设备默认", "30", "15", "10"])

        # 默认 GPU 优先，无 GPU 时自动回退 CPU
        self.exec_combo = W.QComboBox()
        self.exec_combo.addItems(["GPU 优先（自动回退 CPU）", "仅 CPU"])
        self.exec_combo.setCurrentIndex(0)

        for cb in (self.body_model_combo, self.hand_model_combo, self.perf_combo, self.exec_combo):
            cb.view().setMinimumWidth(260)

        self.pose_conf_spin = W.QDoubleSpinBox()
        self.pose_conf_spin.setRange(0.20, 0.80)
        self.pose_conf_spin.setSingleStep(0.05)
        self.pose_conf_spin.setDecimals(2)
        self.pose_conf_spin.setValue(0.30)

        self._form_labels = [
            mk_lbl("人体模型（17 点）"),
            mk_lbl("手部模型"),
            mk_lbl("性能档位"),
            mk_lbl("相机帧率"),
            mk_lbl("执行算力"),
            mk_lbl("检测置信度"),
        ]
        grid.addWidget(self._form_labels[0], 0, 0)
        grid.addWidget(self._form_labels[1], 0, 1)
        grid.addWidget(self.body_model_combo, 1, 0)
        grid.addWidget(self.hand_model_combo, 1, 1)

        grid.addWidget(self._form_labels[2], 2, 0)
        grid.addWidget(self._form_labels[3], 2, 1)
        grid.addWidget(self.perf_combo, 3, 0)
        grid.addWidget(self.fps_combo, 3, 1)

        grid.addWidget(self._form_labels[4], 4, 0)
        grid.addWidget(self._form_labels[5], 4, 1)
        grid.addWidget(self.exec_combo, 5, 0)
        grid.addWidget(self.pose_conf_spin, 5, 1)
        col.addLayout(grid)

        col.addStretch(1)

        btn_row = W.QHBoxLayout()
        btn_row.setSpacing(10)
        self.connect_btn = W.QPushButton("连接识别")
        self.connect_btn.setObjectName("primaryBtn")
        self.connect_btn.setFixedHeight(34)

        self.disconnect_btn = W.QPushButton("断开")
        self.disconnect_btn.setObjectName("secondaryBtn")
        self.disconnect_btn.setFixedSize(96, 34)
        self.disconnect_btn.setEnabled(False)

        btn_row.addWidget(self.connect_btn, 1)
        btn_row.addWidget(self.disconnect_btn)
        col.addLayout(btn_row)

        outer.addWidget(body)

    def set_language(self, lang):
        self._lang = "en" if lang == "en" else "zh"
        en = self._lang == "en"
        self.setWindowTitle("Connect Device" if en else "连接设备")
        self.hdr_lbl.setText("TH-MS03 Camera Setup" if en else "TH-MS03 相机连接")
        self.refresh_dev_btn.setText("Refresh" if en else "刷新设备")
        self.device_lbl.setText("Select Device" if en else "选择连接设备")
        titles = (
            ("Body Model (17-pt)", "Hand Model", "Performance", "Camera FPS", "Compute", "Min Confidence")
            if en
            else ("人体模型（17 点）", "手部模型", "性能档位", "相机帧率", "执行算力", "检测置信度")
        )
        for lbl, txt in zip(self._form_labels, titles):
            lbl.setText(txt)
        for i, mode in enumerate(S.PERF_MODES):
            self.perf_combo.setItemText(i, S.PERF_MODES_EN[i] if en else mode[0])
        self.fps_combo.setItemText(0, "Default" if en else "设备默认")
        self.exec_combo.setItemText(0, "GPU First (Auto CPU)" if en else "GPU 优先（自动回退 CPU）")
        self.exec_combo.setItemText(1, "CPU Only" if en else "仅 CPU")
        self.disconnect_btn.setText("Disconnect" if en else "断开")
        self.populate_devices()

    def populate_devices(self):
        self.device_combo.clear()
        devices = S.selectable_devices(self._lang)
        if devices:
            for label, raw in devices:
                self.device_combo.addItem(label, raw)
        else:
            self.device_combo.addItem(
                "No IR camera detected (check USB cable)"
                if self._lang == "en"
                else "未检测到红外相机（请检查数据线）",
                "",
            )
        return [raw for _, raw in devices]


class StationMainWindow(W.QMainWindow):
    LIVE_TAB = 0
    REPLAY_TAB = 1
    DEVICE_TAB = 2
    TRAIN_TAB = 3

    def __init__(self):
        super().__init__()
        self.setWindowTitle("泰合 Taihe · TH-MS03 红外感知台")
        self.setWindowIcon(_load_window_icon())
        self.resize(1080, 690)
        self.setMinimumSize(860, 560)

        self._runtime_dir = S.default_runtime_dir()
        self._output_dir = S.default_output_dir()
        self._drawer_open = True
        self._roi_editing = False
        self._recording = False
        self._face_mode = 1
        self._rotate_deg = 180
        self._mirror_x = False
        self._lang = "zh"
        self._conf_threshold = 0.50
        self._depth_scale_m = S.load_depth_scale()

        self._last_body_choice = 0
        self._last_hand_choice = 0
        self._closing = False
        self._last_mmap_ver = 0
        self._last_preview_mtime = 0
        self._last_depth_mtime = 0
        self._last_kp_mtime = 0
        self._last_stats_mtime = 0
        self._capture_started_ns = 0
        self._last_keypoints = None
        self._last_stats = {}
        self._last_joint_rows = []
        self._last_raw_image = G.QImage()
        self._last_depth_image = G.QImage()
        self._processed_frames = 0
        self._capture_restarts = 0
        self._last_infer_ms = 0.0
        self._sensor_temp = "--"

        # 采集子进程与退避重试状态
        self._worker_proc = None
        self._worker_output = self._output_dir / "hand_face_viewer"
        self._worker_retries = 0
        self._worker_stopping = False
        self._retry_timer = C.QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self._on_retry_timeout)

        self._log_dialog = None
        self._log_window_box = None
        self._connect_notified = False
        self._suppress_connect_popup = False
        self._connect_dialog = None
        self._viewport_fullscreen = False
        self._pre_fs_maximized = False
        self._pre_fs_drawer_open = True
        self._fs_hint_timer = C.QTimer(self)
        self._fs_hint_timer.setSingleShot(True)
        self._fs_hint_timer.timeout.connect(lambda: self.fs_hint_bar.hide() if hasattr(self, "fs_hint_bar") else None)

        self._build_ui()
        self.device_dialog = DeviceDialog(self)
        self._wire_device_dialog()
        self._load_style()
        self._load_saved_config()
        self.device_dialog.populate_devices()
        self._sync_model_options()
        self._install_shortcuts()

        self._tick = C.QTimer(self)
        self._tick.setInterval(16)
        self._tick.timeout.connect(self._on_tick)
        self._tick.start()

        self._dev_tick = C.QTimer(self)
        self._dev_tick.setInterval(600)
        self._dev_tick.timeout.connect(self._refresh_device_page)
        self._dev_tick.start()

    def _load_style(self):
        qss_path = QT_DIR / "style.qss"
        if qss_path.is_file():
            self.setStyleSheet(qss_path.read_text(encoding="utf-8"))

    # ---------------- 主界面布局（无底部栏、S02 标志、17 点骨骼） ----------------

    def _build_ui(self):
        shell = W.QWidget()
        shell.setObjectName("rootShell")
        self.setCentralWidget(shell)
        root_col = W.QVBoxLayout(shell)
        root_col.setContentsMargins(0, 0, 0, 0)
        root_col.setSpacing(0)

        self.top_header = self._build_top_header()
        self.menu_bar = self._build_menu_bar()
        self.status_row = self._build_status_row()
        root_col.addWidget(self.top_header)
        root_col.addWidget(self.menu_bar)
        root_col.addWidget(self.status_row)

        body_row = W.QHBoxLayout()
        body_row.setContentsMargins(0, 0, 0, 0)
        body_row.setSpacing(0)
        self.left_rail = self._build_left_rail()
        body_row.addWidget(self.left_rail)

        self.page_stack = W.QStackedWidget()
        self.live_page = self._build_live_page()
        self.replay_page = ReplayPageWidget(lambda: self._output_dir)
        self.device_page = self._build_device_status_page()
        self.train_page = self._build_train_page()

        for page in (self.live_page, self.replay_page, self.device_page, self.train_page):
            self.page_stack.addWidget(page)

        body_row.addWidget(self.page_stack, 1)
        root_col.addLayout(body_row, 1)

        self._select_rail(0)

    def _make_badge(self, text, state="idle", min_w=86):
        lbl = W.QLabel(text)
        lbl.setAlignment(C.Qt.AlignCenter)
        lbl.setProperty("badge", state)
        lbl.setMinimumWidth(min_w)
        lbl.setFixedHeight(24)
        return lbl

    def _set_badge(self, lbl, text, state):
        lbl.setText(text)
        lbl.setProperty("badge", state)
        lbl.style().unpolish(lbl)
        lbl.style().polish(lbl)

    def _build_top_header(self):
        frame = W.QFrame()
        frame.setObjectName("topHeader")
        frame.setFixedHeight(56)
        row = W.QHBoxLayout(frame)
        row.setContentsMargins(14, 4, 14, 4)
        row.setSpacing(10)

        logo_lbl = W.QLabel()
        logo_lbl.setStyleSheet("background: transparent;")
        pix = _load_logo_pixmap(38)
        if not pix.isNull():
            logo_lbl.setPixmap(pix)
        row.addWidget(logo_lbl)

        self.brand_title = W.QLabel("泰合 Taihe")
        self.brand_title.setObjectName("brandTitle")
        self.brand_subtitle = W.QLabel("TH-MS03 · 三维红外感知")
        self.brand_subtitle.setObjectName("brandSubtitle")
        row.addWidget(self.brand_title)
        row.addWidget(self.brand_subtitle)
        row.addSpacing(10)

        self.backend_badge = self._make_badge("后端 未连接", "idle", 104)
        self.body_badge = self._make_badge("骨骼 --/17", "idle", 88)
        self.hand_badge = self._make_badge("手指 --", "idle", 76)
        self.fps_badge = self._make_badge("-- fps", "idle", 70)
        for b in (self.backend_badge, self.body_badge, self.hand_badge, self.fps_badge):
            row.addWidget(b)

        row.addStretch(1)
        self.conf_label = W.QLabel("骨骼点显示 ≥0.50")
        self.conf_label.setObjectName("confLabel")
        self.conf_slider = W.QSlider(C.Qt.Horizontal)
        self.conf_slider.setObjectName("confSlider")
        self.conf_slider.setRange(0, 100)
        self.conf_slider.setValue(50)
        self.conf_slider.setFixedWidth(96)
        self.conf_slider.valueChanged.connect(self._on_conf_changed)
        row.addWidget(self.conf_label)
        row.addWidget(self.conf_slider)
        return frame

    def _build_menu_bar(self):
        bar = W.QMenuBar()
        bar.setObjectName("stationMenuBar")

        self.file_menu = bar.addMenu("文件")
        self.act_dev_dlg = self.file_menu.addAction("连接设备…", self.toggle_device_panel)
        self.act_connect = self.file_menu.addAction("连接识别", self.start_capture)
        self.act_disconnect = self.file_menu.addAction("断开", self.disconnect_capture)
        self.file_menu.addSeparator()
        self.act_view_log = self.file_menu.addAction("查看日志（程序内）", self.show_log_window)
        self.act_open_logdir = self.file_menu.addAction("打开日志目录", lambda: self._open_folder(self._worker_output if self._worker_proc else self._output_dir))
        self.act_save_json = self.file_menu.addAction("保存当前结果（JSON）", self.export_result_json)
        self.act_diag = self.file_menu.addAction("诊断信息", self.show_diagnostics_dialog)
        self.file_menu.addSeparator()
        self.act_legacy_ann = self.file_menu.addAction("标注与训练…", self._launch_legacy_annotator)
        self.act_exit = self.file_menu.addAction("退出", self.close)

        self.view_menu = bar.addMenu("显示")
        self.act_snap = self.view_menu.addAction("保存当前画面", self.save_snapshot)
        self.act_fullscreen = self.view_menu.addAction("画面全屏 (F11)", self._toggle_fullscreen)
        self.view_menu.addSeparator()
        self.act_rot = self.view_menu.addAction("旋转 180°", self._toggle_rotate)
        self.act_rot.setCheckable(True)
        self.act_rot.setChecked(True)
        self.act_mirror = self.view_menu.addAction("水平镜像", self._toggle_mirror)
        self.act_mirror.setCheckable(True)
        self.act_face = self.view_menu.addAction("面部点位：自动", self._cycle_face_mode)

        self.lang_menu = bar.addMenu("语言 / Language")
        self.act_zh = self.lang_menu.addAction("中文", lambda: self._set_language("zh"))
        self.act_zh.setCheckable(True)
        self.act_zh.setChecked(True)
        self.act_en = self.lang_menu.addAction("English", lambda: self._set_language("en"))
        self.act_en.setCheckable(True)

        self.about_menu = bar.addMenu("关于")
        self.act_readme = self.about_menu.addAction("使用教程", self._open_readme)
        self.act_about = self.about_menu.addAction("关于本软件", self._show_about)
        return bar

    def _build_status_row(self):
        frame = W.QFrame()
        frame.setObjectName("statusRow")
        frame.setFixedHeight(34)
        row = W.QHBoxLayout(frame)
        row.setContentsMargins(10, 4, 12, 4)
        row.setSpacing(8)

        self.quick_connect_btn = W.QPushButton("连接设备")
        self.quick_connect_btn.setObjectName("quickConnectBtn")
        self.quick_connect_btn.setFixedHeight(24)
        self.quick_connect_btn.setMinimumWidth(84)
        self.quick_connect_btn.clicked.connect(self.toggle_device_panel)
        row.addWidget(self.quick_connect_btn)

        self.cam_badge = self._make_badge("相机 未连接", "idle", 122)
        self.exec_badge = self._make_badge("算力 GPU优先", "ok", 132)
        self.record_badge = self._make_badge("未录制", "idle", 98)
        for b in (self.cam_badge, self.exec_badge, self.record_badge):
            row.addWidget(b)

        self.roi_btn = W.QPushButton("ROI 编辑")
        self.roi_btn.setObjectName("roiBtn")
        self.roi_btn.setFixedHeight(24)
        self.roi_btn.setMinimumWidth(92)
        self.roi_btn.clicked.connect(self.toggle_roi_edit)
        row.addWidget(self.roi_btn)

        row.addStretch(1)

        self.fullscreen_btn = W.QPushButton("⛶ 全屏")
        self.fullscreen_btn.setObjectName("fullscreenBtn")
        self.fullscreen_btn.setFixedHeight(24)
        self.fullscreen_btn.setMinimumWidth(78)
        self.fullscreen_btn.clicked.connect(self._toggle_fullscreen)

        self.drawer_toggle_btn = W.QPushButton("收起抽屉 ▶")
        self.drawer_toggle_btn.setObjectName("statusBtn")
        self.drawer_toggle_btn.setFixedHeight(24)
        self.drawer_toggle_btn.setMinimumWidth(104)
        self.drawer_toggle_btn.clicked.connect(lambda: self.set_drawer_open(not self._drawer_open))

        row.addWidget(self.fullscreen_btn)
        row.addWidget(self.drawer_toggle_btn)
        return frame

    def _build_left_rail(self):
        rail = W.QFrame()
        rail.setObjectName("leftRail")
        rail.setFixedWidth(192)
        col = W.QVBoxLayout(rail)
        col.setContentsMargins(0, 0, 0, 8)
        col.setSpacing(0)

        brand_wrap = W.QWidget()
        brand_wrap.setObjectName("railBrandWrap")
        brand_wrap.setFixedHeight(48)
        bw_row = W.QHBoxLayout(brand_wrap)
        bw_row.setContentsMargins(10, 0, 8, 0)
        bw_row.setSpacing(8)
        r_logo = W.QLabel()
        r_logo.setStyleSheet("background: transparent;")
        pix = _load_logo_pixmap(28)
        if not pix.isNull():
            r_logo.setPixmap(pix)
        self.rail_brand_lbl = W.QLabel("泰合 TH-MS03")
        self.rail_brand_lbl.setObjectName("railBrand")
        bw_row.addWidget(r_logo)
        bw_row.addWidget(self.rail_brand_lbl, 1)
        col.addWidget(brand_wrap)

        self.rail_buttons = []
        self._rail_specs = (
            ("live", "实时感知", "Live View"),
            ("replay", "回放", "Replay"),
            ("device", "设备", "Device"),
            ("train", "标注 / 训练", "Label / Train"),
            ("runner", "跑酷", "Parkour"),
            ("fps", "体感射击", "FPS Game"),
            ("pingpong", "乒乓", "Ping-Pong"),
        )
        for idx, (key, zh_txt, _en_txt) in enumerate(self._rail_specs):
            btn = W.QPushButton(zh_txt)
            btn.setProperty("rail", True)
            btn.setFixedHeight(40)
            btn.setCursor(C.Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, i=idx, k=key: self._on_rail_clicked(i, k))
            col.addWidget(btn)
            self.rail_buttons.append(btn)

        col.addStretch(1)
        return rail

    def _build_live_page(self):
        page = W.QWidget()
        layout = W.QHBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.outer_splitter = W.QSplitter(C.Qt.Horizontal)

        vp_host = W.QFrame()
        vp_host.setObjectName("viewportHost")
        vp_layout = W.QVBoxLayout(vp_host)
        vp_layout.setContentsMargins(0, 0, 0, 0)
        vp_layout.setSpacing(0)

        self.main_viewport = ViewportWidget(show_hud=True)
        self.main_viewport.set_empty_text("TH-MS03 待机\n请点击左上角「连接设备」开始识别")
        self.main_viewport.roi_changed.connect(self._on_roi_changed)
        self.main_viewport.roi_status_changed.connect(self._refresh_roi_hint)
        self.main_viewport.hover_moved.connect(self._on_viewport_hover)
        self.main_viewport.hover_left.connect(self._on_viewport_leave)
        vp_layout.addWidget(self.main_viewport, 1)

        self.probe_label = W.QLabel(self.main_viewport)
        self.probe_label.setStyleSheet(
            "background-color: rgba(8, 16, 30, 225); color: #7DD3FC; border: 1px solid #0284C7; "
            "border-radius: 3px; padding: 2px 7px; font-size: 8.5pt;"
        )
        self.probe_label.hide()

        self.roi_panel = W.QFrame(self.main_viewport)
        self.roi_panel.setObjectName("roiPanel")
        self.roi_panel.hide()
        rp_col = W.QVBoxLayout(self.roi_panel)
        rp_col.setContentsMargins(10, 8, 10, 8)
        rp_col.setSpacing(6)

        rp_top = W.QHBoxLayout()
        rp_top.setSpacing(6)
        self.roi_title_lbl = W.QLabel("ROI 编辑")
        self.roi_title_lbl.setStyleSheet("color: #7DD3FC; font-size: 9pt; font-weight: bold;")
        self.roi_mode_combo = W.QComboBox()
        self.roi_mode_combo.addItems(["矩形拖拽", "多边形点选"])
        self.roi_mode_combo.setFixedWidth(100)
        self.roi_mode_combo.currentIndexChanged.connect(
            lambda idx: self.main_viewport.set_roi_draw_mode("poly" if idx == 1 else "rect")
        )
        self.roi_save_btn = W.QPushButton("保存")
        self.roi_save_btn.setProperty("roiPrimary", True)
        self.roi_save_btn.clicked.connect(self._save_roi)
        self.roi_del_btn = W.QPushButton("删除选中")
        self.roi_del_btn.setProperty("roiBtn", True)
        self.roi_del_btn.clicked.connect(self.main_viewport.delete_selected_roi)
        self.roi_clear_btn = W.QPushButton("清空")
        self.roi_clear_btn.setProperty("roiBtn", True)
        self.roi_clear_btn.clicked.connect(self._clear_roi)
        self.roi_exit_btn = W.QPushButton("退出")
        self.roi_exit_btn.setProperty("roiBtn", True)
        self.roi_exit_btn.clicked.connect(self.toggle_roi_edit)
        for w in (self.roi_title_lbl, self.roi_mode_combo, self.roi_save_btn, self.roi_del_btn, self.roi_clear_btn, self.roi_exit_btn):
            rp_top.addWidget(w)
        rp_top.addStretch(1)

        rp_bot = W.QHBoxLayout()
        rp_bot.setSpacing(6)
        self.roi_min_lbl = W.QLabel("进入帧")
        self.roi_min_lbl.setStyleSheet("color: #93C5FD; font-size: 8.5pt;")
        self.roi_min_frames = W.QSpinBox()
        self.roi_min_frames.setRange(1, 10)
        self.roi_min_frames.setValue(2)
        self.roi_min_frames.setFixedWidth(60)
        self.roi_grace_lbl = W.QLabel("宽限秒")
        self.roi_grace_lbl.setStyleSheet("color: #93C5FD; font-size: 8.5pt;")
        self.roi_grace = W.QDoubleSpinBox()
        self.roi_grace.setRange(0.0, 5.0)
        self.roi_grace.setSingleStep(0.5)
        self.roi_grace.setDecimals(1)
        self.roi_grace.setValue(1.5)
        self.roi_grace.setFixedWidth(72)
        self.roi_hint_lbl = W.QLabel("区域 0 个 · 拖拽画矩形")
        self.roi_hint_lbl.setWordWrap(True)
        self.roi_hint_lbl.setStyleSheet("color: #BAE6FD; font-size: 8.5pt;")
        for w in (self.roi_min_lbl, self.roi_min_frames, self.roi_grace_lbl, self.roi_grace):
            rp_bot.addWidget(w)
        rp_bot.addStretch(1)
        rp_col.addLayout(rp_top)
        rp_col.addLayout(rp_bot)
        rp_col.addWidget(self.roi_hint_lbl)
        self.roi_panel.adjustSize()

        self.main_viewport.installEventFilter(self)

        # 纯画布全屏浮动提示胶囊（仅全屏时短时显示，按 Esc 退出）
        self.fs_hint_bar = W.QFrame(self.main_viewport)
        self.fs_hint_bar.setStyleSheet(
            "background-color: rgba(8, 16, 30, 215); border: 1px solid #22D3EE; border-radius: 6px;"
        )
        fs_row = W.QHBoxLayout(self.fs_hint_bar)
        fs_row.setContentsMargins(12, 5, 8, 5)
        fs_row.setSpacing(10)
        self.fs_hint_lbl = W.QLabel("全屏预览 · 按 Esc 退出")
        self.fs_hint_lbl.setStyleSheet("color: #E2F0FA; font-size: 9pt; border: none; background: transparent;")
        self.fs_exit_btn = W.QPushButton("退出全屏 (Esc)")
        self.fs_exit_btn.setProperty("roiBtn", True)
        self.fs_exit_btn.clicked.connect(self.exit_viewport_fullscreen)
        fs_row.addWidget(self.fs_hint_lbl)
        fs_row.addWidget(self.fs_exit_btn)
        self.fs_hint_bar.adjustSize()
        self.fs_hint_bar.hide()

        # 右侧面板（图四风格下拉框切换 + 操作按钮）
        self.drawer_host = W.QFrame()
        self.drawer_host.setObjectName("drawerHost")
        drawer_col = W.QVBoxLayout(self.drawer_host)
        drawer_col.setContentsMargins(0, 0, 0, 0)
        drawer_col.setSpacing(0)

        drawer_head = W.QFrame()
        drawer_head.setObjectName("drawerHead")
        head_col = W.QVBoxLayout(drawer_head)
        head_col.setContentsMargins(8, 7, 8, 7)
        head_col.setSpacing(6)

        mode_row = W.QHBoxLayout()
        mode_row.setSpacing(8)
        self.drawer_mode_lbl = W.QLabel("面板视图")
        self.drawer_mode_lbl.setStyleSheet("color: #7DD3FC; font-size: 8.5pt; font-weight: bold; background: transparent;")
        self.drawer_mode_combo = W.QComboBox()
        self.drawer_mode_combo.setObjectName("drawerModeCombo")
        self.drawer_section_specs = (
            ("joints", "关节数据", "Joint Data"),
            ("depth", "深度图", "Depth Map"),
            ("skel", "黑底骨骼", "Skeleton"),
            ("log", "运行日志", "Run Log"),
        )
        self.drawer_mode_combo.addItems([zh for _k, zh, _en in self.drawer_section_specs])
        self.drawer_mode_combo.currentIndexChanged.connect(self._select_drawer_tab)
        mode_row.addWidget(self.drawer_mode_lbl)
        mode_row.addWidget(self.drawer_mode_combo, 1)
        head_col.addLayout(mode_row)

        act_row = W.QHBoxLayout()
        act_row.setSpacing(6)
        self.export_btn = W.QPushButton("导出本帧数据")
        self.export_btn.setObjectName("actionBtn")
        self.export_btn.clicked.connect(self.export_joint_csv)
        self.record_btn = W.QPushButton("● 开始录制")
        self.record_btn.setObjectName("actionBtn")
        self.record_btn.clicked.connect(self.toggle_recording)
        act_row.addWidget(self.export_btn, 1)
        act_row.addWidget(self.record_btn, 1)
        head_col.addLayout(act_row)
        drawer_col.addWidget(drawer_head)

        self.drawer_stack = W.QStackedWidget()

        joint_body = W.QWidget()
        jt_col = W.QVBoxLayout(joint_body)
        jt_col.setContentsMargins(4, 4, 4, 4)
        jt_col.setSpacing(4)
        self.drawer_hint = W.QLabel("17 点骨骼实时测距 · 点击任意行可在画面高亮定位该关节点。")
        self.drawer_hint.setObjectName("drawerHint")
        self.drawer_hint.setWordWrap(True)
        jt_col.addWidget(self.drawer_hint)

        self.joint_table = W.QTableWidget(0, 5)
        self.joint_table.setObjectName("jointTable")
        self.joint_table.setHorizontalHeaderLabels(["关节", "可见性", "距离", "状态", "角度"])
        self.joint_table.verticalHeader().setVisible(False)
        self.joint_table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.joint_table.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.joint_table.setSelectionMode(W.QAbstractItemView.SingleSelection)
        hdr = self.joint_table.horizontalHeader()
        hdr.setSectionResizeMode(W.QHeaderView.Stretch)
        self.joint_table.itemSelectionChanged.connect(self._on_joint_selected)
        jt_col.addWidget(self.joint_table, 1)
        self.drawer_stack.addWidget(joint_body)

        self.drawer_depth_view = ViewportWidget(show_hud=False)
        self.drawer_depth_view.set_empty_text("连接相机后显示实时深度图")
        self.drawer_stack.addWidget(self.drawer_depth_view)

        self.drawer_skel_view = ViewportWidget(show_hud=False)
        self.drawer_skel_view.set_empty_text("识别到人体后显示 17 点黑底骨骼")
        self.drawer_stack.addWidget(self.drawer_skel_view)

        log_body = W.QWidget()
        log_col = W.QVBoxLayout(log_body)
        log_col.setContentsMargins(6, 6, 6, 6)
        log_col.setSpacing(6)
        self.log_box = W.QPlainTextEdit()
        self.log_box.setObjectName("logBox")
        self.log_box.setReadOnly(True)
        self.copy_log_btn = W.QPushButton("复制日志")
        self.copy_log_btn.setObjectName("secondaryBtn")
        self.copy_log_btn.clicked.connect(lambda: W.QApplication.clipboard().setText(self.log_box.toPlainText()))
        log_col.addWidget(self.log_box, 1)
        log_col.addWidget(self.copy_log_btn, 0, C.Qt.AlignRight)
        self.drawer_stack.addWidget(log_body)

        drawer_col.addWidget(self.drawer_stack, 1)

        self.outer_splitter.addWidget(vp_host)
        self.outer_splitter.addWidget(self.drawer_host)
        self.outer_splitter.setSizes([660, 360])
        layout.addWidget(self.outer_splitter)

        self._select_drawer_tab(0)
        return page

    def _build_device_status_page(self):
        page = W.QWidget()
        page.setObjectName("subPage")
        col = W.QVBoxLayout(page)
        col.setContentsMargins(28, 22, 28, 22)
        col.setSpacing(10)

        self.dev_page_title = W.QLabel("设备与运行状态")
        self.dev_page_title.setStyleSheet("color: #F8FAFC; font-size: 14pt; font-weight: bold;")
        col.addWidget(self.dev_page_title)

        self.device_status_lbl = W.QLabel("读取中…")
        self.device_status_lbl.setWordWrap(True)
        self.device_status_lbl.setAlignment(C.Qt.AlignTop | C.Qt.AlignLeft)
        self.device_status_lbl.setTextInteractionFlags(C.Qt.TextSelectableByMouse)
        self.device_status_lbl.setStyleSheet("color: #CEE0EE; font-family: Consolas, monospace; font-size: 10pt;")
        col.addWidget(self.device_status_lbl, 1)

        row = W.QHBoxLayout()
        row.setSpacing(8)
        self.dev_refresh_btn = W.QPushButton("刷新")
        self.dev_refresh_btn.setObjectName("secondaryBtn")
        self.dev_refresh_btn.setMinimumWidth(96)
        self.dev_refresh_btn.setFixedHeight(30)
        self.dev_refresh_btn.clicked.connect(lambda: self._refresh_device_page(force=True))

        self.dev_copy_btn = W.QPushButton("复制诊断信息")
        self.dev_copy_btn.setObjectName("secondaryBtn")
        self.dev_copy_btn.setMinimumWidth(140)
        self.dev_copy_btn.setFixedHeight(30)
        self.dev_copy_btn.clicked.connect(self._copy_diagnostics)

        row.addWidget(self.dev_refresh_btn)
        row.addWidget(self.dev_copy_btn)
        row.addStretch(1)
        col.addLayout(row)
        return page

    def _build_train_page(self):
        page = W.QWidget()
        page.setObjectName("subPage")
        col = W.QVBoxLayout(page)
        col.setContentsMargins(28, 22, 28, 22)
        col.setSpacing(8)

        self.train_title_lbl = W.QLabel("标注与训练")
        self.train_title_lbl.setStyleSheet("color: #F8FAFC; font-size: 13pt; font-weight: bold;")
        self.train_desc_lbl = W.QLabel("选择项目文件夹后可导入红外图进行 17 点标注或预标注，并导出训练集。")
        self.train_desc_lbl.setWordWrap(True)
        self.train_desc_lbl.setStyleSheet("color: #8BA8C4;")
        col.addWidget(self.train_title_lbl)
        col.addWidget(self.train_desc_lbl)

        self.train_ann_btn = W.QPushButton("打开标注与训练（人工点选）")
        self.train_ann_btn.setObjectName("primaryBtn")
        self.train_ann_btn.setFixedSize(250, 38)
        self.train_ann_btn.clicked.connect(self._launch_legacy_annotator)

        self.train_cap_btn = W.QPushButton("抓取当前画面到标注项目")
        self.train_cap_btn.setObjectName("secondaryBtn")
        self.train_cap_btn.setFixedSize(250, 34)
        self.train_cap_btn.clicked.connect(self._capture_to_annotation)

        self.train_studio_btn = W.QPushButton("打开外部标注工作台")
        self.train_studio_btn.setObjectName("secondaryBtn")
        self.train_studio_btn.setFixedSize(210, 34)
        self.train_studio_btn.clicked.connect(self._open_training_studio)

        self.train_guide_btn = W.QPushButton("打开标注/训练教程")
        self.train_guide_btn.setObjectName("secondaryBtn")
        self.train_guide_btn.setFixedSize(210, 34)
        self.train_guide_btn.clicked.connect(self._open_training_guide)

        self.train_out_btn = W.QPushButton("打开采集/导出目录")
        self.train_out_btn.setObjectName("secondaryBtn")
        self.train_out_btn.setFixedSize(210, 34)
        self.train_out_btn.clicked.connect(lambda: self._open_folder(self._output_dir))

        self.train_vid_btn = W.QPushButton("打开视频回看（17 点骨架）")
        self.train_vid_btn.setObjectName("secondaryBtn")
        self.train_vid_btn.setFixedSize(250, 34)
        self.train_vid_btn.clicked.connect(lambda: self._select_rail(self.REPLAY_TAB))

        for w in (self.train_ann_btn, self.train_cap_btn, self.train_studio_btn, self.train_guide_btn, self.train_out_btn, self.train_vid_btn):
            col.addWidget(w)
        col.addStretch(1)
        return page

    # ---------------- 事件过滤器与快捷键 ----------------

    def eventFilter(self, obj, event):
        if obj is self.main_viewport and event.type() == C.QEvent.Resize:
            self._position_roi_panel()
            self._position_fs_hint()
        return super().eventFilter(obj, event)

    def _position_fs_hint(self):
        if hasattr(self, "fs_hint_bar") and self.fs_hint_bar.isVisible():
            self.fs_hint_bar.adjustSize()
            x = max(12, (self.main_viewport.width() - self.fs_hint_bar.width()) // 2)
            self.fs_hint_bar.move(x, 14)

    def _position_roi_panel(self):
        if self.roi_panel.isVisible():
            avail = max(320, self.main_viewport.width() - 16)
            self.roi_panel.setMaximumWidth(avail)
            self.roi_panel.adjustSize()
            if self.roi_panel.width() > avail:
                self.roi_panel.resize(avail, self.roi_panel.sizeHint().height())
            x = max(8, min(10, self.main_viewport.width() - self.roi_panel.width() - 8))
            y = max(8, self.main_viewport.height() - self.roi_panel.height() - 40)
            self.roi_panel.move(x, y)

    def _install_shortcuts(self):
        W.QShortcut(G.QKeySequence("F11"), self, activated=self._toggle_fullscreen)
        W.QShortcut(G.QKeySequence("F9"), self, activated=lambda: self.set_drawer_open(not self._drawer_open))
        W.QShortcut(G.QKeySequence("Ctrl+S"), self, activated=self.save_snapshot)
        W.QShortcut(G.QKeySequence("Ctrl+L"), self, activated=self.show_log_window)
        W.QShortcut(G.QKeySequence("F1"), self, activated=self.show_diagnostics_dialog)
        W.QShortcut(G.QKeySequence("Space"), self, activated=self._on_space_key)
        W.QShortcut(G.QKeySequence("Return"), self, activated=self._on_enter_key)
        W.QShortcut(G.QKeySequence("Escape"), self, activated=self._on_esc_key)
        W.QShortcut(G.QKeySequence("Delete"), self, activated=self._on_delete_key)

    def enter_viewport_fullscreen(self):
        if self._viewport_fullscreen:
            return
        self._pre_fs_maximized = self.isMaximized()
        self._pre_fs_drawer_open = self._drawer_open
        self._viewport_fullscreen = True
        self._select_rail(self.LIVE_TAB)
        for widget in (self.top_header, self.menu_bar, self.status_row, self.left_rail, self.drawer_host):
            widget.hide()
        self.showFullScreen()
        self.fs_hint_bar.show()
        self._position_fs_hint()
        self.fs_hint_bar.raise_()
        self._fs_hint_timer.start(3500)

    def exit_viewport_fullscreen(self):
        if not self._viewport_fullscreen:
            return
        self._viewport_fullscreen = False
        self._fs_hint_timer.stop()
        self.fs_hint_bar.hide()
        for widget in (self.top_header, self.menu_bar, self.status_row, self.left_rail):
            widget.show()
        self.set_drawer_open(self._pre_fs_drawer_open)
        if self._pre_fs_maximized:
            self.showMaximized()
        else:
            self.showNormal()

    def _toggle_fullscreen(self):
        if self._viewport_fullscreen:
            self.exit_viewport_fullscreen()
        else:
            self.enter_viewport_fullscreen()

    def _on_space_key(self):
        if self.page_stack.currentIndex() == self.REPLAY_TAB:
            self.replay_page.toggle()

    def _on_enter_key(self):
        if self._roi_editing and self.main_viewport.roi_draw_mode() == "poly":
            self.main_viewport.commit_roi_draft()

    def _on_esc_key(self):
        if self._viewport_fullscreen:
            self.exit_viewport_fullscreen()
            return
        if self._roi_editing:
            self.main_viewport.cancel_roi_draft()

    def _on_delete_key(self):
        if self._roi_editing:
            self.main_viewport.delete_selected_roi()

    # ---------------- 左侧导航与外置游戏入口 ----------------

    def _on_rail_clicked(self, index, key):
        if key == "runner":
            self._open_runner()
            return
        if key == "fps":
            self._open_fps()
            return
        if key == "pingpong":
            self._open_pingpong()
            return
        self._select_rail(index)

    def _select_rail(self, index):
        if index >= self.page_stack.count():
            return
        for i, btn in enumerate(self.rail_buttons):
            btn.setProperty("active", i == index)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.page_stack.setCurrentIndex(index)
        if index != self.LIVE_TAB:
            self.probe_label.hide()
        if index == self.REPLAY_TAB:
            self.replay_page.refresh_sessions()
        elif index == self.DEVICE_TAB:
            self._refresh_device_page(force=True)

    def _open_external_cmd(self, candidates, title, missing_msg, extra_env=None):
        env = None
        if extra_env:
            env = os.environ.copy()
            env.update({str(k): str(v) for k, v in extra_env.items() if v is not None})
        for candidate in candidates:
            p = Path(candidate).resolve()
            if p.is_file():
                subprocess.Popen(["cmd", "/c", str(p)], cwd=str(p.parent), env=env)
                self.append_log(f"已启动{title}：{p}")
                return True
        W.QMessageBox.information(self, title, missing_msg)
        return False

    def _open_runner(self):
        desktop = Path.home() / "Desktop"
        self._open_external_cmd(
            (
                S.REPO / "pose-runner" / "start_runner.cmd",
                self._runtime_dir / "pose-runner" / "start_runner.cmd",
                desktop / "姿态跑酷" / "start_runner.cmd",
            ),
            "跑酷",
            "未找到跑酷启动器。\n请把 pose-runner 文件夹放到上位机 files 目录下。",
        )

    def _open_fps(self):
        desktop = Path.home() / "Desktop"
        self._open_external_cmd(
            (
                S.REPO / "fps-runner" / "start_fps.cmd",
                self._runtime_dir / "fps-runner" / "start_fps.cmd",
                desktop / "FPS姿态启动.cmd",
            ),
            "体感射击",
            "未找到体感射击启动器。\n请把 fps-runner 文件夹放到上位机 files 目录下。",
        )

    def _open_pingpong(self):
        desktop = Path.home() / "Desktop"
        py_exe = Path(sys.executable)
        if py_exe.name.lower() == "pythonw.exe":
            console_py = py_exe.with_name("python.exe")
            if console_py.is_file():
                py_exe = console_py
        self._open_external_cmd(
            (
                S.REPO / "pingpong" / "start_pingpong.cmd",
                self._runtime_dir / "pingpong" / "start_pingpong.cmd",
                desktop / "MS01 乒乓.cmd",
            ),
            "乒乓",
            "未找到乒乓启动器。\n请把 pingpong 文件夹放到上位机 files 目录下。",
            extra_env={
                "MS01_PINGPONG_ROOT": str(self._output_dir),
                "MS01_PYTHON": str(py_exe),
            },
        )

    # ---------------- 弹窗、抽屉与显示菜单 ----------------

    def toggle_device_panel(self):
        self.device_dialog.populate_devices()
        self.device_dialog.show()
        self.device_dialog.raise_()
        self.device_dialog.activateWindow()

    def show_log_window(self):
        if self._log_dialog is None:
            dlg = W.QDialog(self)
            dlg.setWindowTitle("运行日志")
            dlg.resize(760, 420)
            lay = W.QVBoxLayout(dlg)
            lay.setContentsMargins(0, 0, 0, 0)
            box = W.QPlainTextEdit()
            box.setObjectName("logBox")
            box.setReadOnly(True)
            box.setPlainText(self.log_box.toPlainText())
            lay.addWidget(box)
            self._log_dialog = dlg
            self._log_window_box = box
        self._log_dialog.show()
        self._log_dialog.raise_()

    def show_diagnostics_dialog(self):
        dlg = W.QDialog(self)
        dlg.setWindowTitle("诊断信息")
        dlg.resize(680, 360)
        lay = W.QVBoxLayout(dlg)
        box = W.QPlainTextEdit()
        box.setObjectName("logBox")
        box.setReadOnly(True)
        box.setPlainText(self._diagnostics_text())
        lay.addWidget(box)
        dlg.exec_()

    def _tr(self, zh, en):
        return en if self._lang == "en" else zh

    def _select_drawer_tab(self, index):
        if not (0 <= index < self.drawer_stack.count()):
            return
        self._active_drawer_idx = index
        self.drawer_stack.setCurrentIndex(index)
        if self.drawer_mode_combo.currentIndex() != index:
            self.drawer_mode_combo.blockSignals(True)
            self.drawer_mode_combo.setCurrentIndex(index)
            self.drawer_mode_combo.blockSignals(False)

    def set_drawer_open(self, open_state):
        self._drawer_open = bool(open_state)
        self.drawer_host.setVisible(self._drawer_open)
        self.drawer_toggle_btn.setText(
            ("Collapse ▶" if self._drawer_open else "◀ Expand")
            if self._lang == "en"
            else ("收起抽屉 ▶" if self._drawer_open else "◀ 展开抽屉")
        )

    def _on_conf_changed(self, value):
        self._conf_threshold = value / 100.0
        prefix = "Skeleton Min ≥" if self._lang == "en" else "骨骼点显示 ≥"
        self.conf_label.setText(f"{prefix}{self._conf_threshold:.2f}")

    def _cycle_face_mode(self):
        self._face_mode = (self._face_mode + 1) % 3
        names = (
            {0: "Face Landmarks: Off", 1: "Face Landmarks: Auto", 2: "Face Landmarks: Always"}
            if self._lang == "en"
            else {0: "面部点位：不显示", 1: "面部点位：自动", 2: "面部点位：总是显示"}
        )
        self.act_face.setText(names[self._face_mode])

    def _toggle_rotate(self, checked):
        self._rotate_deg = 180 if checked else 0

    def _toggle_mirror(self, checked):
        self._mirror_x = bool(checked)

    def _set_language(self, lang):
        self._lang = "en" if lang == "en" else "zh"
        self.act_zh.setChecked(self._lang == "zh")
        self.act_en.setChecked(self._lang == "en")
        self._apply_language()

    def _apply_language(self):
        en = self._lang == "en"
        self.setWindowTitle("Taihe · TH-MS03 3D IR Station" if en else "泰合 Taihe · TH-MS03 红外感知台")
        self.brand_title.setText("Taihe" if en else "泰合 Taihe")
        self.brand_subtitle.setText("TH-MS03 · 3D IR Perception" if en else "TH-MS03 · 三维红外感知")
        self.rail_brand_lbl.setText("Taihe TH-MS03" if en else "泰合 TH-MS03")
        self._on_conf_changed(self.conf_slider.value())

        # 菜单栏
        self.file_menu.setTitle("File" if en else "文件")
        self.act_dev_dlg.setText("Device Setup…" if en else "连接设备…")
        self.act_connect.setText("Connect & Start" if en else "连接识别")
        self.act_disconnect.setText("Disconnect" if en else "断开")
        self.act_view_log.setText("View Log Window" if en else "查看日志（程序内）")
        self.act_open_logdir.setText("Open Log Folder" if en else "打开日志目录")
        self.act_save_json.setText("Save Result (JSON)" if en else "保存当前结果（JSON）")
        self.act_diag.setText("Diagnostics" if en else "诊断信息")
        self.act_legacy_ann.setText("Label & Train…" if en else "标注与训练…")
        self.act_exit.setText("Exit" if en else "退出")

        self.view_menu.setTitle("View" if en else "显示")
        self.act_snap.setText("Save Snapshot" if en else "保存当前画面")
        self.act_fullscreen.setText("Canvas Fullscreen (F11)" if en else "画面全屏 (F11)")
        self.act_rot.setText("Rotate 180°" if en else "旋转 180°")
        self.act_mirror.setText("Horizontal Mirror" if en else "水平镜像")
        face_names = (
            {0: "Face Landmarks: Off", 1: "Face Landmarks: Auto", 2: "Face Landmarks: Always"}
            if en
            else {0: "面部点位：不显示", 1: "面部点位：自动", 2: "面部点位：总是显示"}
        )
        self.act_face.setText(face_names[self._face_mode])

        self.lang_menu.setTitle("Language / 语言" if en else "语言 / Language")
        self.about_menu.setTitle("About" if en else "关于")
        self.act_readme.setText("User Guide" if en else "使用教程")
        self.act_about.setText("About Software" if en else "关于本软件")

        # 左侧导航栏
        for btn, (_k, zh_t, en_t) in zip(self.rail_buttons, self._rail_specs):
            btn.setText(en_t if en else zh_t)

        # 顶栏与状态栏徽章
        if self._worker_proc is None:
            self._set_badge(self.backend_badge, "Backend Idle" if en else "后端 未连接", "idle")
            self._set_badge(self.cam_badge, "Camera Idle" if en else "相机 未连接", "idle")
            self._set_badge(self.body_badge, "Body --/17" if en else "骨骼 --/17", "idle")
            self._set_badge(self.hand_badge, "Hands --" if en else "手指 --", "idle")
        else:
            self._set_badge(self.backend_badge, "Backend Running" if en else "后端 运行中", "good")
        cpu_only = self.device_dialog.exec_combo.currentIndex() == 1
        self._set_badge(
            self.exec_badge,
            ("CPU Only" if cpu_only else "GPU First") if en else ("算力 仅CPU" if cpu_only else "算力 GPU优先"),
            "idle" if cpu_only else "ok",
        )
        self._set_badge(
            self.record_badge,
            ("Recording" if self._recording else "Not Rec") if en else ("录制中" if self._recording else "未录制"),
            "err" if self._recording else "idle",
        )
        self.quick_connect_btn.setText("Connect" if en else "连接设备")
        self.fullscreen_btn.setText("⛶ Fullscreen" if en else "⛶ 全屏")
        self.fs_hint_lbl.setText("Fullscreen View · Press Esc to exit" if en else "全屏预览 · 按 Esc 退出")
        self.fs_exit_btn.setText("Exit (Esc)" if en else "退出全屏 (Esc)")
        self.roi_btn.setText(
            ("ROI Editing" if self._roi_editing else "ROI Edit")
            if en
            else ("ROI 编辑中" if self._roi_editing else "ROI 编辑")
        )
        self.set_drawer_open(self._drawer_open)

        # 主视窗、ROI 浮窗与右侧抽屉
        self.main_viewport.set_empty_text(
            "TH-MS03 Standby\nClick [Connect] or [File -> Device Setup…]"
            if en
            else "TH-MS03 待机\n请点击左上角「连接设备」开始识别"
        )
        if self._worker_proc is None:
            self.main_viewport.set_hud_text("Frame 0 · Infer 0 ms · Standby" if en else "帧 0 · 推理 0 ms · 待机")
        self.roi_title_lbl.setText("ROI Edit" if en else "ROI 编辑")
        self.roi_mode_combo.setItemText(0, "Rect Drag" if en else "矩形拖拽")
        self.roi_mode_combo.setItemText(1, "Poly Click" if en else "多边形点选")
        self.roi_save_btn.setText("Save" if en else "保存")
        self.roi_del_btn.setText("Delete" if en else "删除选中")
        self.roi_clear_btn.setText("Clear" if en else "清空")
        self.roi_exit_btn.setText("Exit" if en else "退出")
        self.roi_min_lbl.setText("Min Frames" if en else "进入帧")
        self.roi_grace_lbl.setText("Grace (s)" if en else "宽限秒")
        self._refresh_roi_hint()
        self._position_roi_panel()

        self.drawer_mode_lbl.setText("Panel" if en else "面板视图")
        for idx, (_k, zh_t, en_t) in enumerate(self.drawer_section_specs):
            self.drawer_mode_combo.setItemText(idx, en_t if en else zh_t)
        self.export_btn.setText("Export CSV" if en else "导出本帧数据")
        self.record_btn.setText(("■ Stop Rec" if self._recording else "● Start Rec") if en else ("■ 停止录制" if self._recording else "● 开始录制"))
        self.drawer_hint.setText(
            "17-pt skeleton ranging · Click any row to highlight joint."
            if en
            else "17 点骨骼实时测距 · 点击任意行可在画面高亮定位该关节点。"
        )
        self.joint_table.setHorizontalHeaderLabels(
            ["Joint", "Conf", "Distance", "Status", "Angle"] if en else ["关节", "可见性", "距离", "状态", "角度"]
        )
        self.drawer_depth_view.set_empty_text("Depth map appears when live" if en else "连接相机后显示实时深度图")
        self.drawer_skel_view.set_empty_text("17-pt skeleton appears here" if en else "识别到人体后显示 17 点黑底骨骼")
        self.copy_log_btn.setText("Copy Log" if en else "复制日志")
        self._select_drawer_tab(self._active_drawer_idx)

        # 设备页与标注训练页
        self.dev_page_title.setText("Device & Runtime Status" if en else "设备与运行状态")
        self.dev_refresh_btn.setText("Refresh" if en else "刷新")
        self.dev_copy_btn.setText("Copy Diagnostics" if en else "复制诊断信息")
        self._refresh_device_page(force=True)

        self.train_title_lbl.setText("Annotation & Training" if en else "标注与训练")
        self.train_desc_lbl.setText(
            "Select a project folder to import IR images for 17-point labeling and export datasets."
            if en
            else "选择项目文件夹后可导入红外图进行 17 点标注或预标注，并导出训练集。"
        )
        self.train_ann_btn.setText("Open Annotator (Manual)" if en else "打开标注与训练（人工点选）")
        self.train_cap_btn.setText("Capture Frame to Project" if en else "抓取当前画面到标注项目")
        self.train_studio_btn.setText("Open Labeling Studio" if en else "打开外部标注工作台")
        self.train_guide_btn.setText("Open Labeling Guide" if en else "打开标注/训练教程")
        self.train_out_btn.setText("Open Output Folder" if en else "打开采集/导出目录")
        self.train_vid_btn.setText("Open Video Replay (17-pt)" if en else "打开视频回看（17 点骨架）")

        self.device_dialog.set_language(self._lang)
        self._sync_model_options()
        self.replay_page.set_language(self._lang)
        self._update_connect_button_text()

    def _open_readme(self):
        readme = S.REPO / "README.md"
        if readme.is_file() and os.name == "nt":
            os.startfile(str(readme))

    def _build_about_dialog(self):
        en = self._lang == "en"
        dlg = W.QDialog(self)
        dlg.setWindowTitle("About" if en else "关于本软件")
        dlg.setWindowIcon(_load_window_icon())
        dlg.setFixedSize(430, 228)
        dlg.setWindowFlags(dlg.windowFlags() & ~C.Qt.WindowContextHelpButtonHint)

        outer = W.QVBoxLayout(dlg)
        outer.setContentsMargins(0, 0, 0, 0)

        body = W.QWidget()
        body.setObjectName("deviceDialogBody")
        col = W.QVBoxLayout(body)
        col.setContentsMargins(20, 18, 20, 16)
        col.setSpacing(12)

        top = W.QHBoxLayout()
        top.setSpacing(14)
        logo = W.QLabel()
        logo.setStyleSheet("background: transparent;")
        pix = _load_logo_pixmap(54)
        if not pix.isNull():
            logo.setPixmap(pix)
        top.addWidget(logo, 0, C.Qt.AlignTop)

        txt_col = W.QVBoxLayout()
        txt_col.setSpacing(6)
        title = W.QLabel("Taihe · TH-MS03 IR Station" if en else "泰合 Taihe · TH-MS03 红外感知台")
        title.setStyleSheet("color: #FFFFFF; font-size: 12pt; font-weight: bold; background: transparent;")
        sub = W.QLabel(
            "3D ToF Infrared Perception & Real-Time Skeleton Workstation\n"
            "• 17-point body pose + 21-point hand tracking\n"
            "• GPU-first inference with automatic CPU fallback\n"
            "• Zero-copy 30 fps live preview & motion gaming bridge"
            if en
            else "三维红外感知与实时骨骼工作站\n"
            "• 支持 17 点人体骨骼 + 21 点手部实时识别\n"
            "• 默认显卡优先加速，无独显自动回退处理器\n"
            "• 支持 30 帧高流畅预览与体感乒乓实时联动"
        )
        sub.setWordWrap(True)
        sub.setStyleSheet("color: #D5E6F6; font-size: 9pt; line-height: 1.45; background: transparent;")
        txt_col.addWidget(title)
        txt_col.addWidget(sub)
        top.addLayout(txt_col, 1)
        col.addLayout(top)
        col.addStretch(1)

        btn_row = W.QHBoxLayout()
        btn_row.addStretch(1)
        ok_btn = W.QPushButton("OK" if en else "确定")
        ok_btn.setObjectName("primaryBtn")
        ok_btn.setMinimumWidth(96)
        ok_btn.clicked.connect(dlg.accept)
        btn_row.addWidget(ok_btn)
        col.addLayout(btn_row)

        outer.addWidget(body)
        return dlg

    def _show_about(self):
        dlg = self._build_about_dialog()
        dlg.exec_()

    # ---------------- 连接设备弹窗交互与默认 GPU 策略 ----------------

    def _wire_device_dialog(self):
        d = self.device_dialog
        d.body_model_combo.currentIndexChanged.connect(self._on_body_model_changed)
        d.hand_model_combo.currentIndexChanged.connect(self._on_hand_model_changed)
        d.exec_combo.currentIndexChanged.connect(self._on_exec_changed)
        d.connect_btn.clicked.connect(self.start_capture)
        d.disconnect_btn.clicked.connect(self.disconnect_capture)

    def _load_saved_config(self):
        cfg = S.load_station_config()
        if isinstance(cfg.get("drawer_open"), bool):
            self.set_drawer_open(cfg["drawer_open"])
        exec_file = S.config_dir() / "execution_device.txt"
        # 默认 GPU 优先（index 0），只有明确写 cpu 时切到仅 CPU
        if exec_file.is_file() and exec_file.read_text(encoding="utf-8", errors="ignore").strip().lower() == "cpu":
            self.device_dialog.exec_combo.setCurrentIndex(1)
        else:
            self.device_dialog.exec_combo.setCurrentIndex(0)
        roi_cfg = S.load_roi_config()
        self.roi_min_frames.setValue(roi_cfg["min_frames"])
        self.roi_grace.setValue(roi_cfg["grace_seconds"])
        self.main_viewport.set_roi_regions(roi_cfg["regions"])

    def _sync_model_options(self):
        d = self.device_dialog
        rt = self._runtime_dir
        en = self._lang == "en"
        self._body_ready = []
        self._hand_ready = []
        d.body_model_combo.blockSignals(True)
        d.hand_model_combo.blockSignals(True)
        d.body_model_combo.clear()
        d.hand_model_combo.clear()
        for key, zh_title, reqs in S.BODY_MODELS:
            ready = S.check_model_ready(rt, reqs)
            self._body_ready.append(ready)
            title = S.BODY_MODELS_EN.get(key, zh_title) if en else zh_title
            label = title if ready else (f"{title} (Missing)" if en else f"{title}（缺模型）")
            d.body_model_combo.addItem(label)
            item = d.body_model_combo.model().item(d.body_model_combo.count() - 1)
            if item is not None:
                item.setEnabled(ready)
        for key, zh_title, reqs in S.HAND_MODELS:
            ready = S.check_model_ready(rt, reqs)
            self._hand_ready.append(ready)
            title = S.HAND_MODELS_EN.get(key, zh_title) if en else zh_title
            label = title if ready else (f"{title} (Missing)" if en else f"{title}（缺模型）")
            d.hand_model_combo.addItem(label)
            item = d.hand_model_combo.model().item(d.hand_model_combo.count() - 1)
            if item is not None:
                item.setEnabled(ready)

        # 优先恢复已保存且实际就绪的模型，否则自动选用第一个就绪的 17 点模型
        first_body = next((i for i, ok in enumerate(self._body_ready) if ok), 0)
        self._last_body_choice = first_body
        body_saved = S.config_dir() / "body_model.txt"
        if body_saved.is_file():
            key = body_saved.read_text(encoding="utf-8", errors="ignore").strip()
            keys = [m[0] for m in S.BODY_MODELS]
            if key in keys and self._body_ready[keys.index(key)]:
                self._last_body_choice = keys.index(key)
        d.body_model_combo.setCurrentIndex(self._last_body_choice)

        first_hand = next((i for i, ok in enumerate(self._hand_ready) if ok), 0)
        self._last_hand_choice = first_hand
        hand_saved = S.config_dir() / "hand_model.txt"
        if hand_saved.is_file():
            key = hand_saved.read_text(encoding="utf-8", errors="ignore").strip()
            keys = [m[0] for m in S.HAND_MODELS]
            if key in keys and self._hand_ready[keys.index(key)]:
                self._last_hand_choice = keys.index(key)
        d.hand_model_combo.setCurrentIndex(self._last_hand_choice)

        d.body_model_combo.blockSignals(False)
        d.hand_model_combo.blockSignals(False)

    def _on_body_model_changed(self, idx):
        if idx < 0 or idx >= len(S.BODY_MODELS):
            return
        if not self._body_ready[idx]:
            W.QMessageBox.warning(
                self.device_dialog,
                self._tr("缺模型文件", "Model Missing"),
                self._tr(
                    "当前运行包缺少该模型权重文件，请选用列表中可用模型。",
                    "Weights missing for this model. Please choose an available model.",
                ),
            )
            self.device_dialog.body_model_combo.blockSignals(True)
            self.device_dialog.body_model_combo.setCurrentIndex(self._last_body_choice)
            self.device_dialog.body_model_combo.blockSignals(False)
            return
        self._last_body_choice = idx
        S.config_dir().mkdir(parents=True, exist_ok=True)
        (S.config_dir() / "body_model.txt").write_text(S.BODY_MODELS[idx][0], encoding="utf-8")

    def _on_hand_model_changed(self, idx):
        if idx < 0 or idx >= len(S.HAND_MODELS):
            return
        if not self._hand_ready[idx]:
            W.QMessageBox.warning(
                self.device_dialog,
                self._tr("缺模型文件", "Model Missing"),
                self._tr(
                    "当前运行包缺少该手部模型权重，请切换为“不启用手部”。",
                    "Hand model weights missing. Please choose Hands Off.",
                ),
            )
            self.device_dialog.hand_model_combo.blockSignals(True)
            self.device_dialog.hand_model_combo.setCurrentIndex(self._last_hand_choice)
            self.device_dialog.hand_model_combo.blockSignals(False)
            return
        self._last_hand_choice = idx
        S.config_dir().mkdir(parents=True, exist_ok=True)
        (S.config_dir() / "hand_model.txt").write_text(S.HAND_MODELS[idx][0], encoding="utf-8")

    def _on_exec_changed(self, idx):
        S.config_dir().mkdir(parents=True, exist_ok=True)
        (S.config_dir() / "execution_device.txt").write_text("cpu" if idx == 1 else "gpu", encoding="utf-8")
        self._set_badge(
            self.exec_badge,
            self._tr("算力 仅CPU" if idx == 1 else "算力 GPU优先", "CPU Only" if idx == 1 else "GPU First"),
            "idle" if idx == 1 else "ok",
        )

    def _update_connect_button_text(self):
        self.device_dialog.connect_btn.setText("Connect" if self._lang == "en" else "连接识别")

    # ---------------- 连接成功提示弹窗与采集进程管理 ----------------

    def _build_connect_success_dialog(self):
        en = self._lang == "en"
        dlg = W.QDialog(self)
        dlg.setWindowTitle("Connected" if en else "连接成功")
        dlg.setWindowIcon(_load_window_icon())
        dlg.setFixedSize(360, 168)
        dlg.setWindowFlags(dlg.windowFlags() & ~C.Qt.WindowContextHelpButtonHint)

        outer = W.QVBoxLayout(dlg)
        outer.setContentsMargins(0, 0, 0, 0)
        body = W.QWidget()
        body.setObjectName("deviceDialogBody")
        col = W.QVBoxLayout(body)
        col.setContentsMargins(20, 18, 20, 16)
        col.setSpacing(12)

        top = W.QHBoxLayout()
        top.setSpacing(12)
        logo = W.QLabel()
        logo.setStyleSheet("background: transparent;")
        pix = _load_logo_pixmap(38)
        if not pix.isNull():
            logo.setPixmap(pix)
        top.addWidget(logo, 0, C.Qt.AlignTop)

        msg_col = W.QVBoxLayout()
        msg_col.setSpacing(4)
        title = W.QLabel("Device Connected" if en else "设备连接成功")
        title.setStyleSheet("color: #34D399; font-size: 11.5pt; font-weight: bold; background: transparent;")
        desc = W.QLabel(
            "Streaming live infrared view and 17-point skeleton."
            if en
            else "已连上红外相机，正在实时输出红外画面与 17 点骨骼。"
        )
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #E2EEF6; font-size: 9pt; background: transparent;")
        msg_col.addWidget(title)
        msg_col.addWidget(desc)
        top.addLayout(msg_col, 1)
        col.addLayout(top)
        col.addStretch(1)

        row = W.QHBoxLayout()
        row.addStretch(1)
        ok_btn = W.QPushButton("OK" if en else "确定")
        ok_btn.setObjectName("primaryBtn")
        ok_btn.setMinimumWidth(90)
        ok_btn.clicked.connect(dlg.accept)
        row.addWidget(ok_btn)
        col.addLayout(row)

        outer.addWidget(body)
        return dlg

    def _notify_connected_once(self):
        if self._connect_notified:
            return
        self._connect_notified = True
        if self.device_dialog.isVisible():
            self.device_dialog.hide()
        self.append_log(self._tr("设备连接成功，开始实时输出画面。", "Device connected, streaming started."))
        if not self._suppress_connect_popup:
            dlg = self._build_connect_success_dialog()
            dlg.setAttribute(C.Qt.WA_DeleteOnClose, True)
            self._connect_dialog = dlg
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()

    def cancel_capture_retry(self):
        if self._retry_timer.isActive():
            self._retry_timer.stop()

    def start_capture(self):
        if self._worker_proc is not None:
            return
        self.cancel_capture_retry()
        self._worker_stopping = False
        self._connect_notified = False
        self._last_preview_mtime = 0
        self._last_depth_mtime = 0
        self._last_kp_mtime = 0
        self._last_stats_mtime = 0
        self._last_mmap_ver = 0
        self._capture_started_ns = time.time_ns()
        self._last_raw_image = G.QImage()
        self._last_depth_image = G.QImage()
        self._worker_output = self._output_dir / "hand_face_viewer"
        self._worker_output.mkdir(parents=True, exist_ok=True)
        stop_file = self._worker_output / "stop.request"
        if stop_file.is_file():
            try:
                stop_file.unlink()
            except OSError:
                pass

        d = self.device_dialog
        mode = "local"
        fps_text = d.fps_combo.currentText()
        fps_val = 0 if d.fps_combo.currentIndex() == 0 else int(fps_text)
        # index 0 = GPU 优先（auto 自动回退 CPU），index 1 = 仅 CPU
        provider = "cpu-test" if d.exec_combo.currentIndex() == 1 else "auto"
        body_key = S.BODY_MODELS[max(0, d.body_model_combo.currentIndex())][0]
        hand_key = S.HAND_MODELS[max(0, d.hand_model_combo.currentIndex())][0]

        try:
            exe, argv, env_add = S.worker_command(
                self._runtime_dir,
                mode,
                self._worker_output,
                fps_val,
                provider,
                "",
                "",
                body_key=body_key,
                hand_key=hand_key,
                perf_index=d.perf_combo.currentIndex(),
                pose_conf=d.pose_conf_spin.value(),
                rotate=self._rotate_deg,
            )
        except ValueError as err:
            self.append_log(f"无法启动采集：{err}")
            W.QMessageBox.warning(self, self._tr("连接识别", "Connect"), str(err))
            return

        proc = C.QProcess(self)
        proc.setProcessChannelMode(C.QProcess.MergedChannels)
        env = C.QProcessEnvironment.systemEnvironment()
        for k, v in env_add.items():
            env.insert(k, v)
        proc.setProcessEnvironment(env)
        proc.readyReadStandardOutput.connect(self._on_worker_output)
        proc.finished.connect(self._on_worker_finished)
        proc.start(exe, argv)
        if not proc.waitForStarted(3000):
            self.append_log("启动采集进程超时。")
            return

        self._worker_proc = proc
        d.connect_btn.setEnabled(False)
        d.disconnect_btn.setEnabled(True)
        self._set_badge(self.backend_badge, self._tr("后端 启动中", "Backend Starting"), "warn")
        self._set_badge(self.cam_badge, self._tr("相机 连接中", "Cam Connecting"), "warn")
        self.append_log(f"启动采集识别：{S.BODY_MODELS[max(0, d.body_model_combo.currentIndex())][1]} | {d.exec_combo.currentText()}")

    def disconnect_capture(self):
        self.cancel_capture_retry()
        self._worker_retries = 0
        self._worker_stopping = True
        if self._worker_proc is None:
            self._reset_capture_ui()
            return
        self.device_dialog.disconnect_btn.setEnabled(False)
        stop_file = self._worker_output / "stop.request"
        try:
            stop_file.parent.mkdir(parents=True, exist_ok=True)
            stop_file.write_text("stop", encoding="utf-8")
        except OSError:
            pass
        if not self._worker_proc.waitForFinished(6500):
            self._worker_proc.kill()
            self._worker_proc.waitForFinished(1200)
        self._worker_proc = None
        self._reset_capture_ui()
        self.append_log("已断开并释放相机。")

    def _reset_capture_ui(self):
        self.device_dialog.connect_btn.setEnabled(True)
        self.device_dialog.disconnect_btn.setEnabled(False)
        self._set_badge(self.backend_badge, self._tr("后端 未连接", "Backend Idle"), "idle")
        self._set_badge(self.cam_badge, self._tr("相机 未连接", "Camera Idle"), "idle")

    def _on_worker_output(self):
        if self._worker_proc is None:
            return
        data = bytes(self._worker_proc.readAllStandardOutput()).decode("utf-8", "replace")
        for line in data.splitlines():
            if line.strip():
                self.append_log(line.strip())

    def _on_worker_finished(self, exit_code, _exit_status):
        self._worker_proc = None
        if self._closing or self._worker_stopping:
            self._reset_capture_ui()
            return

        stats = S.read_json(self._worker_output / "live_stats.json") or S.read_json(self._worker_output / "stats.json")
        reason = str(stats.get("capture_failure_reason") or "")
        cap_state = str(stats.get("capture_state") or "")
        err_msg = str(stats.get("error") or "")
        prod, native_err = S.native_diagnostic(self._worker_output)
        if native_err and not err_msg:
            err_msg = native_err
        if not reason and "协商失败" in err_msg:
            reason = "stream_negotiation_failed"

        self.append_log(f"采集进程退出（代码 {exit_code} · {reason or 'unknown'}）：{err_msg}")
        if not S.can_retry_capture(exit_code, reason, cap_state) or self._worker_retries >= 60:
            self._reset_capture_ui()
            return

        delay = S.capture_retry_delay_ms(self._worker_retries)
        self._worker_retries += 1
        self.device_dialog.connect_btn.setEnabled(False)
        self.device_dialog.disconnect_btn.setEnabled(True)
        self._set_badge(self.cam_badge, "相机 重试中", "warn")
        tip = f"{err_msg or '相机未就绪'} · {delay // 1000} 秒后第 {self._worker_retries} 次重试"
        if prod:
            tip = f"[{prod}] {tip}"
        self.append_log(tip)
        self._retry_timer.start(delay)

    def _on_retry_timeout(self):
        if not self._closing and not self._worker_stopping:
            self.start_capture()

    # ---------------- 真实帧刷新（同时支持本机 PNG 与共享内存 mmap） ----------------

    def _fresh_file(self, *paths):
        """按候选顺序返回本次采集启动之后更新过的首个文件及其修改时间。"""
        for path in paths:
            try:
                if path.is_file():
                    mt = path.stat().st_mtime_ns
                    if mt >= self._capture_started_ns:
                        return path, mt
            except OSError:
                pass
        return None, 0

    def _on_tick(self):
        if self._worker_proc is None:
            return
        folder = self._worker_output

        # 1) 优先尝试零拷贝共享内存预览（支持 30 FPS 流畅刷新，BGR24 格式）
        mmap_path, _ = self._fresh_file(folder / "preview.mmap")
        frame = S.mmap_frame(mmap_path, self._last_mmap_ver) if mmap_path else None
        if frame is not None:
            w, h, stride, ver, payload = frame
            self._last_mmap_ver = ver
            qimg = G.QImage(payload, w, h, stride, G.QImage.Format_BGR888).copy()
            if w == 1280:
                self._last_raw_image = qimg.copy(0, 0, 640, 480)
                self._last_depth_image = qimg.copy(640, 0, 640, 480)
            else:
                self._last_raw_image = qimg
                self._last_depth_image = G.QImage()
        else:
            # 2) 本机采集模式输出 latest_preview.png + latest_depth.png（校验完整 PNG 尾标识避免半帧报错）
            ir_path = folder / "latest_preview.png"
            if ir_path.is_file():
                try:
                    mt = ir_path.stat().st_mtime_ns
                    if mt >= self._capture_started_ns and mt != self._last_preview_mtime:
                        raw_bytes = ir_path.read_bytes()
                        if raw_bytes.endswith(b"IEND\xaeB`\x82"):
                            loaded = G.QImage.fromData(raw_bytes, "PNG")
                            if not loaded.isNull():
                                self._last_preview_mtime = mt
                                self._last_raw_image = loaded
                except OSError:
                    pass
            dep_path = folder / "latest_depth.png"
            if dep_path.is_file():
                try:
                    mt = dep_path.stat().st_mtime_ns
                    if mt >= self._capture_started_ns and mt != self._last_depth_mtime:
                        raw_bytes = dep_path.read_bytes()
                        if raw_bytes.endswith(b"IEND\xaeB`\x82"):
                            loaded = G.QImage.fromData(raw_bytes, "PNG")
                            if not loaded.isNull():
                                self._last_depth_mtime = mt
                                self._last_depth_image = loaded
                except OSError:
                    pass

        kp_path, kp_mt = self._fresh_file(folder / "latest_keypoints.json", folder / "keypoints.json")
        stats_path, stats_mt = self._fresh_file(folder / "live_stats.json", folder / "stats.json")
        kp = S.read_json(kp_path) if kp_path and kp_mt != self._last_kp_mtime else None
        stats = S.read_json(stats_path) if stats_path and (kp or stats_mt != self._last_stats_mtime) else None

        if not self._last_raw_image.isNull():
            self._notify_connected_once()
            display_img = draw_skeleton_overlay(
                self._last_raw_image,
                kp or self._last_keypoints,
                conf_threshold=self._conf_threshold,
                face_mode=self._face_mode,
                mirror=self._mirror_x,
            )
            self.main_viewport.set_image(display_img)
        if not self._last_depth_image.isNull():
            self.drawer_depth_view.set_image(self._last_depth_image)

        if kp:
            self._last_kp_mtime = kp_mt
            if stats:
                self._last_stats_mtime = stats_mt
            self.apply_keypoints_frame(kp, stats=stats or self._last_stats)
        elif stats:
            self._last_stats_mtime = stats_mt
            self._apply_stats_only(stats)

    def _apply_stats_only(self, stats):
        self._last_stats = stats
        provider = str(stats.get("execution_provider") or stats.get("provider") or "")
        if "CUDA" in provider or "Dml" in provider or "DirectML" in provider:
            self._set_badge(self.exec_badge, self._tr("算力 GPU", "GPU Active"), "good")
        elif "CPU" in provider:
            self._set_badge(self.exec_badge, self._tr("算力 CPU回退", "CPU Fallback"), "ok")
        fps_val = float(stats.get("body_updates_hz") or stats.get("fps") or 0.0)
        if fps_val > 0:
            self._set_badge(self.fps_badge, f"{fps_val:.0f} fps", "ok")
        if stats.get("capture_state") == "streaming":
            self._set_badge(self.cam_badge, self._tr("相机 在线", "Camera Live"), "good")
            self._set_badge(self.backend_badge, self._tr("后端 运行中", "Backend Running"), "good")
            if self._worker_proc is not None:
                self._notify_connected_once()

    def apply_keypoints_frame(self, kp, stats=None):
        """解析一帧骨骼与深度数据，刷新角标、黑底骨骼与 17 行关节表。"""
        self._last_keypoints = kp
        self._last_stats = stats or {}
        self._processed_frames += 1
        stale = bool(kp.get("stale"))
        people = kp.get("people") or []
        hands = kp.get("hands21") or []
        seq = kp.get("sequence", 0)

        if not stale and people and self._worker_retries:
            self._worker_retries = 0
            self.append_log("相机已恢复，重试计数清零")

        body_pts = 0
        if people:
            pose17, _ = extract_pose17(people[0])
            body_pts = sum(1 for row in pose17 if len(row) >= 4 and row[3] >= self._conf_threshold)
        hand_pts = sum(len(h.get("points") or []) for h in hands)

        fps_val = float((stats or {}).get("body_updates_hz") or (stats or {}).get("fps") or (stats or {}).get("capture_hz") or 0.0)
        ms_val = float((stats or {}).get("inference_ms") or (stats or {}).get("model_ms") or 0.0)
        self._last_infer_ms = ms_val
        self._capture_restarts = int((stats or {}).get("capture_restarts") or self._capture_restarts)
        provider = str((stats or {}).get("execution_provider") or (stats or {}).get("provider") or "")
        self._sensor_temp = str((stats or {}).get("temperature") or "--")

        self._set_badge(self.body_badge, self._tr(f"骨骼 {body_pts}/17", f"Body {body_pts}/17"), "good" if body_pts > 0 else "idle")
        self._set_badge(
            self.hand_badge,
            self._tr(f"手指 {len(hands)}手/{hand_pts}点" if hands else "手指 0", f"Hands {len(hands)}/{hand_pts}" if hands else "Hands 0"),
            "ok" if hands else "idle",
        )
        self._set_badge(self.fps_badge, f"{fps_val:.0f} fps" if fps_val else "-- fps", "ok" if fps_val else "idle")
        if "CUDA" in provider or "Dml" in provider or "DirectML" in provider:
            self._set_badge(self.exec_badge, self._tr("算力 GPU", "GPU Active"), "good")
        elif provider:
            self._set_badge(
                self.exec_badge,
                self._tr(
                    "算力 CPU回退" if self.device_dialog.exec_combo.currentIndex() == 0 else "算力 CPU",
                    "CPU Fallback" if self.device_dialog.exec_combo.currentIndex() == 0 else "CPU",
                ),
                "ok",
            )

        if self._worker_proc is not None:
            self._set_badge(
                self.cam_badge,
                self._tr("相机 在线" if not stale else "相机 停帧", "Camera Live" if not stale else "Camera Stale"),
                "good" if not stale else "warn",
            )
            self._set_badge(self.backend_badge, self._tr("后端 运行中", "Backend Running"), "good")
            if not stale:
                self._notify_connected_once()

        self.main_viewport.set_hud_text(
            f"Frame {seq} · 17-pt {ms_val:.0f} ms · {'Live' if not stale else 'Waiting'}"
            if self._lang == "en"
            else f"帧 {seq} · 17点骨骼 {ms_val:.0f} ms · {'在线' if not stale else '等待目标'}"
        )

        skel_img = render_skeleton_image(
            kp,
            conf_threshold=self._conf_threshold,
            face_mode=self._face_mode,
            mirror=self._mirror_x,
        )
        self.drawer_skel_view.set_image(skel_img)

        self._refresh_joint_table(kp)
        if self._roi_editing:
            self._refresh_roi_hint()

    def _refresh_joint_table(self, kp):
        people = (kp or {}).get("people") or []
        if not people:
            return
        pose, ranges = extract_pose17(people[0])
        verified = bool((kp.get("sdk_range") or {}).get("scale_verified"))
        angle_map = compute_joint_angles(pose)

        rows = []
        for idx, row in enumerate(pose[:17]):
            name = BODY17_NAMES[idx] if idx < len(BODY17_NAMES) else f"关节 {idx}"
            conf = float(row[3]) if len(row) >= 4 else 0.0
            vis_str = f"{conf:.2f}"
            rng = ranges[idx] if idx < len(ranges) else {}
            if isinstance(rng, dict) and rng.get("valid"):
                raw_v = rng.get("raw_value", 0)
                meters = rng.get("meters")
                dist_str = f"{raw_v} (~{meters * 100:.1f}cm{'*' if not verified else ''})" if meters is not None else str(raw_v)
                status_str = "正常"
            else:
                dist_str = "--"
                status_str = range_reason_text(rng.get("reason") if isinstance(rng, dict) else "missing")
            ang_str = angle_map.get(name, "")
            px = float(row[0]) if len(row) >= 2 else 0.0
            py = float(row[1]) if len(row) >= 2 else 0.0
            rows.append((name, vis_str, dist_str, status_str, ang_str, f"{px:.1f}", f"{py:.1f}"))

        self._last_joint_rows = rows
        selected_row = self.joint_table.currentRow()
        self.joint_table.blockSignals(True)
        self.joint_table.setRowCount(len(rows))
        for r_idx, r in enumerate(rows):
            for c_idx in range(5):
                item = self.joint_table.item(r_idx, c_idx)
                if item is None:
                    item = W.QTableWidgetItem(r[c_idx])
                    self.joint_table.setItem(r_idx, c_idx, item)
                else:
                    item.setText(r[c_idx])
        if 0 <= selected_row < len(rows):
            self.joint_table.selectRow(selected_row)
        self.joint_table.blockSignals(False)

    def _on_joint_selected(self):
        row = self.joint_table.currentRow()
        if row < 0 or row >= len(self._last_joint_rows):
            self.main_viewport.set_highlight(None)
            return
        px = float(self._last_joint_rows[row][5]) / 640.0
        py = float(self._last_joint_rows[row][6]) / 480.0
        pt = (max(0.0, min(1.0, px)), max(0.0, min(1.0, py)))
        self.main_viewport.set_highlight(pt)

    def _on_viewport_hover(self, nx, ny, cx, cy):
        text = S.probe_depth_raw(self._worker_output / "latest_depth16.raw", nx, ny, self._depth_scale_m)
        if not text:
            self.probe_label.hide()
            return
        self.probe_label.setText(text)
        self.probe_label.adjustSize()
        self.probe_label.move(cx + 14, cy + 10)
        self.probe_label.show()
        self.probe_label.raise_()

    def _on_viewport_leave(self):
        self.probe_label.hide()

    def export_joint_csv(self):
        if not self._last_joint_rows:
            self.append_log("本帧还没有 17 点关节数据可导出")
            W.QMessageBox.information(
                self,
                self._tr("导出本帧数据", "Export CSV"),
                self._tr("当前还没有识别到 17 点人体关节数据，请先连接相机并站到画面前。", "No 17-point skeleton data yet. Connect camera first."),
            )
            return None
        self._output_dir.mkdir(parents=True, exist_ok=True)
        target = self._output_dir / f"joint17_data_{time.strftime('%Y%m%d_%H%M%S')}.csv"
        with target.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["关节", "可见性", "距离(原始→按毫米换算)", "状态", "角度(平=图像平面角)", "X像素", "Y像素"])
            for row in self._last_joint_rows:
                writer.writerow(row)
        self.append_log(f"已导出本帧关节数据：{target}")
        return target

    def export_result_json(self):
        if not self._last_keypoints:
            W.QMessageBox.information(
                self,
                self._tr("保存结果", "Save Result"),
                self._tr("当前还没有关键点结果可保存。", "No keypoint results available yet."),
            )
            return None
        self._output_dir.mkdir(parents=True, exist_ok=True)
        target = self._output_dir / f"keypoints_{time.strftime('%Y%m%d_%H%M%S')}.json"
        target.write_text(json.dumps(self._last_keypoints, ensure_ascii=False, indent=2), encoding="utf-8")
        self.append_log(f"已保存当前结果：{target}")
        return target

    def save_snapshot(self):
        img = self.main_viewport.image()
        if img.isNull():
            self.append_log("当前没有可保存的画面")
            W.QMessageBox.information(
                self,
                self._tr("保存当前画面", "Save Snapshot"),
                self._tr("当前视窗还没有画面，请先连接设备。", "Viewport is empty. Connect camera first."),
            )
            return None
        target_dir = self._worker_output if self._worker_proc else self._output_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / f"snapshot_{time.strftime('%H%M%S')}.png"
        img.save(str(target), "PNG")
        self.append_log(f"已保存画面：{target}")
        W.QMessageBox.information(
            self,
            self._tr("保存成功", "Snapshot Saved"),
            self._tr(f"当前画面已保存到：\n{target}", f"Saved snapshot to:\n{target}"),
        )
        return target

    def toggle_recording(self):
        self._recording = not self._recording
        ctrl = self._worker_output / "record_control.txt"
        ctrl.parent.mkdir(parents=True, exist_ok=True)
        ctrl.write_text("on" if self._recording else "off", encoding="utf-8")
        self.record_btn.setText(
            self._tr("■ 停止录制" if self._recording else "● 开始录制", "■ Stop Rec" if self._recording else "● Start Rec")
        )
        self.record_btn.setStyleSheet(
            "background-color: #9F1239; color: #FFFFFF; border: 1px solid #F43F5E; border-radius: 4px; padding: 4px 10px;"
            if self._recording
            else ""
        )
        self._set_badge(
            self.record_badge,
            self._tr("录制中" if self._recording else "未录制", "Recording" if self._recording else "Not Rec"),
            "err" if self._recording else "idle",
        )
        self.append_log("开始录制会话" if self._recording else "已停止录制")

    # ---------------- ROI 编辑 ----------------

    def toggle_roi_edit(self):
        self._roi_editing = not self._roi_editing
        self.roi_btn.setText(
            self._tr("ROI 编辑中" if self._roi_editing else "ROI 编辑", "ROI Editing" if self._roi_editing else "ROI Edit")
        )
        self.roi_btn.setProperty("active", self._roi_editing)
        self.roi_btn.style().unpolish(self.roi_btn)
        self.roi_btn.style().polish(self.roi_btn)
        self.main_viewport.set_roi_editing(self._roi_editing)
        self.roi_panel.setVisible(self._roi_editing)
        if self._roi_editing:
            cfg = S.load_roi_config()
            self.roi_min_frames.setValue(cfg["min_frames"])
            self.roi_grace.setValue(cfg["grace_seconds"])
            self.main_viewport.set_roi_regions(cfg["regions"])
            self._refresh_roi_hint()
            self._position_roi_panel()

    def _save_roi(self):
        regions = self.main_viewport.roi_regions()
        S.save_roi_config(regions, self.roi_min_frames.value(), self.roi_grace.value())
        self.append_log(f"ROI 已保存 {len(regions)} 个区域 → config/roi.json")

    def _clear_roi(self):
        self.main_viewport.clear_all_roi()
        S.save_roi_config([], self.roi_min_frames.value(), self.roi_grace.value())
        self.append_log("ROI 已清空并写入空配置")

    def _on_roi_changed(self, regions):
        S.save_roi_config(regions, self.roi_min_frames.value(), self.roi_grace.value())
        self._refresh_roi_hint()

    def _refresh_roi_hint(self):
        n = len(self.main_viewport.roi_regions())
        if self._lang == "en":
            mode_tip = "Drag rect" if self.main_viewport.roi_draw_mode() == "rect" else "Click poly"
            sel = self.main_viewport.selected_roi_name()
            self.roi_hint_lbl.setText(f"{n} zone(s) · {mode_tip}" + (f" · {sel}" if sel else ""))
        else:
            mode_tip = "拖拽画矩形" if self.main_viewport.roi_draw_mode() == "rect" else "点选顶点·双击闭合"
            sel = self.main_viewport.selected_roi_name()
            live = ""
            if isinstance(self._last_keypoints, dict):
                roi_info = self._last_keypoints.get("roi")
                if isinstance(roi_info, dict) and roi_info.get("text") and roi_info.get("text") != "无 ROI":
                    live = f" · 当前 {roi_info['text']}"
            self.roi_hint_lbl.setText(f"区域 {n} 个{live} · {mode_tip}" + (f" · 已选 {sel}" if sel else ""))
        self._position_roi_panel()

    # ---------------- 诊断、日志与标注入口 ----------------

    def _diagnostics_text(self):
        d = self.device_dialog
        devs = S.ms01_devices()
        pid = self._worker_proc.processId() if self._worker_proc is not None else 0
        people_cnt = len((self._last_keypoints or {}).get("people") or [])
        hands_list = (self._last_keypoints or {}).get("hands21") or []
        finger_cnt = sum(len(h.get("points") or []) for h in hands_list)
        body_cnt = 0
        if people_cnt:
            pose, _ = extract_pose17((self._last_keypoints or {}).get("people", [{}])[0])
            body_cnt = sum(1 for row in pose if len(row) >= 4 and row[3] >= self._conf_threshold)
        fps_val = float(self._last_stats.get("body_updates_hz") or self._last_stats.get("fps") or 0.0)
        provider = str(self._last_stats.get("execution_provider") or d.exec_combo.currentText())
        if self._lang == "en":
            rec_state = "Recording" if self._recording else "Idle"
            lines = [
                f"Workspace     {S.REPO}",
                f"USB Camera    {'Detected VID_1D6B&PID_0102' if devs else 'Not found (check USB)'}",
                *(f"              · {item}" for item in devs),
                f"Capture       {'Running pid=' + str(pid) if pid else 'Idle'}",
                f"Output Dir    {self._worker_output}",
                "",
                f"Frames        {self._processed_frames}        Rate {fps_val:.1f} fps",
                f"Latency       {self._last_infer_ms:.0f} ms",
                f"People / Pose {people_cnt} / {body_cnt}/17      Hands {len(hands_list)} / {finger_cnt} pts",
                f"Restarts      {self._capture_restarts}",
                f"Recording     {rec_state}      Sessions {self._output_dir / 'sessions'}",
                "",
                f"Compute       {provider}",
                f"Body Model    {d.body_model_combo.currentText()}",
                f"Hand Model    {d.hand_model_combo.currentText()}",
                f"Profile       {d.perf_combo.currentText()}",
            ]
        else:
            rec_state = "录制中" if self._recording else "未运行"
            lines = [
                f"程序目录      {S.REPO}",
                f"相机枚举      {'已枚举 VID_1D6B&PID_0102' if devs else '未枚举（检查 USB / 驱动）'}",
                *(f"              · {item}" for item in devs),
                f"采集          {'运行中 pid=' + str(pid) if pid else '未运行'}",
                f"输出目录      {self._worker_output}",
                "",
                f"已处理帧      {self._processed_frames}        显示 {fps_val:.1f} fps",
                f"推理耗时      {self._last_infer_ms:.0f} ms",
                f"人数 / 骨骼   {people_cnt} / {body_cnt}/17      手 {len(hands_list)} / {finger_cnt} 点",
                f"采集重开      {self._capture_restarts} 次",
                f"会话录制      {rec_state}      会话目录 {self._output_dir / 'sessions'}",
                "",
                f"执行算力      {provider}",
                f"人体模型      {d.body_model_combo.currentText()}",
                f"手部模型      {d.hand_model_combo.currentText()}",
                f"性能档位      {d.perf_combo.currentText()}",
            ]
        return "\n".join(lines)

    def _refresh_device_page(self, force=False):
        if force or self.page_stack.currentIndex() == self.DEVICE_TAB:
            self.device_status_lbl.setText(self._diagnostics_text())

    def _copy_diagnostics(self):
        W.QApplication.clipboard().setText(self._diagnostics_text())
        self.append_log("诊断信息已复制到剪贴板")

    def append_log(self, text):
        stamp = time.strftime("%H:%M:%S")
        line = f"[{stamp}] {text}"
        self.log_box.appendPlainText(line)
        if self._log_window_box is not None:
            self._log_window_box.appendPlainText(line)

    def _open_folder(self, folder):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(folder))

    def _launch_legacy_annotator(self):
        legacy_ui = self._runtime_dir / "app" / "StationUI.exe"
        if legacy_ui.is_file():
            subprocess.Popen([str(legacy_ui)], cwd=str(legacy_ui.parent))
            self.append_log(f"已打开标注窗口：{legacy_ui}")
        else:
            W.QMessageBox.information(self, "标注与训练", f"未找到独立标注工具：\n{legacy_ui}")

    def _capture_to_annotation(self):
        if self._last_raw_image.isNull():
            W.QMessageBox.information(self, "提示", "当前还没有红外画面可抓取。")
            return
        target_dir = self._output_dir / "annotation_captures"
        target_dir.mkdir(parents=True, exist_ok=True)
        img_path = target_dir / f"ir_{time.strftime('%Y%m%d_%H%M%S')}.png"
        self._last_raw_image.save(str(img_path))
        self.append_log(f"已抓取当前画面到标注目录：{img_path}")

    def _open_training_studio(self):
        path = Path(S.training_studio_path())
        if path.is_dir():
            self._open_folder(path)
        else:
            W.QMessageBox.information(self, "标注", f"未找到标注工作台：\n{path}")

    def _open_training_guide(self):
        guide = Path(S.training_studio_path()) / "教程.md"
        if guide.is_file() and os.name == "nt":
            os.startfile(str(guide))
        else:
            W.QMessageBox.information(self, "标注", f"未找到教程：{guide}")

    # ---------------- 截图导出与关闭 ----------------

    def export_screenshots(self, out_dir):
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        self._select_rail(self.LIVE_TAB)
        W.QApplication.processEvents()
        self.grab().save(str(out_dir / "qt-parity-ui.png"))
        self._select_rail(self.DEVICE_TAB)
        W.QApplication.processEvents()
        self.grab().save(str(out_dir / "qt-parity-device-page.png"))
        self._select_rail(self.REPLAY_TAB)
        W.QApplication.processEvents()
        self.grab().save(str(out_dir / "qt-parity-replay.png"))
        self._select_rail(self.LIVE_TAB)
        self.device_dialog.populate_devices()
        self.device_dialog.show()
        W.QApplication.processEvents()
        self.device_dialog.grab().save(str(out_dir / "qt-parity-device.png"))
        self.device_dialog.hide()
        W.QApplication.processEvents()

    def closeEvent(self, event):
        self._closing = True
        self._tick.stop()
        self._dev_tick.stop()
        self.cancel_capture_retry()
        self.disconnect_capture()
        super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser(description="泰合 TH-MS03 Qt 上位机")
    parser.add_argument("--screenshot-dir", help="导出主界面与连接设备弹窗截图后自动退出")
    args = parser.parse_args()

    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Taihe.THMS03.Workstation")
        except Exception:
            pass
    C.QCoreApplication.setAttribute(C.Qt.AA_EnableHighDpiScaling, True)
    app = W.QApplication(sys.argv)
    app.setWindowIcon(_load_window_icon())
    app.setFont(G.QFont("Microsoft YaHei", 9))
    win = StationMainWindow()
    win.show()
    if args.screenshot_dir:
        win.export_screenshots(args.screenshot_dir)
        return 0
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
