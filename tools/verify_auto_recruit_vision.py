"""真实MaaFramework模板/OCR离线回归；重排画面只代表合成兼容性，不是手机实测。"""

import argparse
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

import verify_auto_recruit as flow
import numpy as np
from PIL import Image
from maa.controller import CustomController
from maa.custom_action import CustomAction
from maa.resource import Resource
from maa.tasker import Tasker

from custom.action.auto_recruit_vision import RecruitVision, content_box, clip_box

ROOT = flow.ROOT
OUT = ROOT / "debug/auto_recruit_vision"


class OfflineController(CustomController):
    def connect(self): return True
    def request_uuid(self): return "offline-vision-no-game"
    def screencap(self): return np.zeros((720, 1280, 3), dtype=np.uint8)
    def touch_down(self, *args): raise AssertionError("recognition test must not click")
    def touch_up(self, *args): raise AssertionError("recognition test must not click")


CASES = [(1, "Home"), (1, "HomeEntry"), (2, "Lobby"), (2, "Banner"), (3, "Banner"),
         (3, "PoolTitle"), (3, "PoolTickets"), (3, "Pull1"), (3, "Pull10"), (3, "Pull100"),
         (4, "ConfirmTitle"), (4, "ConsumeText"), (4, "BeforeTickets"), (4, "AfterTickets"),
         (4, "ConfirmOK"), (4, "CancelConfirm"), (5, "Touch"), (6, "ResultTitle"),
         (6, "ResultOK"), (6, "ResultTickets"), (6, "Repeat100"), (7, "ConsumeText"),
         (7, "BeforeTickets"), (7, "AfterTickets"), (8, "Skip"), (9, "Repeat1"),
         (9, "ResultTickets"), (10, "BeforeTickets"), (10, "AfterTickets")]

NUMBERS = {(3, "PoolTickets"): 97998, (4, "BeforeTickets"): 97998,
           (4, "AfterTickets"): 97898, (6, "ResultTickets"): 97898,
           (7, "BeforeTickets"): 97898, (7, "AfterTickets"): 97798,
           (9, "ResultTickets"): 96699, (10, "BeforeTickets"): 96677,
           (10, "AfterTickets"): 96577}


class GeometryTests(unittest.TestCase):
    def test_symmetric_black_bars(self):
        image = np.zeros((720, 1600, 3), dtype=np.uint8)
        image[:, 160:1440] = 80
        self.assertEqual(content_box(image), [160, 0, 1280, 720])

    def test_skip_black_header_is_kept(self):
        image = np.full((720, 1280, 3), 80, dtype=np.uint8)
        image[:80] = 0
        image[25:60, 1100:1250] = 255
        self.assertEqual(content_box(image), [0, 0, 1280, 720])

    def test_all_black_frame_is_kept(self):
        self.assertEqual(content_box(np.zeros((720, 1280, 3), dtype=np.uint8)), [0, 0, 1280, 720])

    def test_click_and_ocr_bounds_are_clipped(self):
        self.assertEqual(clip_box([-10, 700, 300, 80], 1280, 720), [0, 700, 290, 20])

    def test_invalid_image_fails_clearly(self):
        vision = RecruitVision(None)
        with self.assertRaises(ValueError):
            vision.recognize("HomeEntry", np.zeros((0, 0, 3), dtype=np.uint8))

    def test_stop_does_not_start_native_recognition(self):
        def forbidden(*args):
            raise AssertionError("stopped recognition must not start")
        context = NS(tasker=NS(stopping=True), run_recognition=forbidden,
                     get_node_data=lambda name: {"recognition": "TemplateMatch", "attach": {
                         "visual": {"fallback": "HomeEntry_OCR"}}})
        self.assertIsNone(RecruitVision(context).recognize("HomeEntry", np.full((720, 1280, 3), 80, dtype=np.uint8)))

    def test_swipe_uses_detected_content(self):
        vision = RecruitVision(None)
        image = np.zeros((720, 1600, 3), dtype=np.uint8)
        image[:, 160:1440] = 80
        vision._prepare(image)
        swipe = vision.action_override("SwipeBanner")["AutoRecruit_SwipeBanner"]
        self.assertTrue(160 < swipe["begin"][0] < 381)
        self.assertGreater(swipe["begin"][1], swipe["end"][1])


def variants(image):
    base = Image.fromarray(image)
    yield "reference", image, [0, 0, 1, 1]
    yield "1080p", np.asarray(base.resize((1920, 1080), Image.Resampling.LANCZOS)).copy(), [0, 0, 1.5, 1.5]
    wide = Image.new("RGB", (1600, 720), (30, 37, 45))
    wide.paste(base, (160, 0))
    yield "20:9_centered_layout", np.asarray(wide).copy(), [160, 0, 1, 1]
    black = Image.new("RGB", (1600, 720), (0, 0, 0))
    black.paste(base, (160, 0))
    yield "20:9_black_bars", np.asarray(black).copy(), [160, 0, 1, 1]
    tablet = Image.new("RGB", (960, 720), (30, 37, 45))
    tablet.paste(base.resize((960, 540), Image.Resampling.LANCZOS), (0, 90))
    yield "4:3_scaled_ui", np.asarray(tablet).copy(), [0, 90, .75, .75]


