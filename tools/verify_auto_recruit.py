"""离线验证自动海选，不创建 ADB/Win32 控制器，不向游戏发送输入。

用法：.venv/Scripts/python.exe -B tools/verify_auto_recruit.py [--screenshots 图片目录]
图片目录可提供 image1.png ... image7.png；可选 image8.png 为 SKIP，image9.png 为单抽结果页，image10.png 为异常100连确认框。
"""

import argparse
import importlib
import json
import os
import re
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace as NS
import unittest

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "agent"))
module = importlib.import_module("custom.action.auto_recruit")
# 被测模块按生产方式注册 Agent；离线测试在本进程使用 Framework 核心。
import maa
from maa.library import Library
Library.open(Path(maa.__file__).parent / "bin", agent_server=False)
Library.version()
RecruitOptions, RecruitSession = module.RecruitOptions, module.RecruitSession
module.logger.remove()
module.logger.add(sys.stderr, level="WARNING")


def hit(text="", enabled=True):
    return NS(hit=enabled, best_result=NS(text=text), box=[1, 1, 10, 10])


class FakeContext:
    def __init__(self, batch=100, balance=1000, delay=0, repeat=True, banner=True):
        self.batch, self.balance = batch, balance
        self.delay, self.repeat, self.banner = delay, repeat, banner
        self.state = "home"
        self.now = 0
        self.pending = None
        self.actions = []
        self.alert_checks = []
        self.receipt = None
        self.difference = batch
        self.network = False
        self.shortage = False
        self.fail_capture = False
        self.fail_action = False
        self.stop_on_confirm = False
        self.freeze_draw = False
        self.stale_after_confirm = False
        self.popup = None
        self.result_batch = batch
        self.tasker = NS(stopping=False, controller=self)

    def sleep(self, duration):
        self.now += duration

    def transition(self, state):
        self.pending = (self.now + self.delay, state)

    def post_screencap(self):
        if self.pending and self.now >= self.pending[0]:
            self.state = self.pending[1]
            self.pending = None
        return NS(wait=lambda: NS(succeeded=not self.fail_capture, get=lambda: self.state))

    def run_recognition(self, node, image):
        name = node.removeprefix("AutoRecruit_")
        if name in ("NetworkError", "Insufficient"):
            self.alert_checks.append((name, image))
        visible = {}
        if self.network:
            visible["NetworkError"] = "网络连接失败"
        if self.shortage:
            visible["Insufficient"] = "海选招募券不足"
        if image == "home":
            visible.update(Home="等级", HomeEntry="招募")
        elif image == "other_page":
            visible["MenuButton"] = "菜单"
        elif image == "menu":
            visible.update(MenuPanel="道具仓库", MenuScout="招募")
        elif image == "menu_without_scout":
            visible["MenuPanel"] = "道具仓库"
        elif image == "lobby":
            visible["Lobby"] = "上次的结果"
            if self.banner:
                visible["Banner"] = "海选招募"
        elif image == "pool":
            visible.update(PoolTitle="海选招募", Lobby="上次的结果", PoolTickets=str(self.balance))
            visible[f"Pull{self.batch}"] = str(self.batch)
        elif image == "confirm":
            visible.update(ConfirmTitle="海选招募", ConsumeText=self.receipt or f"消耗海选招募券{self.batch}张",
                           BeforeTickets=str(self.balance), AfterTickets=str(self.balance - self.difference),
                           ConfirmOK="OK", CancelConfirm="取消")
        elif image == "touch":
            visible["Touch"] = "TOUCH SCREEN"
        elif image == "skip":
            visible["Skip"] = "SKIP"
        elif image == "warehouse":
            visible.update(WarehouseNotice="新卡片移入休息室", NoticeOK="确认")
        elif image == "close":
            visible["CloseReveal"] = "关闭"
        elif image in ("result", "stale_result"):
            visible.update(ResultTitle="招募结果", ResultOK="OK", ResultTickets=str(self.balance))
            if self.repeat:
                visible[f"Repeat{self.result_batch}"] = f"{self.result_batch}连招募"
        # v5 未命中依然返回对象，确保实现没有用 bool(detail) 判断命中。
        if node.endswith("ConfirmOK") and self.stop_on_confirm:
            self.tasker.stopping = True
        return hit(visible.get(name, ""), name in visible)

    def run_action(self, node, box):
        name = node.removeprefix("AutoRecruit_")
        self.actions.append(name)
        if self.fail_action:
            return NS(success=False)
        if name == "MenuButton":
            self.transition("menu")
        elif name in ("HomeEntry", "MenuScout"):
            self.transition("lobby")
        elif name == "Banner":
            self.transition("pool")
        elif name.startswith("Pull") or name.startswith("Repeat"):
            self.transition("confirm")
        elif name == "ConfirmOK":
            self.balance -= self.batch
            self.result_batch = self.batch
            self.transition("stale_result" if self.stale_after_confirm else "touch")
        elif name == "CancelConfirm":
            self.receipt = None
            self.difference = self.batch
            self.transition("pool")
        elif name == "Touch":
            if not self.freeze_draw:
                self.transition(self.popup or "skip")
        elif name in ("Skip", "NoticeOK", "CloseReveal"):
            self.transition("result")
        elif name == "ResultOK":
            self.transition("pool")
        elif name != "SwipeBanner":
            raise AssertionError(name)
        return NS(success=True)


