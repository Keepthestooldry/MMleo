"""用独立进程识别演奏状态，演奏循环只提交最新帧和读取已有结果。"""

from contextlib import suppress
import json
from pathlib import Path
import subprocess
import sys
from threading import Condition, Thread
import time


from music_status_worker import END_NODES, FRAME_HEADER, MAX_FRAME_BYTES, PAUSE_NODE


STATUS_INTERVAL = 0.25
STATUS_TIMEOUT = 8.0
STARTUP_TIMEOUT = 15.0


class MusicStatus:
    """只有传输线程会等子进程，锁内只交换最新帧、状态和错误。"""

    def __init__(self, context, runtime_root, shape):
        root = Path(runtime_root).resolve()
        resource = next((root / prefix / "resource/base" for prefix in ("", "assets")
                         if (root / prefix / "resource/base/model/ocr").is_dir()), None)
        if resource is None:
            raise RuntimeError("打歌状态识别缺少 OCR 模型")
        nodes = {}
        for name in (*END_NODES, PAUSE_NODE):
            node = context.get_node_data(name)
            if not node or "recognition" not in node:
                raise RuntimeError(f"打歌状态识别缺少节点 {name}")
            nodes[name] = {"recognition": node["recognition"], "enabled": node.get("enabled", True)}

        self._condition = Condition()
        self._latest = None
        self._closing = False
        self._state = None
        self._error = None
        self._expires = time.monotonic() + STARTUP_TIMEOUT
        self.scans = 0
        self.max_scan_ms = 0.0
        settings = {"shape": tuple(int(x) for x in shape), "nodes": nodes}
        script = Path(__file__).resolve().parents[2] / "music_status_worker.py"
        self._process = subprocess.Popen(
            [sys.executable, "-B", "-u", str(script), str(resource)],
            cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._thread = Thread(target=self._communicate, args=(settings,), daemon=True)
        try:
            self._thread.start()
        except Exception:
            self._terminate()
            self._process.stdin.close()
            self._process.stdout.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def observe(self, image):
        """None 表示尚未确认初始画面。其余返回 playing / paused / ended。"""
        with self._condition:
            if self._error is not None:
                raise RuntimeError(f"打歌后台识别失败：{self._error}")
            if time.monotonic() >= self._expires:
                raise RuntimeError("打歌后台识别未按时返回")
            self._latest = image
            self._condition.notify()
            return self._state

    def _read_reply(self):
        line = self._process.stdout.readline(8192)
        if not line:
            raise RuntimeError(f"后台识别进程已退出（{self._process.poll()}）")
        reply = json.loads(line)
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply

    def _communicate(self, settings):
        stream = self._process.stdin
        try:
            stream.write(json.dumps(settings).encode("ascii") + b"\n")
            stream.flush()
            if self._read_reply().get("ready") is not True:
                raise RuntimeError("后台识别未完成初始化")
            next_scan = 0.0
            with self._condition:
                self._expires = time.monotonic() + STATUS_TIMEOUT
            while True:
                with self._condition:
                    while not self._closing:
                        remaining = next_scan - time.monotonic()
                        if self._latest is not None and remaining <= 0:
                            break
                        self._condition.wait(timeout=remaining if remaining > 0 else None)
                    if self._closing:
                        break
                    frame, self._latest = self._latest, None

                payload = frame.tobytes()
                if not 0 < len(payload) <= MAX_FRAME_BYTES:
                    raise RuntimeError("打歌后台识别截图长度无效")
                stream.write(FRAME_HEADER.pack(len(payload)))
                stream.write(payload)
                stream.flush()
                reply = self._read_reply()
                if reply.get("state") not in ("playing", "paused", "ended"):
                    raise RuntimeError("后台识别返回了未知状态")
                with self._condition:
                    self._state = reply["state"]
                    self.scans += 1
                    self.max_scan_ms = max(self.max_scan_ms, float(reply["elapsed_ms"]))
                    now = time.monotonic()
                    self._expires = now + STATUS_TIMEOUT
                    next_scan = now + STATUS_INTERVAL
                    if self._state == "ended":
                        break
        except Exception as error:
            with self._condition:
                self._error = error
        finally:
            with suppress(OSError):
                stream.close()

    def _terminate(self):
        process = self._process
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=1)

    def close(self):
        with self._condition:
            self._closing = True
            self._latest = None
            self._condition.notify()
        self._thread.join(timeout=0.5)
        try:
            self._process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            self._terminate()
        self._thread.join()
        self._process.stdout.close()
