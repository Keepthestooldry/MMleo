"""验证完整包、全部任务选项与真实Agent通信，只使用虚拟控制器。"""

import argparse
from copy import deepcopy
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from mfa_config import migrate_config, prepare_verification_config, TOUR_INPUTS

ROOT = Path(__file__).resolve().parents[1]


class ConfigTests(unittest.TestCase):
    def fixture(self):
        return {"device": "unchanged", "TaskItems": [{"entry": "Entry_TourMap", "default_check": True,
            "advanced": [{"name": name, "data": {field: "05" if "关卡" in name else "7"}}
                         for name, field, _, _ in TOUR_INPUTS],
            "option": [{"name": "巡演执行次数", "index": 3}, {"name": "选择巡演关卡", "index": 1}]}]}

    def test_migrate_and_keep_existing_settings(self):
        source = self.fixture()
        before = deepcopy(source)
        result = migrate_config(source)
        task = result["TaskItems"][0]
        self.assertNotIn("advanced", task)
        self.assertTrue(task["default_check"])
        self.assertEqual(result["device"], "unchanged")
        self.assertEqual(source, before)
        self.assertEqual(task["option"][0]["sub_options"][0]["data"]["输入巡演执行次数"], "7")
        self.assertEqual(task["option"][1]["sub_options"][0]["data"]["输入巡演关卡(01~30的二位纯数字)"], "05")
        self.assertEqual(migrate_config(result), result)

    def test_nested_config_and_new_input_take_priority(self):
        config = self.fixture()
        config["TaskItems"][0]["option"][0]["sub_options"] = [{"name": "手动输入巡演执行次数", "data": {"输入巡演执行次数": "9"}}]
        result = migrate_config({"instance": config})["instance"]
        self.assertEqual(result["TaskItems"][0]["option"][0]["sub_options"][0]["data"]["输入巡演执行次数"], "9")

    def test_verification_never_autostarts(self):
        source = self.fixture()
        result = prepare_verification_config(source)
        self.assertTrue(result["NoAutoStart"])
        self.assertFalse(result["EnableCheckVersion"])
        self.assertFalse(result["EnableAutoUpdateResource"])

    def test_continuous_concert_preserves_saved_options(self):
        old_key = "临时打歌<|||>星光演唱会打歌中"
        new_key = "连续演唱会<|||>Entry_ContinuousConcert"
        source = {"CurrentTasks": [old_key], "TaskItems": [{"name": "临时打歌",
            "entry": "星光演唱会打歌中", "default_check": True, "option": [
                {"name": "临时打歌触控方式", "index": 1}, {"name": "临时打歌模式", "index": 1,
                 "sub_options": [{"name": "连续打歌BP", "index": 6}]}]}]}
        result = migrate_config(source)
        single, repeat = result["TaskItems"]
        self.assertFalse(single["default_check"])
        self.assertTrue(repeat["default_check"])
        self.assertEqual(repeat["option"], [{"name": "连续打歌BP", "index": 6},
                                           {"name": "连续演唱会触控方式", "index": 1}])
        self.assertEqual(result["CurrentTasks"], [old_key, new_key])
        self.assertEqual(migrate_config(result), result)

    def test_release_versions_stay_aligned(self):
        versions = json.loads((ROOT / "tools/mfa_versions.json").read_text(encoding="utf-8"))
        requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        workflow = (ROOT / ".github/workflows/install.yml").read_text(encoding="utf-8")
        interface = json.loads((ROOT / "assets/interface.json").read_text(encoding="utf-8"))
        self.assertIn("maafw==" + versions["framework_version"], requirements.splitlines())
        self.assertIn("MaaFw_tag: v" + versions["framework_version"], workflow)
        self.assertIn("MFA_tag: v" + versions["gui_version"], workflow)
        self.assertEqual(interface["mfa_min_version"], "v" + versions["gui_version"])
        self.assertEqual(interface["mfa_max_version"], "v" + versions["gui_version"])