class LaggyContext(FakeContext):
    """控件可见后延迟接受输入，或直接忽略前几次已成功发送的点击。"""

    def __init__(self, ignored=None, ready_after=None, **kwargs):
        super().__init__(**kwargs)
        self.ignored = dict(ignored or {})
        self.ready_after = ready_after or {}
        self.visible_since = {}
        self.last_state = None
        self.action_times = []

    def post_screencap(self):
        capture = super().post_screencap()
        if self.last_state != self.state:
            self.visible_since[self.state] = self.now
            self.last_state = self.state
        return capture

    def run_action(self, node, box):
        name = node.removeprefix("AutoRecruit_")
        self.action_times.append((name, self.now, self.visible_since.get(self.state, self.now)))
        if name in ("Touch", "Skip"):
            blocked = self.ignored.get(name, 0)
            not_ready = self.now - self.visible_since[self.state] < self.ready_after.get(name, 0)
            if blocked or not_ready:
                if blocked:
                    self.ignored[name] -= 1
                self.actions.append(name)
                return NS(success=True)
        return super().run_action(node, box)


class NumberOCRContext(FakeContext):
    """在实际流程筛选规则之前注入 OCR 文本，覆盖识别和解析两层。"""

    def __init__(self, formatters, **kwargs):
        super().__init__(**kwargs)
        self.formatters = formatters
        self.pipeline = json.loads((ROOT / "assets/resource/base/pipeline/AutoRecruit.json").read_text(encoding="utf-8"))

    def run_recognition(self, node, image):
        detail = super().run_recognition(node, image)
        name = node.removeprefix("AutoRecruit_")
        if detail.hit and name in self.formatters:
            detail.best_result.text = self.formatters[name](int(detail.best_result.text))
            detail.hit = bool(re.fullmatch(self.pipeline[node]["expected"], detail.best_result.text))
        return detail