def verify(directory, quick=False):
    indexes = list(range(1, 11))
    menu_cases = [(11, "MenuButton"), (12, "MenuPanel"), (12, "MenuScout")]
    have_menu_samples = all((directory / f"image{i}.png").is_file() for i in (11, 12))
    if have_menu_samples:
        indexes.extend((11, 12))
    frames = {i: np.asarray(Image.open(directory / f"image{i}.png").convert("RGB").resize(
        (1280, 720), Image.Resampling.LANCZOS))[:, :, ::-1].copy() for i in indexes}
    observations = []
    report = {"live_game_connected": False, "inputs_sent": 0, "synthetic_layouts": True,
              "observations": observations}
    OUT.mkdir(parents=True, exist_ok=True)

    class Probe(CustomAction):
        def run(self, context, argv):
            report["node_form"] = context.get_node_data("AutoRecruit_HomeEntry")
            for index, name in CASES + (menu_cases if have_menu_samples else []):
                reference = None
                for layout, image, transform in variants(frames[index]):
                    if quick and layout != "reference":
                        continue
                    vision = RecruitVision(context)
                    result = vision.recognize(name, image)
                    if layout == "reference" and result:
                        reference = result.box
                    location_ok = False
                    if result and reference:
                        ox, oy, sx, sy = transform
                        x, y, w, h = result.box
                        rx, ry, rw, rh = reference
                        location_ok = (abs(x + w / 2 - (ox + (rx + rw / 2) * sx)) < 12
                                       and abs(y + h / 2 - (oy + (ry + rh / 2) * sy)) < 12)
                    expected_number = NUMBERS.get((index, name))
                    number_ok = expected_number is None or flow.module.read_number(result) == expected_number
                    data = context.get_node_data("AutoRecruit_" + name)["recognition"]
                    template_ok = data["type"] != "TemplateMatch" or bool(result and result.method.startswith("template"))
                    observations.append({"image": index, "node": name, "layout": layout,
                                         "hit": bool(result), "box": result.box if result else None,
                                         "method": result.method if result else None,
                                         "text": getattr(result.best_result, "text", "") if result else "",
                                         "checks": location_ok and number_ok and template_ok})
                    print(json.dumps(observations[-1], ensure_ascii=False), flush=True)
            for index, name in [(3, "ConfirmTitle"), (5, "Skip"), (6, "Repeat1"),
                                (6, "Repeat10"), (9, "Repeat100"), (9, "Repeat10"),
                                (1, "MenuPanel"), (2, "MenuPanel"), (3, "MenuPanel"), (4, "MenuButton")
                                ] + ([(11, "MenuPanel"), (11, "MenuScout"), (12, "MenuButton")]
                                     if have_menu_samples else []):
                result = RecruitVision(context).recognize(name, frames[index])
                observations.append({"image": index, "node": name, "layout": "negative",
                                     "hit": bool(result), "expected": False})
            for node in ("Pull1", "Pull10"):
                only100 = frames[3].copy()
                only100[540:690, 680:1070] = 0
                result = RecruitVision(context).recognize(node, only100)
                observations.append({"node": node, "layout": "100_button_only", "hit": bool(result), "expected": False})
            # 单独移动靠右控件，不能仅靠把整幅16:9截图居中来通过比例检查。
            for index, name, box in [(1, "HomeEntry", [951, 568, 1064, 689]),
                                     (8, "Skip", [1070, 0, 1280, 120]),
                                     (6, "ResultOK", [1030, 600, 1270, 690])]:
                original = RecruitVision(context).recognize(name, frames[index])
                canvas = np.full((720, 1600, 3), 40, dtype=np.uint8)
                canvas[:, :1280] = frames[index]
                x1, y1, x2, y2 = box
                patch = canvas[y1:y2, x1:x2].copy()
                canvas[y1:y2, x1:x2] = 40
                canvas[y1:y2, x1 + 320:x2 + 320] = patch
                result = RecruitVision(context).recognize(name, canvas)
                observations.append({"node": name, "layout": "20:9_right_anchor", "hit": bool(result),
                                     "checks": bool(result and original and result.method == "template"
                                                    and abs(result.box[0] - original.box[0] - 320) < 5)})
            class WithoutTemplates:
                tasker = context.tasker
                get_node_data = context.get_node_data

                def run_recognition(self, node, image, override):
                    data = self.get_node_data(node)["recognition"]
                    return None if data["type"] == "TemplateMatch" else context.run_recognition(node, image, override)

            for index, name in [(1, "HomeEntry"), (2, "Banner"), (4, "ConfirmTitle"), (5, "Touch"), (8, "Skip")]:
                result = RecruitVision(WithoutTemplates()).recognize(name, frames[index])
                observations.append({"node": name, "layout": "ocr_fallback", "hit": bool(result),
                                     "checks": bool(result and result.method == "ocr-fallback")})
            # 无内容、没有票券图标时应拒绝读取余额，不回退到固定数字区域。
            for name in ("PoolTickets", "ConfirmOK", "ResultOK"):
                result = RecruitVision(context).recognize(name, np.zeros_like(frames[3]))
                observations.append({"node": name, "layout": "blank", "hit": bool(result), "expected": False})
            report["passed"] = all(item["hit"] == item.get("expected", True) and item.get("checks", True) for item in observations)
            (OUT / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            return report["passed"]

    resource, controller = Resource(), OfflineController()
    resource.use_cpu()
    assert resource.post_bundle(ROOT / "assets/resource/base").wait().succeeded
    assert controller.post_connection().wait().succeeded
    probe = Probe()
    assert resource.register_custom_action("RecruitVisionProbe", probe)
    tasker = Tasker()
    assert tasker.bind(resource, controller)
    job = tasker.post_task("VisionProbe", {"VisionProbe": {
        "action": "Custom", "custom_action": "RecruitVisionProbe"}}).wait()
    assert job.succeeded, [item for item in observations if item["hit"] != item.get("expected", True) or not item.get("checks", True)]
    print(f"Passed {len(observations)} real-framework visual checks; game inputs: 0")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path, default=ROOT / "local/verification/auto_recruit_samples")
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    tests = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(GeometryTests))
    if not tests.wasSuccessful():
        raise SystemExit(1)
    verify(args.screenshots, args.quick)
