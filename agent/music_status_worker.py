"""读取传入的截图及识别配置，仅返回演奏状态。"""

import json
from math import prod
from pathlib import Path
from struct import Struct
import sys
import time


PAUSE_NODE = "for_pause_in_concert"
END_NODES = (
    "for_end_concert_success", "for_end_concert_live",
    "for_end_after_concert_1", "for_end_after_concert_2",
    "for_stop_in_concert", "ConfirmConcert",
)
FRAME_HEADER = Struct("!I")
MAX_FRAME_BYTES = 16 * 1024 * 1024


def reply(message):
    sys.stdout.buffer.write(json.dumps(message).encode("ascii") + b"\n")
    sys.stdout.buffer.flush()


def main(resource_path):
    import numpy as np
    from maa.controller import CustomController
    from maa.custom_action import CustomAction
    from maa.resource import Resource
    from maa.tasker import LoggingLevelEnum, Tasker

    Tasker.set_stdout_level(LoggingLevelEnum.Off)
    Tasker.set_debug_mode(False)
    Tasker.set_log_dir(Path.cwd() / "debug/music_status")
    stream = sys.stdin.buffer
    settings = json.loads(stream.readline(1024 * 1024))
    shape = settings["shape"]
    if len(shape) != 3 or shape[2] != 3 or any(type(n) is not int or n < 1 for n in shape):
        raise ValueError("打歌后台识别截图尺寸无效")
    size = prod(shape)
    if size > MAX_FRAME_BYTES:
        raise ValueError("打歌后台识别截图过大")
    nodes = settings["nodes"]

    class VirtualController(CustomController):
        """供本地框架绑定使用，实际画面经 stdin 传入。"""

        def connect(self):
            return True

        def request_uuid(self):
            return "mmleo-read-only-music-status"

    class StatusLoop(CustomAction):
        error = None

        def run(self, context, arg):
            try:
                reply({"ready": True})
                self.scan_frames(context)
                return True
            except Exception as error:
                self.error = error
                return False

        def scan_frames(self, context):
            def hit(name, frame):
                if not nodes[name]["enabled"]:
                    return False
                result = context.run_recognition(name, frame)
                if result is None:
                    raise RuntimeError(f"后台状态识别节点执行失败：{name}")
                return result.hit

            while header := stream.read(FRAME_HEADER.size):
                if len(header) != FRAME_HEADER.size or FRAME_HEADER.unpack(header)[0] != size:
                    raise ValueError("打歌后台识别收到无效帧头")
                payload = stream.read(size)
                if len(payload) != size:
                    raise ValueError("打歌后台识别收到不完整的截图")
                frame = np.frombuffer(payload, dtype=np.uint8).reshape(shape)
                start = time.monotonic()
                if any(hit(name, frame) for name in END_NODES):
                    state = "ended"
                else:
                    state = "paused" if hit(PAUSE_NODE, frame) else "playing"
                reply({"state": state, "elapsed_ms": 1000 * (time.monotonic() - start)})
                if state == "ended":
                    break

    resource = Resource()
    resource.use_cpu()
    if not resource.post_bundle(resource_path).wait().succeeded:
        raise RuntimeError("打歌后台识别无法加载资源")
    scanner = StatusLoop()
    if not resource.register_custom_action("MusicStatusLoop", scanner):
        raise RuntimeError("打歌后台识别无法注册动作")
    controller = VirtualController()
    tasker = Tasker()
    if not controller.post_connection().wait().succeeded or not tasker.bind(resource, controller):
        raise RuntimeError("打歌后台识别无法初始化")
    override = {**nodes, "_MusicStatusLoop": {"action": "Custom", "custom_action": "MusicStatusLoop"}}
    if not tasker.post_task("_MusicStatusLoop", override).wait().succeeded:
        raise scanner.error or RuntimeError("打歌后台识别未完成")


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]))
    except Exception as error:
        reply({"error": str(error)})
        sys.exit(1)
