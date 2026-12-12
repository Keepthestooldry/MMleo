"""打歌坐标首次初始化与真实Agent回归，全部使用虚拟截图/点击。"""

import argparse
from contextlib import chdir
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace as NS
from PIL import Image, ImageDraw, ImageFont
import unittest
from unittest.mock import patch
import importlib
import io

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "debug/music_player_validation"
OUT.mkdir(parents=True, exist_ok=True)
assert OUT.resolve().is_relative_to(ROOT)
DEFAULT = ROOT / "assets/resource/base/data/music/default_easy.json"
sys.path.insert(0, str(ROOT / "agent"))
from custom.action.music_player import MusicPlayer
from custom.action.music_points import load_music_points
music_module = importlib.import_module("custom.action.music_player")
capture_module = importlib.import_module("custom.action.music_capture")
import maa
from maa.library import Library
Library.open(Path(maa.__file__).parent / "bin", agent_server=False)
Library.version()
import numpy as np


def seed(root, prefix=""):
    destination = root / prefix / "resource/base/data/music/default_easy.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(DEFAULT, destination)


class FakeClock:
    def __init__(self): self.now = 1.0
    def monotonic(self): return self.now
    def sleep(self, seconds): self.now += seconds


class FakeContext:
    def __init__(self, width=1280, height=720, fail_capture=False):
        self.image = np.zeros((height, width, 3), dtype=np.uint8)
        self.fail_capture = fail_capture
        self.clicks = []
        self.events = []
        self.active = {}
        self.clock = FakeClock()
        self.info = {"type":"adb"}
        self.recognitions = []
        self.end_enabled = True
        self.tasker = NS(controller=self, stopping=False)

    def post_screencap(self):
        self.clock.sleep(0.005)
        image = np.full_like(self.image, 255) if self.clicks else self.image
        return NS(wait=lambda: NS(succeeded=not self.fail_capture, get=lambda: image))

    def post_touch_down(self, x, y, contact=0):
        self.events.append(("down", contact))
        self.active[contact] = (x, y)
        return NS(wait=lambda: NS(succeeded=True))

    def post_touch_up(self, contact=0):
        self.events.append(("up", contact))
        if contact in self.active: self.clicks.append(self.active.pop(contact))
        return NS(wait=lambda: NS(succeeded=True))

    def post_click(self, *args):
        raise AssertionError("MusicPlayer must not use the 50ms click path")

    def run_recognition(self, name, image):
        self.recognitions.append((name, self.clock.now))
        return NS(hit=self.end_enabled and bool(self.clicks) and name == "for_end_concert_success")


class FakeStatus:
    """让单元测试使用虚拟时钟，真实进程和管道在打包回归中验证。"""

    def __init__(self, context, *_):
        self.context = context
        self.state = None
        self.next_scan = 0.0
        self.scans = 0
        self.max_scan_ms = 0.0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def observe(self, image):
        if self.context.clock.now >= self.next_scan:
            self.scans += 1
            self.next_scan = self.context.clock.now + 0.25
            if self.context.run_recognition("for_end_concert_success", image).hit:
                self.state = "ended"
            elif self.context.run_recognition("for_pause_in_concert", image).hit:
                self.state = "paused"
            else:
                self.state = "playing"
        return self.state


class MusicTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=OUT)
        self.root = Path(self.temp.name).resolve()
        assert self.root.is_relative_to(OUT)
        self.addCleanup(self.temp.cleanup)

    def run_action(self, context, params=None):
        with (chdir(self.root), patch.object(music_module, "MusicStatus", FakeStatus),
              patch.object(music_module.time, "monotonic", context.clock.monotonic),
              patch.object(music_module.time, "sleep", context.clock.sleep)):
            return MusicPlayer().run(context, NS(custom_action_param=json.dumps(params))).success

    def test_sequential_stops_between_clicks(self):
        seed(self.root)
        context = FakeContext()

        def click(x, y):
            def wait():
                context.clicks.append((x, y))
                context.tasker.stopping = True
                return NS(succeeded=True)
            return NS(wait=wait)

        context.post_click = click
        self.assertFalse(self.run_action(context, {"input_mode": "sequential"}))
        self.assertEqual(len(context.clicks), 1)
        self.assertEqual(context.events, [])

    def save(self, data):
        cache = self.root / "local/temp/Easy.json"
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return cache

    def test_fresh_package_initializes_and_runs(self):
        seed(self.root)
        context = FakeContext()
        self.assertTrue(self.run_action(context))
        points = json.loads((self.root / "local/temp/Easy.json").read_text(encoding="utf-8"))
        self.assertEqual(points, json.loads(DEFAULT.read_text(encoding="utf-8"))["points"])
        self.assertEqual(context.clicks, [tuple(points[str(i)]) for i in range(1, 8)])

    def test_existing_calibration_is_preserved(self):
        seed(self.root)
        points = {str(i): [20 * i, 200] for i in range(1, 8)}
        cache = self.save(points)
        before = cache.read_bytes()
        context = FakeContext()
        self.assertTrue(self.run_action(context))
        self.assertEqual(cache.read_bytes(), before)
        self.assertEqual(context.clicks, [tuple(points[str(i)]) for i in range(1, 8)])

    def test_source_resource_layout_also_initializes(self):
        seed(self.root, "assets")
        points, initialized = load_music_points(self.root, (1280, 720))
        self.assertTrue(initialized)
        self.assertEqual(len(points), 7)

    def test_broken_json_stops_without_clicks_or_overwrite(self):
        seed(self.root)
        cache = self.save({})
        cache.write_text("{broken", encoding="utf-8")
        context = FakeContext()
        self.assertFalse(self.run_action(context))
        self.assertEqual(context.clicks, [])
        self.assertEqual(cache.read_text(encoding="utf-8"), "{broken")

    def test_invalid_coordinates_stop_without_clicks(self):
        valid = json.loads(DEFAULT.read_text(encoding="utf-8"))["points"]
        for invalid in ({}, [], {**valid, "1": [-1, 100]}, {**valid, "1": [1280, 100]},
                        {**valid, "1": [100, 720]}, {**valid, "1": [True, 100]},
                        {**valid, "1": [1.5, 100]}, {**valid, "1": [100]}):
            with self.subTest(data=invalid):
                self.save(deepcopy(invalid))
                context = FakeContext()
                self.assertFalse(self.run_action(context))
                self.assertEqual(context.clicks, [])

    def test_missing_resource_stops_cleanly(self):
        context = FakeContext()
        self.assertFalse(self.run_action(context))
        self.assertEqual(context.clicks, [])
        self.assertFalse((self.root / "local/temp/Easy.json").exists())

    def test_nonstandard_frame_does_not_use_default_coordinates(self):
        seed(self.root)
        context = FakeContext(width=640, height=360)
        self.assertFalse(self.run_action(context))
        self.assertEqual(context.clicks, [])
        self.assertFalse((self.root / "local/temp/Easy.json").exists())
        self.save({str(i): [20 * i, 200] for i in range(1, 8)})
        self.assertTrue(self.run_action(context))

    def test_failed_capture_does_not_initialize_or_click(self):
        seed(self.root)
        context = FakeContext(fail_capture=True)
        self.assertFalse(self.run_action(context))
        self.assertEqual(context.clicks, [])
        self.assertFalse((self.root / "local/temp/Easy.json").exists())


    def test_chord_downs_precede_all_ups_without_per_key_wait(self):
        seed(self.root)
        c = FakeContext()
        self.assertTrue(self.run_action(c))
        self.assertEqual(c.events, [("down", i) for i in range(7)] + [("up", i) for i in range(7)])
        self.assertEqual(c.active, {})
        self.assertLess(c.clock.now - 1.0, 0.32)

    def test_failed_down_releases_all_attempted_contacts(self):
        seed(self.root);c=FakeContext();original=c.post_touch_down
        def down(x,y,contact=0):
            job=original(x,y,contact)
            return NS(wait=lambda:NS(succeeded=False)) if contact==2 else job
        c.post_touch_down=down
        self.assertFalse(self.run_action(c))
        self.assertEqual(c.active,{})
        self.assertEqual([e for e in c.events if e[0]=="up"],[("up",0),("up",1),("up",2)])

    def test_down_exception_still_releases_contacts(self):
        seed(self.root);c=FakeContext();original=c.post_touch_down
        def down(x,y,contact=0):
            job=original(x,y,contact)
            if contact==2: raise RuntimeError("injected failure after down")
            return job
        c.post_touch_down=down
        self.assertFalse(self.run_action(c));self.assertEqual(c.active,{})

    def test_stop_during_chord_cleans_up_without_more_downs(self):
        seed(self.root);c=FakeContext();original=c.post_touch_down
        def down(x,y,contact=0):
            job=original(x,y,contact)
            if contact==1: c.tasker.stopping=True
            return job
        c.post_touch_down=down
        self.assertFalse(self.run_action(c));self.assertEqual(c.active,{})
        self.assertEqual([e for e in c.events if e[0]=="down"],[("down",0),("down",1)])

    def test_release_failure_retries_and_cleans_other_contacts(self):
        seed(self.root);c=FakeContext();original=c.post_touch_up;attempts=[]
        def up(contact=0):
            attempts.append(contact)
            if contact==0 and attempts.count(0)==1: return NS(wait=lambda:NS(succeeded=False))
            return original(contact)
        c.post_touch_up=up
        self.assertTrue(self.run_action(c));self.assertEqual(c.active,{})
        self.assertEqual(attempts.count(0),2)

    def test_persistent_release_failure_returns_failure_and_releases_others(self):
        seed(self.root);c=FakeContext();original=c.post_touch_up
        def up(contact=0):
            if contact==0: return NS(wait=lambda:NS(succeeded=False))
            return original(contact)
        c.post_touch_up=up
        self.assertFalse(self.run_action(c));self.assertEqual(set(c.active),{0})
        self.assertEqual([x for x in c.events if x[0]=="up"],[("up",i) for i in range(1,7)])

    def test_status_checks_are_throttled_but_stop_is_not(self):
        seed(self.root);c=FakeContext();self.assertTrue(self.run_action(c))
        checks=[t for n,t in c.recognitions if n=="for_end_concert_success"]
        self.assertEqual(len(checks),2);self.assertGreaterEqual(checks[1]-checks[0],0.25)
        c=FakeContext();c.tasker.stopping=True
        self.assertFalse(self.run_action(c));self.assertEqual(c.events,[])

    def test_timeout_even_when_no_notes_are_detected(self):
        seed(self.root);c=FakeContext();c.image[:]=255;c.end_enabled=False
        with patch.object(music_module,"MUSIC_TIMEOUT",0.05):
            self.assertFalse(self.run_action(c))
        self.assertEqual(c.events,[]);self.assertLess(c.clock.now-1,0.08)

    def test_pause_does_not_send_touches_and_can_stop(self):
        seed(self.root);c=FakeContext()
        def reco(name,image):
            if c.clock.now>1.24: c.tasker.stopping=True
            return NS(hit=name=="for_pause_in_concert")
        c.run_recognition=reco
        self.assertFalse(self.run_action(c));self.assertEqual(c.events,[])

    def test_capture_failure_after_first_chord_has_no_held_touches(self):
        seed(self.root);c=FakeContext();original=c.post_screencap
        def screen():
            if c.clicks: c.fail_capture=True
            return original()
        c.post_screencap=screen
        self.assertFalse(self.run_action(c));self.assertEqual(c.active,{})

    def capture_profile(self):
        p=self.root/"local/music_capture.json";p.parent.mkdir(parents=True,exist_ok=True)
        data={"address":"test:5555","adb_path":"test-adb","agent_path":"test-agent",
              "config":{"extras":{"ld":{"enable":True,"index":0,"path":"test-ld","pid":123}}}}
        p.write_text(json.dumps(data),encoding="utf-8");return p

    def test_fast_capture_profile_survives_generic_gui_info(self):
        self.capture_profile();controller=NS(info={"adb_serial":"test:5555","config":{}},uuid="same")
        fast=NS(uuid="same",close=lambda:None,post_connection=lambda:NS(wait=lambda:NS(succeeded=True)))
        with patch.object(capture_module,"WorkerCapture",return_value=fast) as factory:
            with capture_module.music_capture(controller,self.root) as selected:self.assertIs(selected,fast)
        self.assertEqual(factory.call_args.args, (self.root/"local/music_capture.json", "same"))

    def test_fast_capture_aliases_require_same_actual_uuid(self):
        self.capture_profile();controller=NS(info={"adb_serial":"emulator-5554"},uuid="same")
        fast=NS(uuid="same",close=lambda:None,post_connection=lambda:NS(wait=lambda:NS(succeeded=True)))
        with patch.object(capture_module,"WorkerCapture",return_value=fast):
            with capture_module.music_capture(controller,self.root) as selected:self.assertIs(selected,fast)
        fast.uuid="different"
        with patch.object(capture_module,"WorkerCapture",return_value=fast):
            with self.assertRaises(capture_module.MusicCaptureError):
                with capture_module.music_capture(controller,self.root):pass

    def test_verified_gui_detection_supplies_fresh_pid_and_cleans_temporary(self):
        p=self.capture_profile();legacy=p.read_bytes()
        config={"extras":{"ld":{"enable":True,"pid":999,"index":0,"path":"new-ld"}},
                "mmleo_ldplayer":{"verified":True,"address":"new:5555"}}
        controller=NS(info={"adb_serial":"new:5555","adb_path":"new-adb","agent_path":"new-agent","config":config},uuid="new")
        fast=NS(uuid="new",close=lambda:None,post_connection=lambda:NS(wait=lambda:NS(succeeded=True)))
        def factory(path,uuid):
            self.assertEqual(uuid,"new")
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["config"]["extras"]["ld"]["pid"],999)
            return fast
        with patch.object(capture_module,"WorkerCapture",side_effect=factory):
            with capture_module.music_capture(controller,self.root):pass
        self.assertEqual(p.read_bytes(),legacy)
        self.assertEqual(list((self.root/"local").glob(".music-capture-*")),[])

    def test_fast_capture_failed_connection_or_uuid_mismatch_fails(self):
        self.capture_profile();controller=NS(info={"adb_serial":"test:5555"},uuid="same")
        for success,uuid in [(False,"same"),(True,"other")]:
            fast=NS(uuid=uuid,close=lambda:None,post_connection=lambda:NS(wait=lambda:NS(succeeded=success)))
            with patch.object(capture_module,"WorkerCapture",return_value=fast):
                with self.assertRaises(capture_module.MusicCaptureError):
                    with capture_module.music_capture(controller,self.root):pass

    def test_invalid_fast_profile_never_silently_uses_slow_capture(self):
        p=self.capture_profile();p.write_text("{broken",encoding="utf-8")
        with self.assertRaises(capture_module.MusicCaptureError):
            with capture_module.music_capture(NS(),self.root):pass


    def test_win32_uses_only_left_mouse_contact(self):
        seed(self.root);c=FakeContext();c.info={"type":"win32"}
        self.assertTrue(self.run_action(c))
        self.assertEqual(c.events,[(k,0) for _ in range(7) for k in ("down","up")])
        self.assertEqual(c.active,{})

    def worker_process(self, uuid="same", tail=b""):
        ready=(json.dumps({"uuid":uuid,"info":{"screencap_methods":64}})+"\n").encode()
        process=NS(stdin=io.BytesIO(),stdout=io.BytesIO(ready+tail),poll=lambda:0)
        return process

    def test_worker_decodes_pixels_and_closes_its_pipes(self):
        raw=b"\x01\x02\x03"
        tail=(json.dumps({"shape":[1,1,3],"bytes":3})+"\n").encode()+raw
        process=self.worker_process(tail=tail)
        with patch.object(capture_module.subprocess,"Popen",return_value=process):
            capture=capture_module.WorkerCapture("profile.json","same")
            image=capture.post_screencap().wait().get()
            self.assertEqual(image.tolist(),[[[1,2,3]]]);capture.close()
        self.assertTrue(process.stdout.closed);self.assertTrue(process.stdin.closed)

    def test_worker_uuid_mismatch_closes_its_process_pipes(self):
        process=self.worker_process(uuid="other")
        with patch.object(capture_module.subprocess,"Popen",return_value=process):
            with self.assertRaises(capture_module.MusicCaptureError):
                capture_module.WorkerCapture("profile.json","same")
        self.assertTrue(process.stdout.closed);self.assertTrue(process.stdin.closed)

    def test_worker_reports_truncated_frame(self):
        tail=(json.dumps({"shape":[1,1,3],"bytes":3})+"\n").encode()+b"x"
        process=self.worker_process(tail=tail)
        with patch.object(capture_module.subprocess,"Popen",return_value=process):
            capture=capture_module.WorkerCapture("profile.json","same")
            with self.assertRaises(capture_module.MusicCaptureError):capture.post_screencap()
            capture.close()

    def test_worker_reports_child_error_without_stale_frame(self):
        process=self.worker_process(tail=b'{"error":"capture failed"}\n')
        with patch.object(capture_module.subprocess,"Popen",return_value=process):
            capture=capture_module.WorkerCapture("profile.json","same")
            with self.assertRaisesRegex(capture_module.MusicCaptureError,"capture failed"):
                capture.post_screencap()
            capture.close()


