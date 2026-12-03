import contextlib
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
import pose_pingpong as bridge


class ShortTimeoutSocket(socket.socket):
    def settimeout(self, seconds):
        super().settimeout(min(seconds, 0.12))


class BridgeTest(unittest.TestCase):
    def test_receive_only_client_stays_connected(self):
        server, peer = socket.socketpair()
        server = ShortTimeoutSocket(fileno=server.detach())
        thread = threading.Thread(target=bridge.handle_client, args=(server, "测试"), daemon=True)
        thread.start()
        with peer:
            peer.settimeout(2)
            peer.sendall(b"GET /?role=game HTTP/1.1\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n")
            response = b""
            while not response.endswith(b"\r\n\r\n"):
                response += bridge.recv_exact(peer, 1)
            self.assertIn(b"101 Switching Protocols", response)
            for i in range(3):
                time.sleep(0.16)
                self.assertEqual(bridge.broadcast({"sequence": i}), 1)
                self.assertEqual(json.loads(bridge.read_frame(peer)[1]), {"sequence": i})
        thread.join(2)
        self.assertFalse(thread.is_alive())

    def test_coco17_person_is_not_filtered_out(self):
        self.assertGreater(bridge.person_height(bridge.mock_frame(0)["people"][0]), 0.33)

    def test_pose26_no_face_person_height_and_mock_frame(self):
        pkt = bridge.mock_frame(0, pose26=True)
        person = pkt["people"][0]
        self.assertEqual(len(person["pose26"]), 26)
        self.assertTrue(all(pt == [0.0, 0.0, 0.0, 0.0] for pt in person["pose26"][:5]))
        self.assertGreater(bridge.person_height(person), 0.33)
        with tempfile.TemporaryDirectory() as directory:
            fast = Path(directory) / "latest_pose_fast.json"
            fast.write_text(json.dumps(pkt), encoding="utf-8")
            reader = bridge.PoseFeed(file=fast)
            out = reader.read()
            self.assertEqual(out["bridge_state"], "tracking")
            self.assertEqual(len(out["people"][0]["pose26"]), 26)

    def test_new_live_output_wins_over_old_fast_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("old", "current"):
                (root / name).mkdir()
            fast = root / "old" / "latest_pose_fast.json"
            live = root / "current" / "latest_keypoints.json"
            fast.write_text("{}", encoding="utf-8")
            os.utime(fast, (time.time() - 10,) * 2)
            live.write_text("{}", encoding="utf-8")
            with patch.object(bridge, "ROOTS", [directory]), patch.dict(bridge._scan, path=None, at=0):
                self.assertEqual(bridge.latest_file()[0], str(live))

    def test_file_retries_same_revision_and_marks_stall(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "keypoints.json"
            file.write_text(json.dumps(bridge.mock_frame(0)), encoding="utf-8")
            reader = bridge.PoseFeed(file=file)
            with patch.object(bridge, "open", side_effect=PermissionError(), create=True):
                self.assertEqual(reader.read()["bridge_state"], "waiting")
            self.assertEqual(reader.read()["bridge_state"], "tracking")
            previous = time.time() - 5
            os.utime(file, (previous, previous))
            self.assertEqual(reader.read()["bridge_state"], "stale")

    def test_files_outputs_hand_face_viewer_fast_pose_discovered_and_filtered(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "files" / "outputs"
            session = root / "hand_face_viewer"
            session.mkdir(parents=True)
            fast = session / "latest_pose_fast.json"
            frame = {
                "stale": False,
                "people": [
                    {"id": 1, "pose17": bridge.mock_frame(0)["people"][0]["pose17"]},
                    {"id": 2, "pose17": [[0.5, 0.5, 0.9], [0.5, 0.6, 0.9], [0.55, 0.6, 0.9], [0.55, 0.7, 0.9]]},
                ],
                "hands21": [
                    {"part": "right", "person_id": 1, "points": [[0.6, 0.5, 0.9]] * 21},
                    {"part": "left", "person_id": 2, "points": [[0.5, 0.6, 0.9]] * 21},
                ],
            }
            fast.write_text(json.dumps(frame), encoding="utf-8")
            with patch.object(bridge, "ROOTS", [str(root)]), patch.dict(bridge._scan, path=None, at=0):
                reader = bridge.PoseFeed()
                out = reader.read()
                self.assertEqual(reader.last_path, str(fast))
                self.assertEqual(out["bridge_state"], "tracking")
                self.assertEqual([p["id"] for p in out["people"]], [1])
                self.assertEqual([h["person_id"] for h in out["hands21"]], [1])

if __name__ == "__main__":
    unittest.main()