class SessionTests(unittest.TestCase):
    def execute(self, context, **params):
        options = RecruitOptions.parse({"batch_size": context.batch, "rounds": 2, "timeout": 5, **params})
        session = RecruitSession(context, options, lambda: context.now, context.sleep)
        return session.run(), session

    def test_start_from_another_page_or_open_menu(self):
        for state, navigation in (("other_page", ["MenuButton", "MenuScout"]), ("menu", ["MenuScout"])):
            with self.subTest(state=state):
                ctx = FakeContext(delay=1.2)
                ctx.state = state
                success, session = self.execute(ctx, rounds=1, timeout=10)
                self.assertTrue(success, session.reason)
                self.assertEqual(ctx.actions, navigation + ["Banner", "Pull100", "ConfirmOK", "Touch", "Skip"])
                self.assertEqual(session.completed, 1)
                self.assertEqual(ctx.alert_checks[:2], [("NetworkError", "pool"), ("Insufficient", "pool")])
                self.assertTrue(all(screen in {"pool", "confirm", "touch", "skip", "result"}
                                    for _, screen in ctx.alert_checks))

    def test_menu_without_scout_times_out_without_clicking(self):
        ctx = FakeContext()
        ctx.state = "menu_without_scout"
        success, session = self.execute(ctx)
        self.assertFalse(success)
        self.assertIn("等待识别菜单中的招募", session.reason)
        self.assertEqual(ctx.actions, [])
        self.assertEqual(ctx.alert_checks, [])

    def test_all_batches_two_rounds_with_delayed_frames(self):
        for batch in (1, 10, 100):
            with self.subTest(batch=batch):
                ctx = FakeContext(batch=batch, delay=1.0)
                success, session = self.execute(ctx, timeout=10)
                self.assertTrue(success, session.reason)
                self.assertEqual(session.completed, 2)
                self.assertEqual(ctx.actions.count("ConfirmOK"), 2)
                self.assertEqual(ctx.actions.count(f"Repeat{batch}"), 1)
                self.assertEqual(ctx.actions.count("HomeEntry"), 1)
                self.assertEqual(ctx.actions.count("Touch"), 2)
                self.assertEqual([name for name in ctx.actions if name in ("Touch", "Skip")],
                                 ["Touch", "Skip", "Touch", "Skip"])

    def test_ticket_mode_stops_without_downgrade(self):
        ctx = FakeContext(balance=250)
        success, session = self.execute(ctx, limit_mode="tickets")
        self.assertTrue(success)
        self.assertEqual(session.completed, 2)
        self.assertEqual(ctx.balance, 50)
        self.assertEqual(ctx.actions.count("ConfirmOK"), 2)

    def test_insufficient_before_first_pull(self):
        ctx = FakeContext(balance=99)
        success, session = self.execute(ctx)
        self.assertTrue(success)
        self.assertEqual(session.completed, 0)
        self.assertNotIn("Pull100", ctx.actions)

    def test_wrong_quantity_or_currency_never_confirms(self):
        for text in ("消耗海选招募券10张", "消耗钻石100张"):
            with self.subTest(text=text):
                ctx = FakeContext()
                ctx.receipt = text
                success, _ = self.execute(ctx)
                self.assertFalse(success)
                self.assertNotIn("ConfirmOK", ctx.actions)

    def test_wrong_balance_delta_never_confirms(self):
        ctx = FakeContext()
        ctx.difference = 10
        success, _ = self.execute(ctx)
        self.assertFalse(success)
        self.assertNotIn("ConfirmOK", ctx.actions)

    def test_unknown_confirm_not_adopted(self):
        ctx = FakeContext()
        ctx.state = "confirm"
        ctx.receipt = "消耗钻石100张"
        success, _ = self.execute(ctx)
        self.assertFalse(success)
        self.assertEqual(ctx.actions, [])

    def test_start_from_each_known_screen_and_batch(self):
        for batch in (1, 10, 100):
            for screen in ("home", "lobby", "pool", "confirm", "touch", "skip", "result", "warehouse"):
                with self.subTest(batch=batch, screen=screen):
                    ctx = FakeContext(batch=batch)
                    ctx.state = screen
                    success, session = self.execute(ctx)
                    self.assertTrue(success, session.reason)
                    self.assertEqual(session.completed, 2)
                    self.assertEqual(ctx.actions.count("ConfirmOK"), 2)
                    self.assertEqual(ctx.balance, 1000 - batch * 2)

    def test_previous_animation_and_result_do_not_count_as_new_round(self):
        for screen in ("touch", "skip", "result", "warehouse"):
            with self.subTest(screen=screen):
                ctx = FakeContext()
                ctx.state = screen
                success, session = self.execute(ctx, rounds=1)
                self.assertTrue(success, session.reason)
                self.assertEqual(session.completed, 1)
                self.assertEqual(ctx.actions.count("ConfirmOK"), 1)

    def test_existing_wrong_batch_confirm_cancelled_and_reselected(self):
        ctx = FakeContext()
        ctx.state = "confirm"
        ctx.receipt = "消耗海选招募券10张"
        ctx.difference = 10
        success, session = self.execute(ctx, rounds=1)
        self.assertTrue(success, session.reason)
        self.assertEqual(ctx.actions[0], "CancelConfirm")
        self.assertEqual(ctx.actions.count("Pull100"), 1)
        self.assertEqual(ctx.actions.count("ConfirmOK"), 1)
        self.assertEqual(ctx.balance, 900)

    def test_result_of_different_batch_returns_to_pool(self):
        ctx = FakeContext()
        ctx.state = "result"
        ctx.result_batch = 1
        success, session = self.execute(ctx, rounds=1)
        self.assertTrue(success, session.reason)
        self.assertEqual(ctx.actions[0], "ResultOK")
        self.assertEqual(ctx.actions.count("Pull100"), 1)
        self.assertNotIn("Repeat1", ctx.actions)

    def test_unknown_start_screen_stops_without_clicks(self):
        ctx = FakeContext()
        ctx.state = "unrecognized"
        success, _ = self.execute(ctx)
        self.assertFalse(success)
        self.assertEqual(ctx.actions, [])

    def test_missing_repeat_returns_to_pool_same_batch(self):
        ctx = FakeContext(batch=10, repeat=False)
        success, session = self.execute(ctx)
        self.assertTrue(success, session.reason)
        self.assertEqual(ctx.actions.count("Pull10"), 2)
        self.assertEqual(ctx.actions.count("ResultOK"), 1)

    def test_swipes_are_bounded(self):
        ctx = FakeContext(banner=False)
        ctx.state = "lobby"
        success, _ = self.execute(ctx, max_swipes=2)
        self.assertFalse(success)
        self.assertEqual(ctx.actions, ["SwipeBanner", "SwipeBanner"])
        self.assertEqual(ctx.alert_checks, [])

    def test_user_stop_before_confirm(self):
        ctx = FakeContext()
        ctx.stop_on_confirm = True
        success, session = self.execute(ctx)
        self.assertFalse(success)
        self.assertEqual(session.completed, 0)
        self.assertNotIn("ConfirmOK", ctx.actions)

    def test_network_error_keeps_popup(self):
        ctx = FakeContext()
        ctx.state = "pool"
        ctx.network = True
        success, session = self.execute(ctx)
        self.assertFalse(success)
        self.assertIn("网络或游戏异常", session.reason)
        self.assertEqual(ctx.actions, [])

    def test_shortage_popup_stops(self):
        ctx = FakeContext()
        ctx.state = "confirm"
        ctx.shortage = True
        success, session = self.execute(ctx)
        self.assertTrue(success)
        self.assertIn("票券不足提示", session.reason)
        self.assertEqual(ctx.actions, [])

    def test_animation_timeout_limits_touch_retries_without_extra_consumption(self):
        ctx = FakeContext()
        ctx.freeze_draw = True
        success, session = self.execute(ctx, timeout=30)
        self.assertFalse(success)
        self.assertEqual(session.completed, 0)
        self.assertEqual(ctx.actions.count("Touch"), 3)
        self.assertEqual(ctx.actions.count("ConfirmOK"), 1)
        self.assertNotIn("Repeat100", ctx.actions)

    def test_reveal_controls_wait_before_clicking(self):
        ctx = LaggyContext(ready_after={"Touch": 1.0, "Skip": 1.0})
        success, session = self.execute(ctx, rounds=1)
        self.assertTrue(success, session.reason)
        for name in ("Touch", "Skip"):
            clicks = [(time, since) for control, time, since in ctx.action_times if control == name]
            self.assertEqual(len(clicks), 1)
            self.assertGreaterEqual(clicks[0][0] - clicks[0][1], 1.0)

    def test_ignored_touch_and_skip_clicks_recover_without_extra_rounds(self):
        for batch in (1, 10, 100):
            with self.subTest(batch=batch):
                ctx = LaggyContext(ignored={"Touch": 2, "Skip": 2}, batch=batch)
                success, session = self.execute(ctx, timeout=30)
                self.assertTrue(success, session.reason)
                self.assertEqual(session.completed, 2)
                self.assertEqual(ctx.actions.count("ConfirmOK"), 2)
                self.assertEqual(ctx.actions.count("Touch"), 4)
                self.assertEqual(ctx.actions.count("Skip"), 4)
                self.assertEqual(ctx.balance, 1000 - batch * 2)
                for name in ("Touch", "Skip"):
                    times = [time for control, time, _ in ctx.action_times if control == name][:3]
                    self.assertTrue(all(second - first >= 2.0 for first, second in zip(times, times[1:])))

    def test_slow_transition_does_not_cause_early_retries(self):
        ctx = LaggyContext(delay=1.5)
        success, session = self.execute(ctx, rounds=1, timeout=30)
        self.assertTrue(success, session.reason)
        self.assertEqual(ctx.actions.count("Touch"), 1)
        self.assertEqual(ctx.actions.count("Skip"), 1)

    def test_skip_retries_do_not_extend_thirty_second_deadline(self):
        ctx = LaggyContext(ignored={"Skip": 999})
        ctx.state = "skip"
        success, session = self.execute(ctx, timeout=30)
        self.assertFalse(success)
        self.assertEqual(ctx.actions, ["Skip"] * 3)
        self.assertEqual(session.completed, 0)
        self.assertIn("SKIP已点击3次", session.reason)
        self.assertGreaterEqual(ctx.now, 30)
        self.assertLess(ctx.now, 31)

    def test_user_stop_while_waiting_for_reveal_control(self):
        ctx = LaggyContext()
        ctx.state = "touch"
        def stop_soon(duration):
            ctx.now += duration
            if ctx.now >= 0.8:
                ctx.tasker.stopping = True
        ctx.sleep = stop_soon
        success, session = self.execute(ctx)
        self.assertFalse(success)
        self.assertEqual(ctx.actions, [])
        self.assertEqual(session.completed, 0)

    def test_intermittent_touch_detection_restarts_ready_wait(self):
        class FlickerContext(LaggyContext):
            def run_recognition(self, node, image):
                if node == "AutoRecruit_Touch" and 0.8 <= self.now < 1.6:
                    return hit(enabled=False)
                return super().run_recognition(node, image)
        ctx = FlickerContext()
        ctx.state = "touch"
        success, session = self.execute(ctx, rounds=1, timeout=30)
        self.assertTrue(success, session.reason)
        first_touch = next(time for name, time, _ in ctx.action_times if name == "Touch")
        self.assertGreaterEqual(first_touch, 2.6)

    def test_stale_result_after_confirm_is_not_counted(self):
        ctx = FakeContext()
        ctx.stale_after_confirm = True
        success, session = self.execute(ctx)
        self.assertFalse(success)
        self.assertEqual(session.completed, 0)
        self.assertEqual(ctx.actions.count("ConfirmOK"), 1)
        self.assertNotIn("Repeat100", ctx.actions)

    def test_known_warehouse_and_close_controls(self):
        for state, control in (("warehouse", "NoticeOK"), ("close", "CloseReveal")):
            with self.subTest(state=state):
                ctx = FakeContext()
                ctx.popup = state
                success, session = self.execute(ctx)
                self.assertTrue(success, session.reason)
                self.assertEqual(ctx.actions.count(control), 2)

    def test_capture_and_action_failures(self):
        for failure in ("fail_capture", "fail_action"):
            with self.subTest(failure=failure):
                ctx = FakeContext()
                setattr(ctx, failure, True)
                success, session = self.execute(ctx)
                self.assertFalse(success)
                self.assertEqual(session.completed, 0)

    def test_validation_rejects_invalid_inputs(self):
        for params in ({"batch_size": 2}, {"rounds": "1.5"}, {"rounds": 0}, {"rounds": True},
                       {"rounds": 100001}, {"limit_mode": "forever"}, {"timeout": 0}, {"max_swipes": 0}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                RecruitOptions.parse(params)

    def test_number_parsing(self):
        for text, expected in (("97,998", 97998), ("97，898", 97898), ("0", 0),
                               ("96.577", 96577), ("1.234.567", 1234567), ("1,234,567", 1234567),
                               (" 96 . 577 ", 96577), ("96577", 96577),
                               ("96.57", None), ("96..577", None), ("1234.567", None),
                               ("1,234.567", None), ("1.234,567", None), ("1.5", None),
                               ("97,89", None), ("1/100", None), ("100张", None)):
            with self.subTest(text=text):
                self.assertEqual(module.read_number(hit(text)), expected)
        self.assertIsNone(module.read_number(hit("96.577", enabled=False)))

    def test_dot_thousands_ocr_completes_two_rounds(self):
        dot = lambda value: f"{value:,}".replace(",", ".")
        for fields in (("AfterTickets",), ("PoolTickets", "ResultTickets", "BeforeTickets", "AfterTickets")):
            with self.subTest(fields=fields):
                ctx = NumberOCRContext({name: dot for name in fields}, balance=96677)
                ctx.state = "pool"
                success, session = self.execute(ctx)
                self.assertTrue(success, session.reason)
                self.assertEqual(session.completed, 2)
                self.assertEqual(ctx.actions.count("ConfirmOK"), 2)
                self.assertEqual(ctx.balance, 96477)

    def test_malformed_balance_groups_never_confirm(self):
        for text in ("96.57", "96..577", "96,57", "96,577.000", "1234.567"):
            with self.subTest(text=text):
                ctx = NumberOCRContext({"AfterTickets": lambda value: text}, balance=96677)
                ctx.state = "confirm"
                success, session = self.execute(ctx)
                self.assertFalse(success)
                self.assertEqual(ctx.actions, [])
                self.assertIn("扣券后余额", session.reason)

    def test_dot_balance_wrong_delta_never_confirms(self):
        ctx = NumberOCRContext({"BeforeTickets": lambda value: f"{value:,}",
                                "AfterTickets": lambda value: f"{value - 1:,}".replace(",", ".")}, balance=96677)
        ctx.state = "confirm"
        success, session = self.execute(ctx)
        self.assertFalse(success)
        self.assertEqual(ctx.actions, [])
        self.assertIn("96677 → 96576", session.reason)

    def test_default_confirmation_timeout_remains_thirty_seconds(self):
        ctx = NumberOCRContext({"AfterTickets": lambda value: "96.57"}, balance=96677)
        ctx.state = "confirm"
        options = RecruitOptions.parse({"batch_size": 100})
        pipeline = ctx.pipeline["Entry_AutoRecruit"]["custom_action_param"]
        self.assertEqual(RecruitOptions().timeout, 30)
        self.assertEqual(options.timeout, 30)
        self.assertEqual(pipeline["timeout"], 30)
        session = RecruitSession(ctx, options, lambda: ctx.now, ctx.sleep)
        self.assertFalse(session.run())
        self.assertGreaterEqual(ctx.now, 30)
        self.assertLess(ctx.now, 31)
        self.assertEqual(ctx.actions, [])

    def test_existing_interface_and_flows_unchanged(self):
        original = subprocess.check_output(["git", "-c", f"safe.directory={ROOT.as_posix()}",
                         "show", "HEAD:assets/interface.json"], cwd=ROOT).decode("utf-8")
        old = json.loads(original.replace("TemporaryLive_", "ContinuousConcert_"))
        new = json.loads((ROOT / "assets/interface.json").read_text(encoding="utf-8"))
        for task in old["task"]:
            current = next(item for item in new["task"] if item["entry"] == task["entry"])
            if task["name"] == "临时打歌":
                task = {**task, "doc": current["doc"], "option": ["临时打歌触控方式"]}
            self.assertEqual({k: v for k, v in current.items() if k != "advanced"},
                             {k: v for k, v in task.items() if k != "advanced"})
        migrated = {"巡演执行次数", "选择巡演关卡"}
        for key, value in old["option"].items():
            if key == "临时打歌模式":
                self.assertNotIn(key, new["option"])
                continue
            current = new["option"][key]
            if key in migrated:
                self.assertEqual([case.get("pipeline_override", {}) for case in current["cases"]],
                                 [case.get("pipeline_override", {}) for case in value["cases"]])
            elif key == "游戏内自动打歌":
                self.assertEqual(current, {**value, "description": current["description"]})
            elif key == "连续打歌BP":
                existing = {case["name"] for case in value["cases"]}
                added = {case["name"] for case in current["cases"]} - existing
                self.assertLessEqual(added, {"6 BP", "10 BP"})
                cases = [case for case in current["cases"] if case["name"] in existing]
                self.assertEqual({**current, "cases": cases}, value)
            else:
                self.assertEqual(current, value)
        for key, value in old.get("advanced", {}).items():
            current = new["option"][key]
            self.assertEqual(current["type"], "input")
            self.assertEqual(current["pipeline_override"], value["pipeline_override"])
            self.assertEqual(current["inputs"][0]["name"], value["field"])
            self.assertEqual(current["inputs"][0]["default"], value["default"])
        changed = subprocess.check_output(["git", "-c", f"safe.directory={ROOT.as_posix()}",
                                           "diff", "--name-only"], cwd=ROOT).decode("utf-8")
        self.assertNotIn("pipeline/Recruit.json", changed)
        self.assertNotIn("pipeline/Normal.json", changed)

    def test_interface_combinations_merge_without_losing_parameters(self):
        from maa.resource import Resource
        resource = Resource()
        self.assertTrue(resource.post_bundle(Path("assets/resource/base")).wait().succeeded)
        interface = json.loads((ROOT / "assets/interface.json").read_text(encoding="utf-8"))
        for case in interface["option"]["海选抽取方式"]["cases"]:
            for mode in interface["option"]["海选停止方式"]["cases"]:
                self.assertTrue(resource.override_pipeline(case["pipeline_override"]))
                self.assertTrue(resource.override_pipeline(mode["pipeline_override"]))
                self.assertTrue(resource.override_pipeline({"AutoRecruit_RoundsConfig": {"attach": {"value": "3"}}}))
                options = module.load_options(resource, {})
                self.assertEqual(options.batch_size, case["pipeline_override"]["AutoRecruit_BatchConfig"]["attach"]["value"])
                self.assertEqual(options.limit_mode, mode["pipeline_override"]["AutoRecruit_ModeConfig"]["attach"]["value"])
                self.assertEqual(options.rounds, 3)

    def test_rounds_input_only_under_fixed_mode_and_exported(self):
        from build_recruit_test import make_test_interface
        interface = json.loads((ROOT / "assets/interface.json").read_text(encoding="utf-8"))
        task = next(item for item in interface["task"] if item["entry"] == "Entry_AutoRecruit")
        self.assertNotIn("海选招募轮数", task.get("option", []))
        self.assertNotIn("海选招募轮数", task.get("advanced", []))
        cases = interface["option"]["海选停止方式"]["cases"]
        self.assertEqual(cases[0]["option"], ["海选招募轮数"])
        self.assertNotIn("海选招募轮数", cases[1].get("option", []))
        rounds = interface["option"]["海选招募轮数"]
        self.assertEqual(rounds["type"], "input")
        self.assertEqual(rounds["inputs"][0]["default"], "1")
        exported = make_test_interface(interface)
        self.assertIn("海选招募轮数", exported["option"])
        self.assertEqual(exported["advanced"], {})
        self.assertEqual(len(exported["task"]), 1)

    def test_legacy_rounds_settings_migrate_and_keep_other_choices(self):
        from recruit_test_config import prepare_test_config
        task = {"entry": "Entry_AutoRecruit", "default_check": True,
                "advanced": [{"name": "海选招募轮数", "data": {"海选轮数": "7"}}],
                "option": [{"name": "海选抽取方式", "index": 2}, {"name": "海选停止方式", "index": 1}]}
        original = {"Instance.default.TaskItems": [task], "existing_device": "keep"}
        migrated = prepare_test_config(original)
        result = migrated["Instance.default.TaskItems"][0]
        self.assertNotIn("advanced", result)
        self.assertTrue(result["default_check"])
        self.assertEqual(result["option"][0]["index"], 2)
        self.assertEqual(result["option"][1]["index"], 1)
        self.assertEqual(result["option"][1]["sub_options"][0]["data"]["海选轮数"], "7")
        self.assertEqual(migrated["existing_device"], "keep")
        self.assertIn("advanced", original["Instance.default.TaskItems"][0])
        self.assertEqual(prepare_test_config(migrated), migrated)

    def test_existing_nested_rounds_are_not_reset(self):
        from recruit_test_config import prepare_test_config
        task = {"entry": "Entry_AutoRecruit", "advanced": [{"name": "海选招募轮数", "data": {"海选轮数": "2"}}],
                "option": [{"name": "海选停止方式", "index": 0, "sub_options": [
                    {"name": "海选招募轮数", "data": {"海选轮数": "9"}}]}]}
        config = prepare_test_config({"TaskItems": [task]})
        self.assertEqual(config["TaskItems"][0]["option"][0]["sub_options"][0]["data"]["海选轮数"], "9")


def verify_screenshots(directory):
    import numpy as np
    from PIL import Image
    from maa.controller import CustomController
    from maa.custom_action import CustomAction
    from maa.resource import Resource
    from maa.tasker import Tasker

    frames = [np.asarray(Image.open(directory / f"image{i}.png").convert("RGB").resize((1280, 720)))[:, :, ::-1].copy()
              for i in range(1, 8)]
    has_skip = (directory / "image8.png").is_file()
    if has_skip:
        frames.append(np.asarray(Image.open(directory / "image8.png").convert("RGB").resize((1280, 720)))[:, :, ::-1].copy())
    has_single_result = (directory / "image9.png").is_file()
    if has_single_result:
        if not has_skip:
            frames.append(frames[5])  # 固定 image9 的索引，缺失 SKIP 时不使用该占位帧。
        frames.append(np.asarray(Image.open(directory / "image9.png").convert("RGB").resize((1280, 720)))[:, :, ::-1].copy())
    confirmation_index = None
    if (directory / "image10.png").is_file():
        confirmation_index = len(frames)
        frames.append(np.asarray(Image.open(directory / "image10.png").convert("RGB").resize((1280, 720)))[:, :, ::-1].copy())

    class ReplayController(CustomController):
        def __init__(self):
            self.index = 0
            self.clicks = []
            self.pending_touch = None
            self.rounds = 0
            super().__init__()

        def connect(self): return True
        def request_uuid(self): return "offline-auto-recruit"
        def start_app(self, *args): return False
        def stop_app(self, *args): return False
        def screencap(self): return frames[self.index]
        def swipe(self, *args): return False
        def click_key(self, *args): return False
        def key_down(self, *args): return False
        def key_up(self, *args): return False
        def input_text(self, *args): return False
        def scroll(self, *args): return False
        def touch_down(self, contact, x, y, pressure):
            self.pending_touch = (x, y)
            return True
        def touch_move(self, *args): return False
        def touch_up(self, contact): return self.click(*self.pending_touch)

        def click(self, x, y):
            self.clicks.append([self.index + 1, x, y])
            destinations = {0: (930, 530, 1070, 705, 1), 1: (0, 95, 221, 720, 2),
                            2: (1080, 542, 1260, 681, 3), 3: (653, 527, 844, 611, 4),
                            4: (200, 265, 1080, 435, 7 if has_skip else 5), 5: (775, 600, 1015, 690, 6),
                            6: (653, 527, 844, 611, 4), 7: (1070, 0, 1280, 120, 5),
                            8: (1020, 590, 1270, 700, 2)}
            left, top, right, bottom, target = destinations[self.index]
            if not (left <= x <= right and top <= y <= bottom):
                return False
            if self.index in (3, 6):
                self.rounds += 1
            self.index = target
            return True

    controller = ReplayController()
    assert controller.post_connection().wait().succeeded
    resource = Resource()
    resource.use_cpu()
    assert resource.post_bundle(Path("assets/resource/base")).wait().succeeded
    observations = []

    class Probe(CustomAction):
        def run(self, context, argv):
            vision = module.RecruitVision(context)
            cases = [(0, "HomeEntry"), (1, "Banner"), (2, "PoolTitle"), (2, "PoolTickets"),
                     (2, "Pull1"), (2, "Pull10"), (2, "Pull100"), (3, "ConfirmTitle"),
                     (3, "ConsumeText"), (3, "BeforeTickets"), (3, "AfterTickets"), (3, "ConfirmOK"), (3, "CancelConfirm"),
                     (4, "Touch"), (5, "ResultTitle"), (5, "ResultOK"), (5, "ResultTickets"),
                     (5, "Repeat100"), (6, "ConsumeText"), (6, "BeforeTickets"), (6, "AfterTickets")]
            if has_skip:
                cases.append((7, "Skip"))
            if has_single_result:
                cases.extend((8, name) for name in ("ResultTitle", "ResultOK", "ResultTickets", "Repeat1"))
            if confirmation_index is not None:
                cases.extend((confirmation_index, name) for name in
                             ("ConfirmTitle", "ConsumeText", "BeforeTickets", "AfterTickets", "ConfirmOK"))
            for index, name in cases:
                detail = vision.recognize(name, frames[index])
                observations.append(dict(image=index + 1, node=name, hit=bool(detail and detail.hit),
                                         text=getattr(detail.best_result, "text", "") if detail else None,
                                         method=detail.method if detail else None))
            # 单抽、十连正则不能命中百连按钮，即使强制给出百连区域。
            for name in ("Pull1", "Pull10"):
                only100 = frames[2].copy()
                only100[:, :1070] = 0
                detail = vision.recognize(name, only100)
                observations.append(dict(image=3, node=name + "_on_100", hit=bool(detail and detail.hit), expected=False))
            if has_skip:
                detail = vision.recognize("Skip", frames[4])
                observations.append(dict(image=5, node="Skip_on_touch", hit=bool(detail and detail.hit), expected=False))
            if has_single_result:
                for name in ("Repeat10", "Repeat100"):
                    detail = vision.recognize(name, frames[8])
                    observations.append(dict(image=9, node=name + "_on_single", hit=bool(detail and detail.hit), expected=False))
                detail = vision.recognize("Repeat1", frames[5])
                observations.append(dict(image=6, node="Repeat1_on_100", hit=bool(detail and detail.hit), expected=False))
            return all(item["hit"] == item.get("expected", True) for item in observations)

    probe, action = Probe(), module.AutoRecruit()
    assert resource.register_custom_action("RecruitProbe", probe)
    assert resource.register_custom_action("AutoRecruit", action)
    tasker = Tasker()
    assert tasker.bind(resource, controller)
    probe_job = tasker.post_task("Probe", {"Probe": {"action": "Custom", "custom_action": "RecruitProbe"}}).wait()
    report = {"observations": observations, "live_game_connected": False}
    Path("debug/auto_recruit_validation/screenshots.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    assert probe_job.succeeded, observations
    # Probe 的局部覆盖不应泄漏到任务，显式重置两处识别域。
    pipeline = json.loads((ROOT / "assets/resource/base/pipeline/AutoRecruit.json").read_text(encoding="utf-8"))
    replay_job = tasker.post_task("Entry_AutoRecruit", {**pipeline,
        "AutoRecruit_BatchConfig": {"attach": {"value": 100}},
        "AutoRecruit_RoundsConfig": {"attach": {"value": 2}},
        "Entry_AutoRecruit": {**pipeline["Entry_AutoRecruit"], "custom_action_param": {"timeout": 20}}}).wait()
    skip_clicks = sum(image == 8 for image, _, _ in controller.clicks)
    report.update(replay_succeeded=replay_job.succeeded, confirmations=controller.rounds,
                  virtual_clicks=controller.clicks, skip_clicks=skip_clicks)
    Path("debug/auto_recruit_validation/screenshots.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    assert replay_job.succeeded and controller.rounds == 2 and len(controller.clicks) == (10 if has_skip else 8), report
    assert skip_clicks == (2 if has_skip else 0), report
    starts = [("lobby", 1), ("pool", 2), ("confirm", 3), ("touch", 4), ("result", 5)]
    if has_skip:
        starts.append(("skip", 7))
    if has_single_result:
        starts.append(("single_result_change_to_100", 8))
    report["start_replays"] = []
    for name, index in starts:
        controller.index, controller.rounds, controller.clicks = index, 0, []
        job = tasker.post_task("Entry_AutoRecruit", {**pipeline,
            "AutoRecruit_BatchConfig": {"attach": {"value": 100}},
            "AutoRecruit_RoundsConfig": {"attach": {"value": 1}},
            "Entry_AutoRecruit": {**pipeline["Entry_AutoRecruit"], "custom_action_param": {"timeout": 20}}}).wait()
        result = dict(start=name, succeeded=job.succeeded, new_confirmations=controller.rounds,
                      virtual_clicks=controller.clicks)
        report["start_replays"].append(result)
        Path("debug/auto_recruit_validation/screenshots.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        assert job.succeeded and controller.rounds == 1, result
        if index == 8:
            assert controller.clicks[0][0] == 9 and controller.clicks[0][1] >= 1020, result
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    from maa.tasker import Tasker, LoggingLevelEnum
    from maa.library import Library
    out = ROOT / "debug/auto_recruit_validation"
    out.mkdir(parents=True, exist_ok=True)
    # 输入原图必须放在日志清理范围以外；新日志不再与旧samples共用目录。
    Tasker.set_log_dir(out / "logs")
    Tasker.set_stdout_level(LoggingLevelEnum.Error)
    Tasker.set_debug_mode(False)
    Tasker.set_save_draw(False)
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(SessionTests))
    report = {"framework": Library.version(), "tests_run": result.testsRun, "passed": result.wasSuccessful(),
              "failures": [str(error) for _, error in result.failures + result.errors], "live_game_connected": False}
    if result.wasSuccessful() and args.screenshots:
        try:
            report["screenshots"] = verify_screenshots(args.screenshots)
        except Exception as error:
            report["passed"] = False
            report["failures"].append(repr(error))
            raise
        finally:
            (out / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        (out / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