def verify_agent(package, source_agent=False):
    from maa.resource import Resource
    from maa.agent_client import AgentClient
    from maa.controller import CustomController
    from maa.tasker import Tasker, LoggingLevelEnum
    Tasker.set_log_dir(Path("debug/music_player_validation/native"))
    Tasker.set_stdout_level(LoggingLevelEnum.Error)
    Tasker.set_debug_mode(False)
    interface_path = (ROOT / "assets" if source_agent else package) / "interface.json"
    interface = json.loads(interface_path.read_text(encoding="utf-8"))
    music_task = next(task for task in interface["task"] if task["name"] == "临时打歌")
    option = interface["option"][music_task["option"][0]]
    assert option["default_case"] == "快速多点"
    with tempfile.TemporaryDirectory(dir=OUT) as temporary:
        fixture = Path(temporary).resolve()
        assert fixture.is_relative_to(OUT)
        shutil.copytree((ROOT if source_agent else package) / "agent", fixture / "agent",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (fixture / "interface.json").write_text('{"version":"v0.0.0-music-probe"}', encoding="utf-8")
        (fixture / "config").mkdir()
        (fixture / "config/pip_config.json").write_text('{"enable_pip_install":false}', encoding="utf-8")
        target = fixture / "resource/base/data/music/default_easy.json"
        target.parent.mkdir(parents=True)
        shutil.copy2(package / "resource/base/data/music/default_easy.json", target)
        shutil.copytree(package / "resource/base/model/ocr", fixture / "resource/base/model/ocr")
        resource = Resource()
        resource.use_cpu()
        resource_root = (ROOT / "assets" if source_agent else package) / "resource/base"
        assert resource.post_bundle(resource_root).wait().succeeded
        client = AgentClient.create_tcp(0)
        client.set_timeout(5000)
        assert client.bind(resource)
        environment = os.environ.copy()
        environment.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
        with (OUT / "agent.log").open("w", encoding="utf-8") as log:
            process = subprocess.Popen([str(package / "python/python.exe"), "-B", "-u", "agent/main.py", client.identifier],
                                       cwd=fixture, env=environment, stdout=log, stderr=log,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                assert client.connect()

                class Controller(CustomController):
                    def __init__(self):
                        self.clicks = []
                        self.pending_touch = {}
                        self.timeline = None
                        self.on_click = None
                        self.down_times = []
                        self.input_events = []
                        super().__init__()
                    def connect(self): return True
                    def request_uuid(self): return "music-first-run-offline"
                    def screencap(self):
                        if self.timeline is not None:
                            return self.timeline()
                        return np.full((720, 1280, 3), 255 if len(self.clicks) >= 7 else 0, dtype=np.uint8)
                    def click(self, x, y):
                        self.input_events.append(("click", 0))
                        self.clicks.append([x, y])
                        return self.on_click(x, y) if self.on_click else True
                    def touch_down(self, contact, x, y, pressure):
                        self.pending_touch[contact] = (x, y)
                        self.down_times.append(time.monotonic())
                        self.input_events.append(("down", contact))
                        return True
                    def touch_up(self, contact):
                        self.input_events.append(("up", contact))
                        point = self.pending_touch.pop(contact)
                        self.clicks.append(list(point))
                        return self.on_click(*point) if self.on_click else True
                    def swipe(self, *args): return False
                    def start_app(self, *args): return False
                    def stop_app(self, *args): return False

                controller = Controller()
                assert controller.post_connection().wait().succeeded
                tasker = Tasker()
                assert tasker.bind(resource, controller)
                def run_case(pipeline, entry="MusicFirstRunProbe", timeout=16):
                    case = tasker.post_task(entry, pipeline)
                    deadline = time.monotonic() + timeout
                    while not case.done and time.monotonic() < deadline:
                        time.sleep(0.025)
                    if not case.done:
                        tasker.post_stop().wait()
                        case.wait()
                        raise AssertionError("打歌回放未在预期时间结束")
                    return case.succeeded

                pipeline = {"MusicFirstRunProbe": {"recognition": "DirectHit", "action": "Custom", "custom_action": "MusicPlayer"},
                            "for_end_concert_success": {"recognition": "ColorMatch", "roi": [0,0,1,1], "lower": [255,255,255], "upper": [255,255,255]}}
                assert run_case(pipeline)
                cache = fixture / "local/temp/Easy.json"
                assert cache.is_file() and len(controller.clicks) == 7
                clicks = list(controller.clicks)
                cache.write_text("{broken", encoding="utf-8")
                controller.clicks.clear()
                assert not run_case(pipeline)
                assert controller.clicks == [] and cache.read_text(encoding="utf-8") == "{broken"
                cache.write_text(json.dumps(json.loads(DEFAULT.read_text(encoding="utf-8"))["points"]), encoding="utf-8")

                # 从实际任务选项进入同一场景，检查三处点位和控制器调用顺序。
                entry = music_task["entry"]
                expected_events = {
                    "快速多点": [("down", i) for i in range(3)] + [("up", i) for i in range(3)],
                    "逐键点按": [("down", 0), ("up", 0)] * 3,
                }
                input_report = {}
                chord = np.full((720, 1280, 3), 255, dtype=np.uint8)
                chord[0, 0] = 0
                for x, y in clicks[:3]:
                    chord[y, x] = 0
                completed = np.full_like(chord, 255)
                controller.timeline = lambda: completed if len(controller.clicks) >= 3 else chord
                for case in option["cases"]:
                    controller.clicks.clear()
                    controller.input_events.clear()
                    overrides = deepcopy(music_task["pipeline_override"])
                    overrides[entry].update(case["pipeline_override"][entry], recognition="DirectHit")
                    overrides["for_end_concert_success"] = pipeline["for_end_concert_success"]
                    assert run_case(overrides, entry), case["name"]
                    assert controller.clicks == clicks[:3], controller.clicks
                    assert controller.input_events == expected_events[case["name"]], controller.input_events
                    assert not controller.pending_touch
                    input_report[case["name"]] = list(controller.input_events)
                assert input_report.keys() == expected_events.keys()

                # 用真实 OCR 节点产生负载。两个小色块只用来确定可重复的暂停和结束时刻。
                frame = np.random.default_rng(258).integers(0, 256, (720, 1280, 3), dtype=np.uint8)
                for x, y in clicks:
                    frame[y, x] = 255
                x, y = clicks[0]
                frame[y, x] = 0
                playing, paused, ended = frame.copy(), frame.copy(), frame.copy()
                playing[0, :2] = 0
                paused[0, :2] = 85
                ended[0, :2] = 255
                origin = time.monotonic()

                def timeline():
                    elapsed = time.monotonic() - origin
                    if elapsed < 3.0 or 5.0 <= elapsed < 7.5:
                        return paused
                    return playing if elapsed < 9.5 else ended

                controller.timeline = timeline
                controller.down_times.clear()
                pipeline["for_pause_in_concert"] = {
                    "recognition": "ColorMatch", "roi": [0, 0, 1, 1],
                    "lower": [85, 85, 85], "upper": [85, 85, 85],
                }
                pipeline["for_end_concert_success"] = {
                    "recognition": "ColorMatch", "roi": [0, 0, 1, 1],
                    "lower": [255, 255, 255], "upper": [255, 255, 255],
                }
                assert run_case(pipeline)
                times = [t - origin for t in controller.down_times]
                assert times and times[0] >= 3.0, times
                assert not any(6.2 <= t < 7.5 for t in times), times
                stretches = [[t for t in times if start <= t < end] for start, end in ((3, 5), (7.5, 9.5))]
                assert all(len(timestamps) >= 10 for timestamps in stretches), stretches
                gaps = sorted(1000 * (b - a) for timestamps in stretches for a, b in zip(timestamps, timestamps[1:]))
                assert gaps[-1] < 250, gaps
                assert not controller.pending_touch

                # 正在演奏时停止任务，应立即停止按键并顺利回收子进程。
                controller.timeline = lambda: playing
                controller.down_times.clear()
                job = tasker.post_task("MusicFirstRunProbe", pipeline)
                deadline = time.monotonic() + 6
                while not controller.down_times and time.monotonic() < deadline:
                    time.sleep(0.025)
                assert controller.down_times
                stopped = time.monotonic()
                tasker.post_stop().wait()
                job.wait()
                assert job.done and not controller.pending_touch
                assert not any(t > stopped + 0.05 for t in controller.down_times)
                assert time.monotonic() - stopped < 3
                log.flush()
                with (OUT / "agent.log").open(encoding="utf-8") as stream:
                    matches = re.findall(r"后台状态检查(\d+)次、最长([\d.]+)ms", stream.read())
                assert len(matches) >= 3 and int(matches[-2][0]) >= 4, matches
                status_report = {
                    "pause_at_start_and_during_play": True, "resumed": True,
                    "completed_on_end": True, "stopped_and_released": True,
                    "active_phase_taps": sum(map(len, stretches)),
                    "active_phase_max_gap_ms": round(gaps[-1], 1),
                    "active_phase_p95_gap_ms": round(gaps[int(0.95 * (len(gaps) - 1))], 1),
                    "status_scans": int(matches[-2][0]), "max_status_scan_ms": float(matches[-2][1]),
                }

                # 用真实 Agent 执行连续任务，覆盖演奏结束后第一次截图与结算触控。
                active = Image.new("RGB", (1280, 720), "white")
                font = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 26)
                ImageDraw.Draw(active).text((22, 23), "CLEAR", font=font, fill="black")
                active.putpixel((0, 0), (0, 0, 0))
                active.putpixel(tuple(clicks[0]), (0, 0, 0))
                pages = {"playing": np.asarray(active)[:, :, ::-1].copy()}
                paths = {name: ROOT / f".local/music_repeat_samples/{name}.png" for name in ("p1", "p2", "p5")}
                paths["event_pt"] = ROOT / "参考图/活动pt结算页.png"
                for name, path in paths.items():
                    with Image.open(path) as image:
                        pixels = np.asarray(image.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS))
                        pages[name] = pixels[:, :, ::-1].copy()
                pages["p1"][0, 0] = 255
                page = "playing"
                transitions = {"p1": "p2", "p2": "event_pt", "event_pt": "p5"}
                settlement_clicks = []
                controller.clicks.clear()

                def concert_screen():
                    nonlocal page
                    if page == "playing" and controller.clicks:
                        page = "p1"
                    return pages[page].copy()

                def next_settlement(x, y):
                    nonlocal page
                    # 播放中的点按先触发得分帧，结算按钮才会推进页面。
                    if page == "playing" or x < 1000 or y < 590:
                        return True
                    assert page in transitions and 1000 <= x <= 1250 and 590 <= y <= 685, (page, x, y)
                    settlement_clicks.append(page)
                    page = transitions[page]
                    return True

                controller.timeline, controller.on_click = concert_screen, next_settlement
                continuous_entry = next(task["entry"] for task in interface["task"] if task["name"] == "连续演唱会")
                concert_override = {
                    "for_end_concert_success": pipeline["for_end_concert_success"],
                    "ContinuousConcert_EventPtGoalEnabled": {"attach": {"value": True}},
                    "ContinuousConcert_EventPtGoal": {"attach": {"value": "2009788"}},
                }
                assert run_case(concert_override, continuous_entry, timeout=25), (page, settlement_clicks)
                assert settlement_clicks == ["p1", "p2", "event_pt"] and page == "p5"
                assert not controller.pending_touch
                status_report["continuous_settlement_clicks"] = settlement_clicks
            finally:
                client.disconnect()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=5)
    return {"first_run_cache_created":True, "virtual_clicks":clicks,
            "invalid_cache_returns_failure":True, "invalid_cache_clicks":0,
            "live_game_connected":False, "user_package_cache_modified":False,
            "background_status_replay": status_report, "music_input_comparison": input_report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent-package", type=Path)
    parser.add_argument("--source-agent", action="store_true", help="在临时目录验证分支 Agent，重用包内 Python 和资源")
    args = parser.parse_args()
    os.chdir(ROOT)
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(MusicTests))
    report = {"tests_run":result.testsRun, "passed":result.wasSuccessful(), "framework":Library.version(), "live_game_connected":False}
    if result.wasSuccessful() and args.agent_package:
        report["agent"] = verify_agent(args.agent_package.resolve(), args.source_agent)
    (OUT / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
