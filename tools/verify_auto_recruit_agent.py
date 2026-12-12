"""使用分支源码启动生产Agent，以虚拟控制器验证图像定位跨进程传递；不连接游戏。"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import verify_auto_recruit as flow
import numpy as np
from PIL import Image
from maa.agent_client import AgentClient
from maa.controller import CustomController
from maa.resource import Resource
from maa.tasker import Tasker, LoggingLevelEnum

ROOT = flow.ROOT
OUT = ROOT / "debug/auto_recruit_agent"


def main(package=None):
    package = package.resolve() if package else None
    out = ROOT / "debug/auto_recruit_package_agent" if package else OUT
    out.mkdir(parents=True, exist_ok=True)
    Tasker.set_log_dir(out / "native")
    Tasker.set_stdout_level(LoggingLevelEnum.Error)
    samples = ROOT / "local/verification/auto_recruit_samples"
    frames = {}
    for index in (2, 3, 4, 5, 6, 8, 11, 12):
        frame = Image.open(samples / f"image{index}.png").convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (1600, 720), (30, 37, 45))
        canvas.paste(frame, (160, 0))
        frames[index] = np.asarray(canvas)[:, :, ::-1].copy()

    class Controller(CustomController):
        def __init__(self):
            self.index, self.clicks, self.pending, self.invalid = 4, [], None, False
            super().__init__()
        def connect(self): return True
        def request_uuid(self): return "offline-recruit-agent"
        def screencap(self):
            image = frames[self.index].copy()
            if self.invalid and self.index == 4:
                image[210:305, 600:1000] = image[180, 420]
            return image
        def touch_down(self, contact, x, y, pressure):
            self.pending = (x, y)
            return True
        def touch_up(self, contact):
            x, y = self.pending
            boxes = {
                11: (1330, 10, 1440, 110, 12), 12: (1080, 558, 1240, 694, 2),
                2: (160, 500, 390, 630, 3), 3: (1239, 545, 1420, 678, 4),
                4: (813, 527, 1004, 611, 5), 5: (360, 265, 1240, 435, 8),
                8: (1230, 0, 1600, 120, 6),
            }
            left, top, right, bottom, target = boxes[self.index]
            assert left <= x <= right and top <= y <= bottom, (self.index, x, y)
            self.clicks.append([self.index, x, y])
            self.index = target
            return True

    report = {"live_game_connected": False, "source_agent": package is None, "synthetic_layout": "20:9"}
    if package:
        report["package"] = str(package)
    resource = Resource()
    resource.use_cpu()
    assert resource.post_bundle(package / "resource/base" if package else ROOT / "assets/resource/base").wait().succeeded
    controller = Controller()
    assert controller.post_connection().wait().succeeded
    client = AgentClient.create_tcp(0)
    client.set_timeout(15000)
    assert client.bind(resource)
    with tempfile.TemporaryDirectory(prefix="package-" if package else "source-", dir=out) as temporary:
        fixture = Path(temporary).resolve()
        assert fixture.is_relative_to(out.resolve())
        shutil.copytree((package or ROOT) / "agent", fixture / "agent", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (fixture / "interface.json").write_text('{"version":"v0.0.0-vision-probe"}', encoding="utf-8")
        (fixture / "config").mkdir()
        (fixture / "config/pip_config.json").write_text('{"enable_pip_install":false}', encoding="utf-8")
        environment = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"}
        with (out / "agent.log").open("w", encoding="utf-8") as log:
            python = str(package / "python/python.exe") if package else sys.executable
            process = subprocess.Popen([python, "-B", "-u", "agent/main.py", client.identifier],
                                       cwd=fixture, env=environment, stdout=log, stderr=log,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                assert client.connect()
                tasker = Tasker()
                assert tasker.bind(resource, controller)
                options = {"AutoRecruit_BatchConfig": {"attach": {"value": 100}},
                           "AutoRecruit_RoundsConfig": {"attach": {"value": 1}}}
                assert tasker.post_task("Entry_AutoRecruit", options).wait().succeeded
                assert [item[0] for item in controller.clicks] == [4, 5, 8]
                report["virtual_clicks"] = controller.clicks.copy()
                controller.index, controller.clicks = 11, []
                assert tasker.post_task("Entry_AutoRecruit", options).wait().succeeded
                assert [item[0] for item in controller.clicks] == [11, 12, 2, 3, 4, 5, 8]
                report["menu_route_virtual_clicks"] = controller.clicks.copy()
                controller.index, controller.clicks, controller.invalid = 4, [], True
                options["Entry_AutoRecruit"] = {"custom_action_param": {
                    "batch_size": 100, "rounds": 1, "timeout": 5}}
                assert not tasker.post_task("Entry_AutoRecruit", options).wait().succeeded
                assert controller.clicks == []
                report.update(missing_consumption_rejected=True, invalid_confirmation_clicks=0, passed=True)
            finally:
                client.disconnect()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=5)
    (out / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, help="验证指定完整包中的Agent和资源；省略时验证源码")
    main(parser.parse_args().package)