def verify(package):
    from maa.library import Library
    from maa.resource import Resource
    from maa.tasker import Tasker, LoggingLevelEnum
    from maa.agent_client import AgentClient
    from maa.controller import CustomController
    import numpy as np
    Tasker.set_log_dir(Path("debug/mfa_upgrade/native"))
    Tasker.set_stdout_level(LoggingLevelEnum.Error)
    Tasker.set_debug_mode(False)
    manifest = json.loads((package / "verification-package.json").read_text(encoding="utf-8"))
    assert Library.version().lstrip("v") == manifest["framework_version"]
    native = package / "runtimes/win-x64/native"
    with os.add_dll_directory(str(native.resolve())):
        dll = ctypes.WinDLL(str((native / "MaaFramework.dll").resolve()))
        dll.MaaVersion.restype = ctypes.c_char_p
        assert dll.MaaVersion().decode().lstrip("v") == manifest["framework_version"]
    interface = json.loads((package / "interface.json").read_text(encoding="utf-8"))
    source = json.loads((ROOT / "assets/interface.json").read_text(encoding="utf-8"))
    assert hashlib.sha256((package / "libs/MFAAvalonia.Core.dll").read_bytes()).hexdigest() == manifest["gui_local_patch"]["core_sha256"]
    assert len(interface["task"]) == manifest["task_count"]
    assert [t["entry"] for t in interface["task"]] == [t["entry"] for t in source["task"]]
    assert not interface.get("advanced") and not any(t.get("advanced") for t in interface["task"])
    assert interface["option"] == source["option"]
    assert all(t["default_check"] is False for t in interface["task"])
    assert hashlib.sha256((package / "agent/custom/action/auto_recruit.py").read_bytes()).hexdigest() == manifest["agent_sha256"]
    if "auto_recruit_image_test" in manifest:
        crops = json.loads((ROOT / "assets/resource/base/data/auto_recruit/crops.json").read_text(encoding="utf-8"))
        assert manifest["auto_recruit_image_test"]["templates"] == len(crops["crops"])
        for relative, expected in manifest["auto_recruit_image_test"]["payload_sha256"].items():
            assert hashlib.sha256((package / relative).read_bytes()).hexdigest() == expected, relative
        assert (package / "agent/custom/action/auto_recruit_vision.py").read_bytes() == (ROOT / "agent/custom/action/auto_recruit_vision.py").read_bytes()
        assert (package / "resource/base/pipeline/AutoRecruit.json").read_bytes() == (ROOT / "assets/resource/base/pipeline/AutoRecruit.json").read_bytes()
    assert (package / "resource/base/data/music/default_easy.json").read_bytes() == (ROOT / "assets/resource/base/data/music/default_easy.json").read_bytes()
    assert (package / "agent/custom/action/music_player.py").read_bytes() == (ROOT / "agent/custom/action/music_player.py").read_bytes()
    assert (package / "agent/custom/action/music_points.py").read_bytes() == (ROOT / "agent/custom/action/music_points.py").read_bytes()
    for relative in ("agent/custom/action/music_capture.py", "agent/music_capture_worker.py"):
        assert (package / relative).read_bytes() == (ROOT / relative).read_bytes()
    for field, relative in (
        ("music_status_helper_sha256", "agent/custom/action/music_status.py"),
        ("music_status_worker_sha256", "agent/music_status_worker.py"),
    ):
        data = (package / relative).read_bytes()
        assert data == (ROOT / relative).read_bytes()
        assert hashlib.sha256(data).hexdigest() == manifest[field]
    prefix = json.loads(subprocess.check_output([str(package / "python/python.exe"), "-I", "-B", "-c",
        "import sys,json; print(json.dumps(sys.prefix))"], text=True).strip())
    assert Path(prefix).resolve() == (package / "python").resolve(), "Python仍依赖外部前缀"
    resource = Resource()
    resource.use_cpu()
    for path in ("base", "bside"):
        assert resource.post_bundle(package / "resource" / path).wait().succeeded
    for task in interface["task"]:
        assert resource.get_node_data(task["entry"]), task["entry"]
        for name in task.get("option", []):
            assert name in interface["option"], name
    cases_checked = 0
    for option in interface["option"].values():
        for case in option.get("cases", []):
            for name in case.get("option", []):
                assert name in interface["option"], name
            assert resource.override_pipeline(case.get("pipeline_override", {}))
            cases_checked += 1
    client = AgentClient.create_tcp(0)
    client.set_timeout(5000)
    assert client.bind(resource)
    log_path = ROOT / "debug/mfa_upgrade/agent_probe.log"
    environment = os.environ.copy()
    environment.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen([str(package / "python/python.exe"), "-B", "-u", "agent/main.py", client.identifier],
                                   cwd=package, env=environment, stdout=log, stderr=log)
        try:
            assert client.connect(), "Agent未连接，请检查agent_probe.log"
            assert {"AutoRecruit", "TourConcert", "CountTask"} <= set(client.custom_action_list)

            class OfflineController(CustomController):
                def connect(self): return True
                def request_uuid(self): return "mfa-upgrade-offline"
                def screencap(self): return np.zeros((720, 1280, 3), dtype=np.uint8)
                def click(self, *args): raise AssertionError("验证不应发送输入")
                def swipe(self, *args): raise AssertionError("验证不应发送输入")
                def start_app(self, *args): return False
                def stop_app(self, *args): return False

            controller = OfflineController()
            assert controller.post_connection().wait().succeeded
            tasker = Tasker()
            assert tasker.bind(resource, controller)
            # 空CountTask只返回成功，不截图、不点击，验证实际生产Agent分发。
            job = tasker.post_task("MfaUpgradeProbe", {"MfaUpgradeProbe": {"recognition": "DirectHit",
                "action": "Custom", "custom_action": "CountTask", "custom_action_param": {}}}).wait()
            assert job.succeeded, "Agent动作分发失败"
            actions = client.custom_action_list
        finally:
            client.disconnect()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)
    return {"framework": Library.version(), "task_count":len(interface["task"]), "case_overrides_checked": cases_checked,
            "resources": ["base", "bside"], "agent_connected":True, "agent_custom_actions":actions,
            "agent_dispatch_passed":True, "live_game_connected":False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=ROOT / "upgrade-build")
    args = parser.parse_args()
    os.chdir(ROOT)
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ConfigTests))
    if not result.wasSuccessful():
        return 1
    report = verify(args.package.resolve())
    report["config_tests"] = result.testsRun
    (ROOT / "debug/mfa_upgrade/verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
