"""独立的只读雷电截图进程，stdout仅传输帧；没有触控接口。"""

import json
from pathlib import Path
import sys

from maa.controller import AdbController
from maa.tasker import Tasker, LoggingLevelEnum


def reply(data, payload=b""):
    sys.stdout.buffer.write(json.dumps(data).encode("ascii") + b"\n")
    sys.stdout.buffer.write(payload)
    sys.stdout.buffer.flush()


def main():
    profile_path = Path(sys.argv[1])
    profile = json.loads(profile_path.read_text(encoding="utf-8-sig"))
    Tasker.set_stdout_level(LoggingLevelEnum.Off)
    Tasker.set_debug_mode(False)
    Tasker.set_log_dir(profile_path.parents[1] / "debug/music_capture")
    controller = AdbController(profile["adb_path"], profile["address"],
                               screencap_methods=64, input_methods=1,
                               config=profile["config"], agent_path=profile["agent_path"])
    if not controller.post_connection().wait().succeeded:
        raise RuntimeError("雷电快速截图连接失败，请检查模拟器是否已启动、窗口是否正常显示")
    reply({"ready": True, "uuid": controller.uuid, "info": controller.info})
    for command in sys.stdin.buffer:
        if command.strip() == b"quit":
            break
        if command.strip() != b"frame":
            raise ValueError("未知截图请求")
        job = controller.post_screencap().wait()
        frame = job.get() if job.succeeded else None
        if frame is None:
            raise RuntimeError("雷电快速截图失败")
        payload = frame.tobytes()
        reply({"shape": list(frame.shape), "bytes": len(payload)}, payload)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        reply({"error": str(error)})
        sys.exit(1)
