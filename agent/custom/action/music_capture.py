"""可选的本机雷电快速截图绑定；与界面设备发现结果分开保存。"""

from contextlib import contextmanager
import json
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tempfile
from types import SimpleNamespace

import numpy as np


class MusicCaptureError(RuntimeError):
    pass


class WorkerCapture:
    """AgentServer不支持创建控制器，通过只读子进程获取原始像素。"""

    def __init__(self, profile_path, expected_uuid):
        self.process = None
        self.responses = queue.Queue()
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-B", "-u", str(Path(__file__).parents[2] / "music_capture_worker.py"),
                 str(profile_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.reader = threading.Thread(target=self._read_frames, daemon=True)
            self.reader.start()
            metadata, _ = self.responses.get(timeout=15)
            if metadata.get("error"):
                raise MusicCaptureError(metadata["error"])
            self.uuid = metadata["uuid"]
            self.info = metadata["info"]
            if self.uuid != expected_uuid:
                raise MusicCaptureError("截图连接与任务连接的设备标识不一致")
        except queue.Empty as error:
            self.close()
            raise MusicCaptureError("雷电截图进程启动超过15秒未返回") from error
        except Exception:
            self.close()
            raise

    def _read_frames(self):
        try:
            stream = self.process.stdout
            while True:
                line = stream.readline(1024 * 1024)
                if not line:
                    raise MusicCaptureError("截图进程已退出")
                metadata = json.loads(line)
                length = metadata.get("bytes", 0)
                if not isinstance(length, int) or not 0 <= length <= 16 * 1024 * 1024:
                    raise MusicCaptureError("截图帧长度无效")
                chunks = []
                remaining = length
                while remaining:
                    chunk = stream.read(remaining)
                    if not chunk:
                        raise MusicCaptureError("截图帧不完整")
                    chunks.append(chunk)
                    remaining -= len(chunk)
                self.responses.put((metadata, b"".join(chunks)))
        except Exception as error:
            self.responses.put(({"error": str(error)}, b""))

    def post_connection(self):
        return SimpleNamespace(wait=lambda: SimpleNamespace(succeeded=True))

    def post_screencap(self):
        self.process.stdin.write(b"frame\n")
        self.process.stdin.flush()
        try:
            metadata, payload = self.responses.get(timeout=5)
        except queue.Empty as error:
            raise MusicCaptureError("雷电快速截图超过5秒未返回") from error
        if metadata.get("error"):
            raise MusicCaptureError(metadata["error"])
        image = np.frombuffer(payload, dtype=np.uint8).reshape(metadata["shape"])
        return SimpleNamespace(wait=lambda: SimpleNamespace(succeeded=True, get=lambda: image))

    def close(self):
        process = self.process
        if process is None:
            return
        self.process = None
        if process.poll() is None:
            try:
                process.stdin.write(b"quit\n")
                process.stdin.flush()
                process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                process.terminate()  # 只清理此对象创建的截图进程。
                process.wait(timeout=2)
        process.stdin.close()
        process.stdout.close()
        if hasattr(self, "reader"):
            self.reader.join(timeout=1)


@contextmanager
def music_capture(controller, runtime_root):
    root = Path(runtime_root)
    profile_path = root / "local/music_capture.json"
    temporary = None
    capture = None

    def cleanup():
        if capture is not None:
            capture.close()
        if temporary is not None:
            temporary.unlink(missing_ok=True)

    try:
        info = getattr(controller, "info", {})
        config = info.get("config", {}) or {}
        if isinstance(config, str):
            config = json.loads(config)
        if not isinstance(config, dict):
            raise ValueError("控制器截图配置无效")
        verified = config.get("mmleo_ldplayer", {})
        profile = None
        if verified.get("verified") is True:
            if verified.get("address") != info.get("adb_serial"):
                raise ValueError("雷电识别结果的连接地址不一致")
            profile = {"address": info["adb_serial"], "adb_path": info["adb_path"],
                       "agent_path": info["agent_path"], "config": config}
            (root / "local").mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".json",
                                             prefix=".music-capture-", dir=root / "local", delete=False) as stream:
                json.dump(profile, stream, ensure_ascii=False)
                temporary = profile_path = Path(stream.name)
        elif profile_path.exists():
            profile = json.loads(profile_path.read_text(encoding="utf-8-sig"))
        if profile is not None:
            address = profile["address"]
            config = profile["config"]
            if (not isinstance(address, str) or not address
                    or not isinstance(config, dict)
                    or config.get("extras", {}).get("ld", {}).get("enable") is not True):
                raise ValueError("不是有效的雷电截图配置")
            capture = WorkerCapture(profile_path, controller.uuid)
            if not capture.post_connection().wait().succeeded:
                raise ValueError("雷电快速截图连接失败，请检查模拟器是否已启动、窗口是否正常显示")
            if capture.uuid != controller.uuid:
                raise ValueError("截图连接与任务连接的设备标识不一致")
    except (KeyError, TypeError, ValueError, OSError, RuntimeError, queue.Empty) as error:
        cleanup()
        raise MusicCaptureError(f"打歌快速截图不可用：{error}") from error
    try:
        yield capture if capture is not None else controller
    finally:
        cleanup()
