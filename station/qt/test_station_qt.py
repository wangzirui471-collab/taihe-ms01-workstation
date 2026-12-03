"""Qt 上位机 17 点骨骼、立体科技布局、回放闭环、镜像同步及全量防回归验证。"""

import importlib.util
import json
import os
from pathlib import Path
import re
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PyQt5 import QtGui as G, QtWidgets as W

QT_DIR = Path(__file__).resolve().parent
if str(QT_DIR) not in sys.path:
    sys.path.insert(0, str(QT_DIR))

import main as M
import renderer as R
from replay_view import ReplayPageWidget
import session as S


def _sample_17pt_frame():
    """构造 17 点协议样本帧，用于验证前端解析、表格填充与叠加绘制。"""
    pose = [[0.0, 0.0, 0.0, 0.0] for _ in range(17)]
    pose[0] = [320.0, 96.0, -0.1, 0.95]
    pose[5] = [270.0, 160.0, -0.1, 0.92]
    pose[6] = [370.0, 160.0, -0.1, 0.92]
    pose[7] = [245.0, 225.0, -0.1, 0.90]
    pose[9] = [230.0, 285.0, -0.1, 0.89]
    ranges = [
        {"valid": True, "raw_value": 1240, "meters": 1.24, "reason": "ok"} if p[3] > 0 else
        {"valid": False, "raw_value": 0, "meters": None, "reason": "low_2d_visibility"}
        for p in pose
    ]
    hand_pts = [[230.0 + i, 285.0 - i, 0.0] for i in range(21)]
    return {
        "sequence": 12,
        "stale": False,
        "sdk_range": {"scale_verified": False},
        "people": [{"id": 1, "pose17": pose, "range17": ranges}],
        "hands21": [{"id": 1, "person_id": 1, "handedness": "Right", "points": hand_pts, "point_scores": [0.9] * 21}],
    }


class StationQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])

    def test_no_mock_and_s02_logo_assets_exist(self):
        self.assertFalse(hasattr(R, "generate_mock_keypoints"))
        for fname in ("main.py", "renderer.py", "session.py", "replay_view.py"):
            text = (QT_DIR / fname).read_text(encoding="utf-8")
            self.assertNotIn("--mock", text)
            self.assertNotIn("generate_mock_keypoints", text)
        self.assertTrue((QT_DIR / "assets" / "logo_th.png").is_file())
        self.assertTrue((QT_DIR / "assets" / "logo_th.ico").is_file())

    def test_17pt_layout_no_device_page_gpu_default_and_compact_device_dialog(self):
        win = M.StationMainWindow()
        try:
            self.assertIn("TH-MS03", win.windowTitle())
            self.assertFalse(hasattr(win, "bottom_status"))
            self.assertFalse(hasattr(win, "device_page"))
            self.assertFalse(hasattr(win, "_dev_tick"))
            expected_badge = "骨骼 --/21" if S.BODY_MODELS[win._last_body_choice][0] == "rtmpose26" else "骨骼 --/17"
            self.assertEqual(win.body_badge.text(), expected_badge)
            self.assertEqual(win._tick.interval(), 16)
            self.assertEqual(win.page_stack.count(), 3)
            self.assertEqual(len(win.rail_buttons), 6)
            self.assertEqual(win.drawer_mode_combo.count(), 4)
            self.assertEqual(win.drawer_stack.currentIndex(), 0)
            win.drawer_mode_combo.setCurrentIndex(2)
            self.assertEqual(win.drawer_stack.currentIndex(), 2)
            win.drawer_mode_combo.setCurrentIndex(0)

            d = win.device_dialog
            self.assertEqual(d.windowTitle(), "连接设备")
            self.assertFalse(hasattr(d, "remote_edit"))
            self.assertFalse(hasattr(d, "token_edit"))
            self.assertTrue(hasattr(d, "device_combo"))
            self.assertEqual((d.width(), d.height()), (480, 385))
            self.assertEqual(d.exec_combo.currentIndex(), 0)
            self.assertIn("GPU", d.exec_combo.currentText())
        finally:
            win.close()

    def test_apply_17pt_frame_overlay_csv_and_worker_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            win = M.StationMainWindow()
            win._output_dir = Path(tmp)
            win._worker_output = Path(tmp)
            try:
                frame = _sample_17pt_frame()
                win.apply_keypoints_frame(
                    frame,
                    stats={"body_updates_hz": 25.0, "inference_ms": 18.0, "execution_provider": "CPUExecutionProvider"},
                )
                self.assertEqual(win.joint_table.rowCount(), 17)
                self.assertEqual(win.joint_table.item(0, 0).text(), "鼻尖")
                self.assertEqual(win.joint_table.item(7, 4).text(), "173°平")
                self.assertIn("/17", win.body_badge.text())
                self.assertIn("CPU回退", win.exec_badge.text())

                raw_ir = G.QImage(640, 480, G.QImage.Format_RGB888)
                raw_ir.fill(G.QColor(20, 20, 20))
                drawn = R.draw_skeleton_overlay(raw_ir, frame)
                self.assertNotEqual(drawn.pixelColor(0, 0), drawn.pixelColor(270, 160))

                csv_path = win.export_joint_csv()
                self.assertIsNotNone(csv_path)
                self.assertTrue(csv_path.is_file())
                self.assertIn("鼻尖", csv_path.read_text(encoding="utf-8-sig"))
            finally:
                win.close()

        if (S.ARCHIVE_RUNTIME / "runtime" / "python.exe").is_file():
            exe, argv, env_add = S.worker_command(
                S.ARCHIVE_RUNTIME, "local", Path(tempfile.gettempdir()) / "out", 0, "auto", "", "",
                body_key="yolo_coco", hand_key="off",
            )
            self.assertIn("--pose-scale", argv)
            self.assertNotIn("--scale", argv)
            self.assertIn("--raw-preview", argv)
            self.assertIn("--preview-fps", argv)
            self.assertEqual(argv[argv.index("--preview-fps") + 1], "30")
            self.assertEqual(env_add["MS01_EXECUTION_PROVIDER"], "auto")

    def test_mirror_and_live_rotate180_flip_base_skeleton_and_highlight(self):
        img = G.QImage(640, 480, G.QImage.Format_RGB888)
        img.fill(G.QColor(0, 0, 0))
        painter = G.QPainter(img)
        # 左上角涂白，人物站在左侧 (x=160, y=120)
        painter.fillRect(0, 0, 320, 240, G.QColor(235, 235, 235))
        painter.end()

        pose = [[160.0, 120.0, 0.0, 0.95] for _ in range(17)]
        kp = {"sequence": 1, "people": [{"pose17": pose, "range17": [{"valid": True, "raw_value": 1500, "meters": 1.5}] * 17}], "hands21": []}

        # 仅水平镜像：白色区域与关节点应同步翻到右侧 (480, 120)
        mir = R.draw_skeleton_overlay(img, kp, conf_threshold=0.5, mirror=True, rotate_180=False)
        self.assertLess(G.QColor(mir.pixel(60, 60)).red(), 30)
        self.assertGreater(G.QColor(mir.pixel(580, 60)).red(), 200)
        self.assertGreater(G.QColor(mir.pixel(480, 120)).green(), 150)

        # 实时 180 度额外旋转：左上翻到右下 (480, 360)
        rot = R.draw_skeleton_overlay(img, kp, conf_threshold=0.5, mirror=False, rotate_180=True)
        self.assertLess(G.QColor(rot.pixel(60, 60)).red(), 30)
        self.assertGreater(G.QColor(rot.pixel(580, 420)).red(), 200)
        self.assertGreater(G.QColor(rot.pixel(480, 360)).green(), 150)

        win = M.StationMainWindow()
        try:
            win.act_mirror.trigger()
            self.assertTrue(win._mirror_x)
            win.apply_keypoints_frame(kp, stats={"fps": 25})
            win.joint_table.selectRow(0)
            win._on_joint_selected()
            self.assertAlmostEqual(win.main_viewport._highlight[0], 0.75, places=2)
            self.assertAlmostEqual(win.main_viewport._highlight[1], 0.25, places=2)
            win.act_rot.trigger()
            self.assertEqual(win._rotate_deg, 0)
            win.act_rot.trigger()
            self.assertEqual(win._rotate_deg, 180)
        finally:
            win.close()

    def test_replay_real_session_reader_and_duration(self):
        spec = importlib.util.spec_from_file_location("sr_mod_test", QT_DIR.parent / "python" / "session_recorder.py")
        sr_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sr_mod)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rec = sr_mod.SessionRecorder(root / "sessions", source="test")
            sdir = rec.start()
            try:
                ir = np.full((480, 640), 120, dtype=np.uint8)
                dep = np.full((480, 640), 1400, dtype=np.uint16)
                frame = _sample_17pt_frame()
                for i in range(4):
                    rec.write(i + 1, ir, depth16=dep, keypoints=frame, people=1)
                    time.sleep(0.05)
            finally:
                rec.stop("test")

            manifest = json.loads((sdir / "session.json").read_text(encoding="utf-8"))
            self.assertGreater(manifest.get("duration_s", 0.0), 0.0)

            rp = ReplayPageWidget(lambda: root)
            try:
                rp.resize(840, 540)
                rp.refresh_sessions()
                self.assertEqual(rp.session_table.rowCount(), 1)
                self.assertNotEqual(rp.session_table.item(0, 2).text(), "00:00.0")
                self.assertIsNotNone(rp._reader)
                self.assertEqual(len(rp._reader), 4)
                pix = rp.image_lbl.pixmap()
                self.assertIsNotNone(pix)
                self.assertFalse(pix.isNull())

                rp.set_language("en")
                self.assertIn("Frame 1/4", rp.info_lbl.text())
                rp._step_to(2)
                self.assertIn("Frame 3/4", rp.info_lbl.text())
            finally:
                rp._close_reader()

    def test_retry_policy_recording_guard_and_fullscreen_f9(self):
        self.assertTrue(S.can_retry_capture(3, "stream_negotiation_failed", "gave_up"))
        self.assertFalse(S.can_retry_capture(11, "device_not_found", "gave_up"))
        self.assertEqual(S.capture_retry_delay_ms(0), 2000)

        with tempfile.TemporaryDirectory() as tmp:
            win = M.StationMainWindow()
            win._output_dir = Path(tmp)
            win._worker_output = Path(tmp) / "hand_face_viewer"
            try:
                # 1. 未连接相机时不允许开始录制
                with patch.object(W.QMessageBox, "information") as info_box:
                    win.toggle_recording()
                    self.assertTrue(info_box.called)
                self.assertFalse(win._recording)
                self.assertEqual(win.record_badge.text(), "未录制")

                # 2. 未检测到相机时拦截启动
                with patch.object(win.device_dialog, "populate_devices", return_value=[]), \
                     patch.object(W.QMessageBox, "warning") as warn_box:
                    win.start_capture(from_retry=False)
                    self.assertTrue(warn_box.called)
                self.assertIsNone(win._worker_proc)

                # 3. 连接态录制并在断开时自动停止
                win._worker_proc = object()
                win.toggle_recording()
                self.assertTrue(win._recording)
                self.assertEqual((win._worker_output / "record_control.txt").read_text(encoding="utf-8"), "on")
                win._worker_proc = None
                win.disconnect_capture()
                self.assertFalse(win._recording)
                self.assertEqual((win._worker_output / "record_control.txt").read_text(encoding="utf-8"), "off")

                # 4. 全屏隐藏 ROI 面板且 F9 不弹抽屉，Esc 完整恢复
                win.show()
                W.QApplication.processEvents()
                win.toggle_roi_edit()
                W.QApplication.processEvents()
                self.assertTrue(win.roi_panel.isVisible())
                win.enter_viewport_fullscreen()
                W.QApplication.processEvents()
                self.assertFalse(win.roi_panel.isVisible())
                self.assertFalse(win.drawer_host.isVisible())
                win._on_f9_key()
                win._on_f9_key()
                W.QApplication.processEvents()
                self.assertFalse(win.drawer_host.isVisible())
                win._on_esc_key()
                W.QApplication.processEvents()
                self.assertFalse(win._viewport_fullscreen)
                self.assertTrue(win.roi_panel.isVisible())
                self.assertTrue(win.drawer_host.isVisible())
            finally:
                win._worker_proc = None
                win.close()

    def test_stale_frames_ignored_after_capture_start_and_pingpong_env_passed(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "files" / "outputs"
            viewer = out_dir / "hand_face_viewer"
            viewer.mkdir(parents=True)
            kp_file = viewer / "latest_keypoints.json"
            stats_file = viewer / "live_stats.json"
            kp_file.write_text(json.dumps(_sample_17pt_frame()), encoding="utf-8")
            stats_file.write_text(json.dumps({"capture_state": "streaming", "fps": 28.0}), encoding="utf-8")
            old_ts = 1_600_000_000
            os.utime(kp_file, (old_ts, old_ts))
            os.utime(stats_file, (old_ts, old_ts))

            win = M.StationMainWindow()
            try:
                win._output_dir = out_dir
                win._worker_output = viewer
                win._worker_proc = object()
                win._capture_started_ns = (old_ts + 100) * 1_000_000_000
                win._last_kp_mtime = 0
                win._last_stats_mtime = 0

                win._on_tick()
                self.assertEqual(win._processed_frames, 0)

                new_ts = old_ts + 200
                os.utime(kp_file, (new_ts, new_ts))
                os.utime(stats_file, (new_ts, new_ts))
                win._on_tick()
                self.assertEqual(win._processed_frames, 1)

                with patch.object(M.subprocess, "Popen") as popen:
                    win._open_pingpong()
                    self.assertTrue(popen.called)
                    kw = popen.call_args.kwargs
                    self.assertEqual(kw["env"]["MS01_PINGPONG_ROOT"], str(out_dir))
                    self.assertEqual(kw["env"]["MS01_PYTHON"], sys.executable)
            finally:
                win._worker_proc = None
                win.close()

    def test_english_zero_chinese_leak_roi_edge_and_qss_syntax(self):
        # 1. QSS 花括号配对检查
        qss = (QT_DIR / "style.qss").read_text(encoding="utf-8")
        self.assertEqual(qss.count("{"), qss.count("}"))

        # 2. load_roi_config 保留 0.0 且损坏文件不崩溃
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "roi.json"
            with patch.object(S, "roi_path", return_value=p):
                p.write_text('{"regions": [], "min_frames": 1, "grace_seconds": 0.0}', encoding="utf-8")
                cfg0 = S.load_roi_config()
                self.assertEqual(cfg0["grace_seconds"], 0.0)
                p.write_text('{"regions": [], "min_frames": "bad", "grace_seconds": "bad"}', encoding="utf-8")
                cfg_bad = S.load_roi_config()
                self.assertEqual((cfg_bad["min_frames"], cfg_bad["grace_seconds"]), (2, 1.5))

            raw_d = Path(tmp) / "latest_depth16.raw"
            raw_d.write_bytes(struct.pack("<H", 1500) * (640 * 480))
            probe_en = S.probe_depth_raw(raw_d, 0.5, 0.5, 0.0, lang="en")
            self.assertNotRegex(probe_en, r"[\u4e00-\u9fff]")

        # 3. 英文模式全组件零中文残留扫描 + sequence=None 安全显示
        zh_re = re.compile(r"[\u4e00-\u9fff]")
        win = M.StationMainWindow()
        try:
            win._set_language("en")
            frame = _sample_17pt_frame()
            frame["sequence"] = None
            win.apply_keypoints_frame(frame, stats={"fps": 25, "execution_provider": "CPUExecutionProvider"})
            W.QApplication.processEvents()
            self.assertNotIn("None", win.main_viewport._hud_text)

            with tempfile.TemporaryDirectory() as empty_tmp:
                win._output_dir = Path(empty_tmp)
                win.replay_page.refresh_sessions()

            leaks = []
            for root_w in (win, win.device_dialog, win._build_about_dialog(), win._build_connect_success_dialog()):
                for lbl in root_w.findChildren(W.QLabel):
                    if zh_re.search(lbl.text()):
                        leaks.append(("QLabel", lbl.text()))
                for btn in root_w.findChildren(W.QPushButton):
                    if zh_re.search(btn.text()):
                        leaks.append(("QPushButton", btn.text()))
                for cb in root_w.findChildren(W.QComboBox):
                    for i in range(cb.count()):
                        if zh_re.search(cb.itemText(i)):
                            leaks.append(("QComboBox", cb.itemText(i)))
                for tbl in root_w.findChildren(W.QTableWidget):
                    for r in range(tbl.rowCount()):
                        for c in range(tbl.columnCount()):
                            it = tbl.item(r, c)
                            if it and zh_re.search(it.text()):
                                leaks.append((f"Table[{r},{c}]", it.text()))
            self.assertEqual(leaks, [])
        finally:
            win.close()

    def test_rtmpose26_no_face_21pt_display_table_and_command(self):
        # 1. 模型就绪检查与命令行拼装
        if S.check_model_ready(S.ARCHIVE_RUNTIME, ("body26",)):
            exe, argv, _env = S.worker_command(
                S.ARCHIVE_RUNTIME, "local", Path(tempfile.gettempdir()) / "out", 0, "auto", "", "",
                body_key="rtmpose26", hand_key="rtmpose",
            )
            self.assertTrue(exe.endswith("python.exe"))
            self.assertIn("--pose-backend", argv)
            self.assertEqual(argv[argv.index("--pose-backend") + 1], "rtmpose26")
            self.assertIn("body26-models", argv[argv.index("--pose-model") + 1])

        # 2. 26 点数据包：上位机仅显示去掉 0-4 面部点后的 21 点（含 17 头部点与 20-25 脚部点）
        pose26 = [[0.0, 0.0, 0.0, 0.0] for _ in range(26)]
        # 脸部 0-4 有高置信度，也必须被完全隐藏不画、不入表
        for fi in range(5):
            pose26[fi] = [0.20 + fi * 0.01, 0.20, 0.0, 0.99]
        pose26[17] = [0.50, 0.14, 0.0, 0.96]  # 头部
        pose26[18] = [0.50, 0.25, 0.0, 0.95]  # 颈部
        pose26[19] = [0.50, 0.55, 0.0, 0.94]  # 骨盆
        pose26[5] = [0.42, 0.28, 0.0, 0.92]
        pose26[7] = [0.38, 0.42, 0.0, 0.91]
        pose26[9] = [0.36, 0.56, 0.0, 0.90]
        pose26[11] = [0.44, 0.55, 0.0, 0.92]
        pose26[20] = [0.44, 0.92, 0.0, 0.88]  # 左大趾
        pose26[24] = [0.48, 0.90, 0.0, 0.87]  # 左脚跟
        ranges26 = [{"valid": True, "raw_value": 1350, "meters": 1.35, "reason": "ok"} for _ in range(26)]
        frame26 = {
            "sequence": 99,
            "stale": False,
            "sdk_range": {"scale_verified": False},
            "people": [{"id": 1, "pose26": pose26, "range26": ranges26}],
            "hands21": [],
        }

        with tempfile.TemporaryDirectory() as tmp:
            win = M.StationMainWindow()
            win._output_dir = Path(tmp)
            win._worker_output = Path(tmp)
            try:
                win.apply_keypoints_frame(
                    frame26,
                    stats={"body_updates_hz": 30.0, "inference_ms": 14.0, "execution_provider": "CPUExecutionProvider"},
                )
                self.assertEqual(win.joint_table.rowCount(), 21)
                self.assertEqual(win.joint_table.item(0, 0).text(), "头部")
                self.assertEqual(win.joint_table.item(4, 0).text(), "左肘")
                self.assertEqual(win.joint_table.item(4, 4).text(), "172°平")
                self.assertIn("/21", win.body_badge.text())
                row_names = [win.joint_table.item(r, 0).text() for r in range(win.joint_table.rowCount())]
                for forbidden in ("鼻尖", "左眼", "右眼", "左耳", "右耳"):
                    self.assertNotIn(forbidden, row_names)
                self.assertIn("左脚跟", row_names)

                csv_path = win.export_joint_csv()
                self.assertIsNotNone(csv_path)
                self.assertIn("joint21_data_", csv_path.name)
                csv_text = csv_path.read_text(encoding="utf-8-sig")
                self.assertIn("头部", csv_text)
                self.assertNotIn("鼻尖", csv_text)

                # 绘制检验：即使 face_mode=2，0..4 脸部点区域(x≈128, y≈96)保持底色，17 头部点(x=320, y=67)被绘制
                raw_ir = G.QImage(640, 480, G.QImage.Format_RGB888)
                raw_ir.fill(G.QColor(15, 15, 15))
                drawn = R.draw_skeleton_overlay(raw_ir, frame26, conf_threshold=0.5, face_mode=2)
                self.assertEqual(G.QColor(drawn.pixel(128, 96)).green(), 15)
                self.assertGreater(G.QColor(drawn.pixel(320, 67)).green(), 150)

                # 英文模式下也全量显示 21 行英文关节点且无中文残留
                win._set_language("en")
                self.assertEqual(win.joint_table.item(0, 0).text(), "Head")
                self.assertIn("/21", win.body_badge.text())
            finally:
                win.close()


if __name__ == "__main__":
    unittest.main()
