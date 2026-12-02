"""Qt 上位机 17 点骨骼、默认 GPU 策略、精简连接弹窗、S02 标志及无模拟验证。"""

import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5 import QtGui as G, QtWidgets as W

QT_DIR = Path(__file__).resolve().parent
if str(QT_DIR) not in sys.path:
    sys.path.insert(0, str(QT_DIR))

import main as M
import renderer as R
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

    def test_17pt_layout_no_footer_gpu_default_and_compact_device_dialog(self):
        win = M.StationMainWindow()
        try:
            self.assertIn("TH-MS03", win.windowTitle())
            self.assertFalse(hasattr(win, "bottom_status"))
            self.assertEqual(win.body_badge.text(), "骨骼 --/17")
            self.assertEqual(win._tick.interval(), 16)
            self.assertEqual(win.page_stack.count(), 4)
            self.assertEqual(len(win.rail_buttons), 7)
            self.assertFalse(hasattr(win, "dual_viewport"))
            self.assertFalse(hasattr(win, "dual_toggle_btn"))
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
            self.assertEqual(d.height(), 365)
            # 默认选中 GPU 优先，且已去掉模型长文本与 Reboot 冗余按钮
            self.assertEqual(d.exec_combo.currentIndex(), 0)
            self.assertIn("GPU", d.exec_combo.currentText())
            self.assertFalse(hasattr(d, "model_hint"))
            self.assertFalse(hasattr(d, "reboot_btn"))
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

                # 在原始红外图上叠加 17 点骨骼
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

        # 验证 worker_command 传递 --pose-scale 与 MS01_EXECUTION_PROVIDER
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

    def test_retry_policy_missing_model_guard_and_roi_toolbar(self):
        self.assertTrue(S.can_retry_capture(3, "stream_negotiation_failed", "gave_up"))
        self.assertFalse(S.can_retry_capture(11, "device_not_found", "gave_up"))
        self.assertEqual(S.capture_retry_delay_ms(0), 2000)

        win = M.StationMainWindow()
        try:
            win._retry_timer.start(5000)
            win.disconnect_capture()
            self.assertFalse(win._retry_timer.isActive())

            win._body_ready = [True, False, True, True]
            win._last_body_choice = 0
            with patch.object(W.QMessageBox, "warning") as warn:
                win._on_body_model_changed(1)
                self.assertTrue(warn.called)
                self.assertEqual(win.device_dialog.body_model_combo.currentIndex(), 0)

            win.toggle_roi_edit()
            self.assertTrue(win._roi_editing)
            with tempfile.TemporaryDirectory() as tmp:
                with patch.object(S, "roi_path", return_value=Path(tmp) / "roi.json"):
                    win.main_viewport.set_roi_regions([{"name": "ROI 1", "points": [[0.1, 0.1], [0.4, 0.1], [0.4, 0.4]]}])
                    win._save_roi()
                    saved = json.loads((Path(tmp) / "roi.json").read_text(encoding="utf-8"))
                    self.assertEqual(len(saved["regions"]), 1)
        finally:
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
                self.assertEqual(win.body_badge.text(), "骨骼 --/17")

                new_ts = old_ts + 200
                os.utime(kp_file, (new_ts, new_ts))
                os.utime(stats_file, (new_ts, new_ts))
                win._on_tick()
                self.assertEqual(win._processed_frames, 1)
                win._on_tick()
                self.assertEqual(win._processed_frames, 1)

                with patch.object(M.subprocess, "Popen") as popen:
                    win._open_pingpong()
                    self.assertTrue(popen.called)
                    kw = popen.call_args.kwargs
                    self.assertEqual(kw["env"]["MS01_PINGPONG_ROOT"], str(out_dir))
                    self.assertEqual(kw["env"]["MS01_PYTHON"], sys.executable)

                pythonw = Path(tmp) / "pythonw.exe"
                console_py = Path(tmp) / "python.exe"
                pythonw.write_text("", encoding="utf-8")
                console_py.write_text("", encoding="utf-8")
                with patch.object(M.sys, "executable", str(pythonw)), patch.object(M.subprocess, "Popen") as popen:
                    win._open_pingpong()
                    kw = popen.call_args.kwargs
                    self.assertEqual(kw["env"]["MS01_PYTHON"], str(console_py))
            finally:
                win._worker_proc = None
                win.close()

    def test_connect_success_once_and_viewport_fullscreen_esc(self):
        win = M.StationMainWindow()
        try:
            win.resize(1080, 690)
            win.show()
            W.QApplication.processEvents()

            # 连接成功只提示一次，并自动收起连接弹窗
            win._suppress_connect_popup = True
            win.device_dialog.show()
            win._notify_connected_once()
            self.assertTrue(win._connect_notified)
            self.assertFalse(win.device_dialog.isVisible())
            logs_before = win.log_box.toPlainText().count("连接成功")
            win._notify_connected_once()
            self.assertEqual(win.log_box.toPlainText().count("连接成功"), logs_before)

            # 纯画布全屏：只留主视窗，Esc 完整恢复
            win.enter_viewport_fullscreen()
            W.QApplication.processEvents()
            self.assertTrue(win._viewport_fullscreen)
            for w in (win.top_header, win.menu_bar, win.status_row, win.left_rail, win.drawer_host):
                self.assertFalse(w.isVisible())
            self.assertTrue(win.main_viewport.isVisible())
            win._on_esc_key()
            W.QApplication.processEvents()
            self.assertFalse(win._viewport_fullscreen)
            for w in (win.top_header, win.menu_bar, win.status_row, win.left_rail, win.drawer_host):
                self.assertTrue(w.isVisible())
        finally:
            win.close()

    def test_full_bilingual_switch_roi_panel_and_about_dialog(self):
        win = M.StationMainWindow()
        try:
            win.resize(1080, 690)
            win.show()
            W.QApplication.processEvents()

            win._set_language("en")
            self.assertIn("IR Station", win.windowTitle())
            self.assertEqual(win.file_menu.title(), "File")
            self.assertEqual(win.rail_buttons[0].text(), "Live View")
            self.assertEqual(win.rail_buttons[6].text(), "Ping-Pong")
            self.assertEqual(win.device_dialog.windowTitle(), "Connect Device")
            self.assertEqual(win.replay_page.title_lbl.text(), "Recorded Sessions")
            self.assertEqual(win.drawer_mode_combo.itemText(0), "Joint Data")
            self.assertEqual(win.quick_connect_btn.text(), "Connect")
            self.assertEqual(win.joint_table.horizontalHeaderItem(0).text(), "Joint")

            # 切到英文后点击左侧导航按钮仍能正确切换页面
            win.rail_buttons[1].click()
            self.assertEqual(win.page_stack.currentIndex(), win.REPLAY_TAB)
            win.rail_buttons[0].click()
            self.assertEqual(win.page_stack.currentIndex(), win.LIVE_TAB)

            # 验证 ROI 浮窗尺寸充足不挤压
            win.toggle_roi_edit()
            W.QApplication.processEvents()
            self.assertGreaterEqual(win.roi_grace.width(), 70)
            self.assertGreaterEqual(win.roi_save_btn.height(), 24)
            self.assertLessEqual(win.roi_panel.x() + win.roi_panel.width(), win.main_viewport.width())

            # 验证“关于本软件”定制深色弹窗含清晰亮字
            about = win._build_about_dialog()
            labels = about.findChildren(W.QLabel)
            self.assertTrue(any("#FFFFFF" in lbl.styleSheet() or "#D5E6F6" in lbl.styleSheet() for lbl in labels))

            # 切回中文全部还原
            win._set_language("zh")
            self.assertEqual(win.file_menu.title(), "文件")
            self.assertEqual(win.rail_buttons[0].text(), "实时感知")
            self.assertEqual(win.device_dialog.windowTitle(), "连接设备")
            self.assertEqual(win.replay_page.title_lbl.text(), "会话录制")
        finally:
            win.close()


if __name__ == "__main__":
    unittest.main()
