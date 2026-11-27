"""验证生产Agent的独立雷电截图与耗时；只连接和截图，不发送触控。"""

import json
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from maa.agent_client import AgentClient
from maa.controller import AdbController
from maa.library import Library
from maa.resource import Resource
from maa.tasker import Tasker, LoggingLevelEnum

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "upgrade-build"
OUT = ROOT / "debug/music_latency/capture_probe"

PROBE = '''from pathlib import Path
import json, time, statistics
from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction
from .music_capture import music_capture

@AgentServer.custom_action("MusicCaptureOnlyProbe")
class CaptureProbe(CustomAction):
    def run(self, context, argv):
        controller = context.tasker.controller
        with music_capture(controller, Path.cwd()) as capture:
            durations = []
            for _ in range(20):
                start = time.perf_counter()
                job = capture.post_screencap().wait()
                frame = job.get() if job.succeeded else None
                if frame is None or frame.shape[:2] != (720, 1280):
                    return CustomAction.RunResult(success=False)
                durations.append((time.perf_counter() - start) * 1000)
            report = {"frames": len(durations), "median_ms": statistics.median(durations),
                      "p90_ms": sorted(durations)[17], "max_ms": max(durations),
                      "controller_info": capture.info, "clicks_sent": 0,
                      "same_device_uuid": capture.uuid == controller.uuid}
            Path("capture-result.json").write_text(json.dumps(report), encoding="utf-8")
        return CustomAction.RunResult(success=report["same_device_uuid"])
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fresh-detection", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    profile = json.loads((PACKAGE / "local/music_capture.json").read_text(encoding="utf-8"))
    Library.open(PACKAGE / "runtimes/win-x64/native")
    Tasker.set_log_dir(OUT / "native")
    Tasker.set_stdout_level(LoggingLevelEnum.Error)
    Tasker.set_debug_mode(False)
    with tempfile.TemporaryDirectory(dir=OUT) as temporary:
        fixture = Path(temporary)
        shutil.copytree(PACKAGE / "agent", fixture / "agent",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (fixture / "agent/custom/action/capture_probe.py").write_text(PROBE, encoding="utf-8")
        with (fixture / "agent/custom/action/__init__.py").open("a", encoding="utf-8") as stream:
            stream.write("\nfrom .capture_probe import CaptureProbe\n")
        (fixture / "config").mkdir()
        (fixture / "config/pip_config.json").write_text('{"enable_pip_install":false}', encoding="utf-8")
        (fixture / "interface.json").write_text('{"version":"capture-only-probe"}', encoding="utf-8")
        (fixture / "local").mkdir()
        legacy = json.loads(json.dumps(profile))
        if args.fresh_detection:
            legacy["config"]["extras"]["ld"]["pid"] = 1
        (fixture / "local/music_capture.json").write_text(json.dumps(legacy), encoding="utf-8")
        resource = Resource()
        resource.use_cpu()
        assert resource.post_bundle(PACKAGE / "resource/base").wait().succeeded
        client = AgentClient.create_tcp(0)
        client.set_timeout(15000)
        assert client.bind(resource)
        environment = os.environ.copy()
        environment.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
        with (OUT / "agent.log").open("w", encoding="utf-8") as log:
            process = subprocess.Popen([str(PACKAGE / "python/python.exe"), "-B", "-u",
                                        "agent/main.py", client.identifier],
                                       cwd=fixture, env=environment, stdout=log, stderr=log)
            try:
                assert client.connect()
                # 故意使用没有雷电扩展的通用ADB记录，复现GUI刷新后的状态。
                controller = AdbController(profile["adb_path"], profile["address"],
                                           screencap_methods=4, input_methods=1,
                                           config=profile["config"] if args.fresh_detection else {}, agent_path=profile["agent_path"])
                assert controller.post_connection().wait().succeeded
                tasker = Tasker()
                assert tasker.bind(resource, controller)
                assert tasker.post_task("CaptureProbe", {"CaptureProbe": {
                    "recognition": "DirectHit", "action": "Custom",
                    "custom_action": "MusicCaptureOnlyProbe"}}).wait().succeeded
                report = json.loads((fixture / "capture-result.json").read_text(encoding="utf-8"))
                report["fresh_detection_overrides_stale_profile"] = args.fresh_detection
                assert not list((fixture / "local").glob(".music-capture-*"))
                assert report["frames"] == 20 and report["same_device_uuid"]
                assert report["controller_info"]["screencap_methods"] == 64
                (OUT / ("fresh-detection.json" if args.fresh_detection else "result.json")).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                print(json.dumps(report, ensure_ascii=True, indent=2))
            finally:
                client.disconnect()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.terminate()  # 只清理此探针创建的Agent。
                    process.wait(timeout=5)


if __name__ == "__main__":
    main()
