"""使用原始截图和虚拟触控验证连续演唱会。"""

import argparse
import json
import sys
from pathlib import Path
from unittest.mock import patch

import maa
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps
from maa.controller import CustomController
from maa.custom_action import CustomAction
from maa.library import Library
from maa.resource import Resource
from maa.tasker import LoggingLevelEnum, Tasker

ROOT = Path(__file__).resolve().parents[1]


def main(package):
    sys.path.insert(0, str((package or ROOT) / "agent"))
    from custom.action.music_repeat import LiveFrame, MusicPlayer, MusicRepeat, song_name

    Library.open(Path(maa.__file__).parent / "bin", agent_server=False)
    out = ROOT / "debug/music_repeat_validation"
    out.mkdir(parents=True, exist_ok=True)
    Tasker.set_log_dir(out / "native")
    Tasker.set_stdout_level(LoggingLevelEnum.Error)
    Tasker.set_debug_mode(False)
    sample_dir = ROOT / ".local/music_repeat_samples"
    images = {name: Image.open(sample_dir / f"{name}.png").convert("RGB").resize((1280, 720))
              for name in ("p1", "p2", "p3", "p4", "p5", "bp1", "bp2", "achievement")}
    with Image.open(ROOT / "参考图/活动pt结算页.png") as raw:
        images["event_pt"] = raw.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
    with Image.open(ROOT / "参考图/资源下载.png") as raw:
        images["download"] = raw.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
    images["event_pt_unreadable"] = images["event_pt"].copy()
    ImageDraw.Draw(images["event_pt_unreadable"]).rectangle((975, 420, 1140, 448),
        fill=images["event_pt"].getpixel((975, 423)))
    fonts = Path("C:/Windows/Fonts")
    latin = ImageFont.truetype(str(fonts / "arialbd.ttf"), 26)
    chinese = ImageFont.truetype(str(fonts / "msyhbd.ttc"), 25)
    anniversary_title = "只属于你的繁星!(10周年版)"
    with Image.open(ROOT / "tools/fixtures/music_repeat/song_title_versions_20261209.png") as strips:
        picker = images["p3"].copy()
        picker.paste(strips.crop((0, 0, 502, 68)), (150, 232))
        picker.paste(strips.crop((0, 74, 350, 172)), (900, 125))
        unit = images["p4"].copy()
        unit.paste(strips.crop((0, 176, 471, 223)), (130, 124))
    images["anniversary_picker"], images["anniversary_unit"] = picker, unit
    original = unit.copy()
    ImageDraw.Draw(original).rectangle((326, 131, 459, 162), fill=unit.getpixel((465, 143)))
    images["original_unit"] = original
    score = images["p1"].copy()
    draw = ImageDraw.Draw(score)
    draw.rectangle((169, 162, 599, 201), fill=score.getpixel((600, 173)))
    draw.text((175, 165), "只属于你的繁星！", font=chinese, fill=(18, 58, 69))
    draw.text((405, 165), "（10周年版）", font=chinese, fill=(18, 58, 69))
    images["anniversary_score"] = score

    def switch_off(image):
        data = np.asarray(image).copy()
        patch = data[598:649, 806:896]
        green = (patch[..., 0] <= 50) & (patch[..., 1] >= 182) & (patch[..., 2] >= 90)
        patch[green] = (197, 233, 217)
        output = Image.fromarray(data)
        draw = ImageDraw.Draw(output)
        draw.rectangle((812, 653, 890, 687), fill=(235, 248, 242))
        draw.text((850, 674), "OFF", font=latin, fill=(18, 58, 69), anchor="mm")
        return output

    images["auto_off"] = switch_off(images["p4"])
    cost2 = images["p4"].copy()
    draw = ImageDraw.Draw(cost2)
    draw.rectangle((626, 605, 682, 642), fill=cost2.getpixel((627, 609)))
    draw.text((652, 626), "-2", font=latin, fill="white", anchor="mm")
    images["cost2"] = cost2
    debited = cost2.copy()
    draw = ImageDraw.Draw(debited)
    draw.rectangle((380, 34, 484, 60), fill=debited.getpixel((379, 37)))
    draw.text((431, 47), "27/30", font=latin, fill="white", anchor="mm")
    images["after_debit"] = debited

    alt = images["p4"].copy()
    # 还原实机漏检帧的两个搜索区，供实际选队与点击重试回放使用。
    with Image.open(ROOT / "tools/fixtures/music_repeat/team_arrows_20261126.png") as arrows:
        alt.paste(arrows.crop((0, 0, 76, 106)), (0, 299))
        alt.paste(arrows.crop((76, 0, 154, 106)), (1202, 299))
    draw = ImageDraw.Draw(alt)
    draw.rectangle((97, 196, 365, 247), fill=alt.getpixel((94, 207)))
    draw.text((108, 207), "测试队", font=chinese, fill=(18, 58, 69))
    orange = alt.copy()
    with Image.open(ROOT / "tools/fixtures/music_repeat/team_arrows_20261206.png") as arrows:
        orange.paste(arrows.crop((0, 0, 76, 106)), (0, 299))
        orange.paste(arrows.crop((76, 0, 154, 106)), (1202, 299))
    images["other"] = orange
    left_only = orange.copy()
    ImageDraw.Draw(left_only).rectangle((1201, 297, 1279, 409), fill=(49, 24, 85))
    images["left_only"] = left_only
    original_picker = ROOT / "参考图/演唱会页面.png"
    with Image.open(original_picker) as picker:
        images["difficulty_picker"] = picker.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
    failure_layout = images["difficulty_picker"].copy()
    with Image.open(ROOT / "tools/fixtures/music_repeat/difficulty_pointer_20261129.png") as row:
        failure_layout.paste(row, (650, 420))
    images["difficulty_pointer_failure"] = failure_layout
    for page, filename in (("home", "主界面.png"), ("menu", "目录界面.png")):
        with Image.open(ROOT / "参考图" / filename) as entry_screen:
            images[page] = entry_screen.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
    images["entrance_loading"] = Image.new("RGB", (1280, 720))
    recovery_samples = (
        ("恢复1BP", "bp不足1bp打歌.png", 0, 1, 1, 0),
        ("恢复2BP", "BP不足3bp打歌.png", 1, 2, 1, 0),
        ("恢复3BP", "BP不足2bp打歌.png", 1, 3, 2, 0),
        ("恢复6BP", "BP不足6bp打歌.png", 1, 6, 5, 0),
        ("恢复10BP", "bp不足10bp打歌.png", 1, 10, 9, 0),
        ("恢复30BP", "BP不足30bp打歌.png", 1, 30, 29, 0),
        ("钻石回复", "bp不足钻石恢复.png", 0, 30, 0, 600),
        ("组合回复", "bp不足打歌回复道具和钻石组合回复.png", 0, 30, 8, 440),
    )
    for sample, filename, *_ in recovery_samples:
        with Image.open(ROOT / "参考图" / filename) as recovery:
            images[sample] = recovery.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
    unknown_cost = images["恢复30BP"].copy()
    extra_item = images["组合回复"].crop((689, 345, 792, 387))
    unknown_cost.paste(extra_item, (850, 345))
    images["额外消耗"] = unknown_cost
    picked = images["difficulty_picker"].copy()
    pointer = picked.crop((707, 498, 743, 527))
    picked.paste(images["difficulty_picker"].crop((829, 498, 865, 527)), (707, 498))
    picked.paste(pointer, (829, 498))
    images["difficulty_normal"] = picked
    normal_unit = images["p4"].copy()
    image_root = (package or ROOT / "assets") / "resource/base/image"
    with Image.open(image_root / "难度上标_普通.png") as badge:
        normal_unit.paste(badge.convert("RGB"), (87, 96))
    images["unit_normal"] = normal_unit

    selected2 = images["bp1"].copy()
    options = images["bp1"]
    selected2.paste(options.crop((816, 186, 999, 255)), (816, 296))
    selected2.paste(options.crop((816, 296, 999, 365)), (816, 186))
    images["bp2_selected"] = selected2
    zero_selected = images["bp2"].copy()
    zero_selected.paste(options.crop((816, 186, 999, 255)), (816, 186))
    zero_selected.paste(options.crop((816, 296, 999, 365)), (816, 296))
    images["zero_selected"] = zero_selected
    bottom = options.copy()
    draw = ImageDraw.Draw(bottom)
    draw.rectangle((318, 417, 366, 459), fill=bottom.getpixel((321, 419)))
    draw.text((342, 440), "30", font=latin, fill="white", anchor="mm")
    images["bp_bottom"] = bottom
    for target in (6, 10):
        rows = bottom.copy()
        draw = ImageDraw.Draw(rows)
        draw.rectangle((318, 417, 366, 459), fill=rows.getpixel((321, 419)))
        draw.text((342, 440), str(target), font=latin, fill="white", anchor="mm")
        images[f"bp_{target}"] = rows
    frames = {name: np.asarray(img, dtype=np.uint8)[:, :, ::-1].copy() for name, img in images.items()}

    def action(next_page, left, top, right, bottom):
        return next_page, (left, top, right, bottom)

    class Controller(CustomController):
        def __init__(self):
            self.page = "p1"
            self.clicks = []
            self.applied_clicks = []
            self.actions = {}
            self.swipes = []
            self.ignored_clicks = set()
            self.delayed_updates = {}
            self.pending_frames = []
            self.popup_after_frames = {}
            super().__init__()

        def connect(self):
            return True

        def request_uuid(self):
            return "music-repeat-offline"

        def screencap(self):
            if self.pending_frames:
                return frames[self.pending_frames.pop(0)].copy()
            if self.page in self.popup_after_frames:
                remaining = self.popup_after_frames[self.page]
                if remaining == 0:
                    del self.popup_after_frames[self.page]
                    self.page = "achievement"
                else:
                    self.popup_after_frames[self.page] = remaining - 1
            return frames[self.page].copy()

        def click(self, x, y):
            next_page, (left, top, right, bottom) = self.actions[self.page]
            assert left <= x < right and top <= y < bottom, (self.page, x, y)
            assert not self.pending_frames, (self.page, self.pending_frames)
            self.clicks.append(self.page)
            attempt = self.page, self.clicks.count(self.page)
            if attempt in self.ignored_clicks:
                self.ignored_clicks.remove(attempt)
                return True
            self.applied_clicks.append(self.page)
            self.pending_frames.extend(self.delayed_updates.get(self.page, ()))
            self.page = next_page
            return True

        def get_features(self):
            return 0

        def swipe(self, x1, y1, x2, y2, duration):
            assert self.page == "bp1" and 665 <= x1 <= 715 and y1 != y2
            self.swipes.append(self.page)
            self.page = "bp_bottom" if y1 > y2 else "bp2"
            return True

    resources = Resource()
    resources.use_cpu()
    assert resources.post_bundle((package or ROOT / "assets") / "resource/base").wait().succeeded
    boxes = []
    orange_boxes = []
    layout_checks = []
    control_checks = []
    entrance_checks = []
    recovery_checks = []

    probe_completed = False

    class ArrowProbe(CustomAction):
        def run(self, context, args):
            nonlocal probe_completed
            def arrow_boxes(image):
                bgr = np.asarray(image.convert("RGB"))[:, :, ::-1].copy()
                frame = LiveFrame(context, bgr, {})
                return [frame.team_arrow(side) for side in ("Left", "Right")]

            boxes.extend(arrow_boxes(alt))
            assert boxes[0] == [9, 312, 55, 85] and boxes[1] and boxes[1][0] >= 1210, boxes
            orange_boxes.extend(arrow_boxes(orange))
            assert orange_boxes == [[10, 311, 55, 85], [1213, 311, 58, 84]], orange_boxes
            for side in ("Left", "Right"):
                params = context.get_node_data("ContinuousConcert_" + side)["recognition"]["param"]
                assert params["threshold"] == [0.7] and params["green_mask"] is True
                assert params["template"] == [f"ContinuousConcert/team_{side.lower()}_masked.png"]
            assert arrow_boxes(left_only) == [orange_boxes[0], None]
            assert all(arrow_boxes(images["p4"]))
            reversed_arrows = alt.copy()
            for rect in ((0, 299, 76, 405), (1202, 299, 1280, 405)):
                reversed_arrows.paste(alt.crop(rect).transpose(Image.Transpose.FLIP_LEFT_RIGHT), rect)
            assert arrow_boxes(reversed_arrows) == [None, None]
            assert arrow_boxes(Image.new("RGB", (1280, 720), "yellow")) == [None, None]
            assert all(arrow_boxes(images[p]) == [None, None] for p in ("p1", "p2", "p3", "p5"))
            assert all(arrow_boxes(orange.resize((320, 180))))
            assert arrow_boxes(reversed_arrows.resize((320, 180))) == [None, None]

            # 对两端实际点击中心作断言，避免“识别成功但点击偏移”。
            def verify(label, image, sx, sy, offsets, dy):
                found = arrow_boxes(image)
                for expected, actual, dx in zip(boxes, found, offsets):
                    assert actual is not None, (label, found)
                    ex, ey, ew, eh = expected
                    ax, ay, aw, ah = actual
                    assert abs(ax + aw / 2 - (dx + (ex + ew / 2) * sx)) <= max(3, 4 * sx), (label, found)
                    assert abs(ay + ah / 2 - (dy + (ey + eh / 2) * sy)) <= max(3, 4 * sy), (label, found)
                layout_checks.append(label)

            for w, h in ((320, 180), (640, 360), (854, 480), (1280, 720), (1920, 1080),
                         (2560, 1440), (3840, 2160), (1024, 768), (1920, 1200), (2560, 1080)):
                verify(f"{w}x{h}", alt.resize((w, h)), w / 1280, h / 720, (0, 0), 0)

            for w, h in ((1024, 768), (2560, 1080), (1080, 1920)):
                scale = min(w / 1280, h / 720)
                game = alt.resize((round(1280 * scale), round(720 * scale)))
                dx, dy = (w - game.width) // 2, (h - game.height) // 2
                for bg in ("black", "navy"):
                    canvas = Image.new("RGB", (w, h), bg)
                    canvas.paste(game, (dx, dy))
                    verify(f"{w}x{h}-{bg}-center", canvas, scale, scale, (dx, dx), dy)

            game = alt.resize((1920, 1080))
            wide = Image.new("RGB", (2560, 1080), "navy")
            wide.paste(game.crop((0, 0, 960, 1080)), (0, 0))
            wide.paste(game.crop((960, 0, 1920, 1080)), (1600, 0))
            verify("2560x1080-edges", wide, 1.5, 1.5, (0, 640), 0)
            for label, transform in (
                ("base", lambda image: image),
                ("854x480", lambda image: image.resize((854, 480), Image.Resampling.LANCZOS)),
                ("1024x768-stretch", lambda image: image.resize((1024, 768), Image.Resampling.LANCZOS)),
                ("ultrawide-center", lambda image: ImageOps.expand(image, (160, 0, 160, 0), fill="navy")),
                ("black-bars", lambda image: ImageOps.expand(image, (32, 24, 32, 24), fill="black")),
            ):
                def live(page):
                    bgr = np.asarray(transform(images[page]))[:, :, ::-1].copy()
                    return LiveFrame(context, bgr, {})

                view = live("other")
                assert all(view.team_arrow(side) for side in ("Left", "Right")), label
                for page, screen, button in (("p1", "score", "Continue"), ("p2", "rewards", "Continue"),
                                             ("p3", "picker", "PickSong"), ("p4", "unit", "Start"),
                                             ("p5", "fans", "Fans")):
                    view = live(page)
                    assert view.screen(("score", "rewards", "picker", "unit", "fans")) == screen, (page, label)
                    assert view.button(button) and button in view.image_boxes, (page, label, button)
                    control_checks.append((label, button))
                event = live("event_pt")
                assert event.screen(("event_pt",)) and event.event_total_pt() == 2_009_788, label
                assert event.button("EventNext") and "EventNext" in event.image_boxes, label
                assert live("event_pt_unreadable").event_total_pt() is None, label
                assert all(live(page).screen(("event_pt",)) is None for page in ("p1", "p2", "p4", "p5")), label
                view = live("anniversary_picker")
                assert view.screen(("picker",)) == "picker", label
                assert song_name(view.text("PickerSong")) == anniversary_title, (label, view.text("PickerSong"))
                view = live("anniversary_unit")
                assert view.screen(("unit",)) == "unit", label
                assert song_name(view.text("UnitSong")) == anniversary_title, (label, view.text("UnitSong"))
                download = live("download")
                assert download.download_visible() and download.button("DownloadConfirm"), label
                assert "DownloadConfirm" in download.image_boxes, label
                assert all(not live(page).download_visible() for page in ("p4", "bp1", "achievement", "event_pt")), label
                view = live("bp1")
                assert view.match("BPTitle") and view.button("CloseBP") and "CloseBP" in view.image_boxes, label
                assert view.bp_rows()[2][0] == "确定", (label, view.bp_rows())
                assert 0 not in view.bp_rows(), label
                view = live("bp2")
                assert view.match("BPTitle") and view.bp_rows()[0][0] == "确定", (label, view.bp_rows())
                for target in (6, 10):
                    view = live(f"bp_{target}")
                    assert view.match("BPTitle") and view.bp_rows()[target][0] == "确定", (label, target)
                view = live("achievement")
                assert view.achievement_visible() and view.button("歌曲奖励达成_NC"), label
                view = live("difficulty_picker")
                assert view.screen(("picker",)), label
                for target in ("简单", "普通", "困难", "专家"):
                    box, selected = view.picker_difficulty(target)
                    assert box and selected == (target == "简单"), (label, target, box, selected)
                view = live("difficulty_normal")
                assert view.screen(("picker",)) and view.picker_difficulty("普通")[1], label
                view = live("difficulty_pointer_failure")
                assert view.screen(("picker",)) and view.picker_difficulty("简单")[1], label
                assert not view.picker_difficulty("普通")[1], label
                for target in ("困难", "专家"):
                    difficulty_box, selected = view.picker_difficulty(target)
                    assert difficulty_box and not selected, (label, target, difficulty_box)
                for page, name in (("home", "HomeConcert"), ("menu", "MenuConcert")):
                    view = live(page)
                    assert view.screen(("menu", "home")) == page, (page, label)
                    box = view.button(name)
                    assert box and name in view.image_boxes, (page, label, box)
                    entrance_checks.append((label, page))
                assert all(live(page).screen(("menu", "home")) is None
                           for page in ("p1", "p2", "p3", "p4", "p5")), label
                for sample, _, current, target, whistles, diamonds in recovery_samples:
                    quote = live(sample).recovery_quote(current, target)
                    assert quote and quote[1:] == (whistles, diamonds), (sample, label, quote)
                    assert live(sample).recovery_quote(current, target + 1) is None, (sample, label)
                    recovery_checks.append((label, target, whistles, diamonds))
                assert live("额外消耗").recovery_quote(1, 30) is None, label
                assert live("p4").recovery_quote(0, 1) is None, label

            for fallback, expected_width in ((("HomeConcert",), 109), (("HomeConcert", "ConcertEntry"), 76)):
                view = LiveFrame(context, frames["home"], {})
                locate = view.visual

                def missing_variants(name, area=None):
                    return None if name in fallback else locate(name, area)

                with patch.object(view, "visual", side_effect=missing_variants):
                    assert view.screen(("menu", "home")) == "home"
                    assert view.button("HomeConcert")[2] == expected_width
            for name in ("event_pt", "p1", "p2", "p4", "p5"):
                small = np.asarray(images[name].resize((320, 180), Image.Resampling.LANCZOS))[:, :, ::-1].copy()
                view = LiveFrame(context, small, {})
                if name == "event_pt":
                    assert view.screen(("event_pt",)) and view.event_total_pt() == 2_009_788
                    assert 250 < view.button("EventNext")[0] < 300
                else:
                    assert view.screen(("event_pt",)) is None, name
            download = LiveFrame(context, frames["download"], {})
            with patch.object(download, "visual", return_value=None):
                assert download.download_visible() and download.button("DownloadConfirm")
                assert "DownloadConfirm" not in download.image_boxes
            small = np.asarray(images["download"].resize((320, 180), Image.Resampling.LANCZOS))[:, :, ::-1].copy()
            download = LiveFrame(context, small, {})
            assert download.download_visible()
            x, y, w, h = download.button("DownloadConfirm")
            assert 173 <= x + w // 2 <= 198 and 135 <= y + h // 2 <= 151
            anniversary = LiveFrame(context, frames["anniversary_picker"], {})
            assert anniversary.screen(("picker",)) == "picker"
            with patch.object(anniversary, "text_result", return_value=None):
                assert song_name(anniversary.text("PickerSong")) == anniversary_title
            original = LiveFrame(context, frames["original_unit"], {})
            assert original.screen(("unit",)) == "unit"
            assert song_name(original.text("UnitSong")) == "只属于你的繁星!"
            unit_small = images["anniversary_unit"].resize((640, 360), Image.Resampling.LANCZOS)
            low_resolution = LiveFrame(context, np.asarray(unit_small)[:, :, ::-1].copy(), {})
            assert low_resolution.screen(("unit",)) == "unit"
            assert song_name(low_resolution.text("UnitSong")) == anniversary_title
            bp_zero = LiveFrame(context, frames["bp2"], {})
            read = bp_zero.text

            def punctuation(name, region=None):
                if name == "BPAmount" and region[1] < 250:
                    return ""
                if name == "BPRowCost" and region[1] < 250:
                    return "。消耗"
                return read(name, region)

            with patch.object(bp_zero, "text", side_effect=punctuation):
                assert bp_zero.bp_rows()[0][0] == "确定"
            visual = bp_zero.visual
            with patch.object(bp_zero, "visual", side_effect=lambda name, area=None:
                              None if name == "BPAmount0" else visual(name, area)):
                assert bp_zero.bp_rows()[0][0] == "确定"
            for size in ((640, 360), (854, 480), (1024, 768), (1280, 720), (1920, 1080), (2560, 1080)):
                off = np.asarray(images["auto_off"].resize(size))[:, :, ::-1].copy()
                view = LiveFrame(context, off, {})
                assert view.match("Unit") and view.auto_state() is False, size
            ring_image = Image.new("RGB", (1280, 720), (24, 13, 26))
            with Image.open(next(image_root.glob("音符目标5__*.png"))) as raw_ring:
                ring = raw_ring.convert("RGB")
                for x, y in ((119, 349), (431, 625), (848, 625), (1161, 350)):
                    ring_image.paste(ring, (x - ring.width // 2, y - ring.height // 2))
            ring_frame = LiveFrame(context, np.asarray(ring_image)[:, :, ::-1].copy(), {})
            assert not ring_frame.match("MusicTargetAreaSearch") and ring_frame.playing_visible()
            probe_completed = True
            return self.RunResult(success=True)

    assert resources.register_custom_action("ArrowProbe", ArrowProbe())
    assert resources.register_custom_action("MusicRepeat", MusicRepeat())
    controller = Controller()
    assert controller.post_connection().wait().succeeded
    tasker = Tasker()
    assert tasker.bind(resources, controller)
    assert tasker.post_task("ArrowProbe", {"ArrowProbe": {
        "action": "Custom", "custom_action": "ArrowProbe"}}).wait().succeeded
    assert probe_completed

    interface = json.loads(((package or ROOT / "assets") / "interface.json").read_bytes())
    option = interface["option"]
    entry = next(task["entry"] for task in interface["task"] if task["name"] == "连续演唱会")
    playing_task = next(task for task in interface["task"] if task["name"] == "临时打歌")
    assert entry != playing_task["entry"] and playing_task["option"] == ["临时打歌触控方式"]
    params = {}
    for label, choice in [("连续演唱会触控方式", "快速多点"), ("游戏内自动打歌", "Yes"),
                          ("连续打歌BP", "2 BP"), ("连续打歌队伍", "按队名选择")]:
        selected = next(case for case in option[label]["cases"] if case["name"] == choice)
        for node, overrides in selected.get("pipeline_override", {}).items():
            params.setdefault(node, {}).update(overrides)
    params["ContinuousConcert_RoundsConfig"] = {"attach": {"value": 2}}
    params["ContinuousConcert_TeamNameConfig"] = {"attach": {"value": "刷粉"}}

    controller.actions = {
        "p1": action("p2", 1025, 597, 1250, 680), "p2": action("p5", 1025, 597, 1250, 680),
        "p5": action("p3", 1000, 595, 1250, 685), "p3": action("other", 965, 555, 1215, 635),
        "other": action("auto_off", 1210, 300, 1279, 410),
        "auto_off": action("p4", 804, 593, 899, 650), "p4": action("bp1", 565, 640, 700, 695),
        "bp1": action("bp2_selected", 850, 292, 1000, 365),
        "bp2_selected": action("cost2", 540, 570, 754, 674),
        "cost2": action("p1", 906, 594, 1204, 708)
    }
    # 各流程按钮模拟一次没有被游戏接收的点击。
    ignored = {(page, 1) for page in controller.actions}
    ignored.difference_update({("p2", 1), ("p5", 1)})
    ignored.update({("p2", 2), ("p5", 2)})
    controller.ignored_clicks = ignored.copy()
    # 关闭弹窗后 BP 档位延迟刷新；开场已扣 BP 时，组合页还会短暂可见。
    controller.delayed_updates = {"bp2_selected": ["p4"] * 3, "cost2": ["after_debit"] * 14}
    with patch.object(MusicPlayer, "run", side_effect=AssertionError("游戏自动开启时不应调用打歌动作")):
        result = tasker.post_task(entry, params).wait()
    assert result.succeeded, controller.clicks
    cycle = ["p5", "p3", "other", "auto_off", "p4", "bp1", "bp2_selected", "cost2", "p1", "p2"]
    expected = ["p1", "p2"] + cycle * 2
    assert controller.applied_clicks == expected, controller.applied_clicks
    assert not controller.ignored_clicks and len(controller.clicks) == len(expected) + len(ignored)
    assert controller.page == "p5"
    controller.delayed_updates.clear()

    # 右箭头不可用时，左箭头也在原队伍未改变的前提下重试。
    controller.page, controller.clicks = "left_only", []
    controller.ignored_clicks = {("left_only", 1)}
    controller.actions = {
        "left_only": action("cost2", 0, 302, 75, 407),
        "cost2": action("p1", 906, 594, 1204, 708),
        "p1": action("p2", 1025, 597, 1250, 680),
        "p2": action("p5", 1025, 597, 1250, 680),
    }
    params["ContinuousConcert_RoundsConfig"] = {"attach": {"value": 1}}
    assert tasker.post_task(entry, params).wait().succeeded, controller.clicks
    assert controller.clicks == ["left_only", "left_only", "cost2", "p1", "p2"]

    # 弹窗可能先于得分页出现，也可能盖住已识别但还没点击“继续”的得分页。
    for first_result, popup_after_frames in (("achievement", {}), ("p1", {"p1": 2})):
        controller.page, controller.clicks = "cost2", []
        controller.ignored_clicks = {("achievement", 1)}
        controller.popup_after_frames = popup_after_frames
        controller.actions = {
            "cost2": action(first_result, 906, 594, 1204, 708),
            "achievement": action("p1", 527, 584, 754, 662),
            "p1": action("p2", 1025, 597, 1250, 680),
            "p2": action("p5", 1025, 597, 1250, 680),
        }
        assert tasker.post_task(entry, params).wait().succeeded, controller.clicks
        assert controller.clicks == ["cost2", "achievement", "achievement", "p1", "p2"]
        assert controller.page == "p5" and not controller.popup_after_frames

    # 缺 BP 时，即使队名、自动状态和档位都命中也不能点开始。
    controller.page, controller.clicks = "p4", []
    params["ContinuousConcert_AutoConfig"] = {"attach": {"value": False}}
    params["ContinuousConcert_BPConfig"] = {"attach": {"value": 30}}
    frame = images["p4"].copy()
    draw = ImageDraw.Draw(frame)
    draw.rectangle((626, 605, 685, 642), fill=frame.getpixel((627, 609)))
    draw.text((652, 626), "-30", font=latin, fill="white", anchor="mm")
    frames["budget29"] = np.asarray(frame, dtype=np.uint8)[:, :, ::-1].copy()
    frames["auto_off"] = np.asarray(switch_off(frame), dtype=np.uint8)[:, :, ::-1].copy()
    controller.page = "budget29"
    controller.actions = {"budget29": action("auto_off", 804, 593, 899, 650)}
    assert not tasker.post_task(entry, params).wait().succeeded
    assert controller.clicks == ["budget29"] and controller.page == "auto_off"

    # 部分露出的 30 BP 行必须在滚动后才选择。
    budget30 = frame.copy()
    draw = ImageDraw.Draw(budget30)
    draw.rectangle((380, 34, 484, 60), fill=budget30.getpixel((379, 37)))
    draw.text((431, 47), "30/30", font=latin, fill="white", anchor="mm")
    frames["budget30"] = np.asarray(budget30, dtype=np.uint8)[:, :, ::-1].copy()
    controller.page, controller.clicks = "p4", []
    controller.actions = {
        "p4": action("bp1", 565, 640, 700, 695), "bp_bottom": action("budget30", 850, 410, 1000, 474),
        "budget30": action("p1", 906, 594, 1204, 708),
        "p1": action("p2", 1025, 597, 1250, 680), "p2": action("p5", 1025, 597, 1250, 680),
    }
    params["ContinuousConcert_AutoConfig"] = {"attach": {"value": True}}
    params["ContinuousConcert_RoundsConfig"] = {"attach": {"value": 1}}
    assert tasker.post_task(entry, params).wait().succeeded, controller.clicks
    assert controller.swipes == ["bp1"] and controller.clicks == list(controller.actions)

    # 自动已开启的回放只容许设置、开场与结算点击。关闭后则进入原打歌动作。
    playing = Image.new("RGB", (1280, 720), "white")
    ImageDraw.Draw(playing).text((18, 22), "CLEAR", font=latin, fill="black")
    frames["playing"] = np.asarray(playing, dtype=np.uint8)[:, :, ::-1].copy()
    frames["manual"] = np.asarray(switch_off(cost2), dtype=np.uint8)[:, :, ::-1].copy()
    controller.page, controller.clicks = "manual", []
    controller.actions = {
        "manual": action("playing", 906, 594, 1204, 708),
        "p1": action("p2", 1025, 597, 1250, 680),
        "p2": action("p5", 1025, 597, 1250, 680),
    }
    params["ContinuousConcert_AutoConfig"] = {"attach": {"value": False}}
    params["ContinuousConcert_BPConfig"] = {"attach": {"value": 2}}
    params[entry]["custom_action_param"] = {"input_mode": "sequential"}
    calls = []

    virtual_device = controller

    def finish_playing(context, args, *, controller):
        assert controller is not None and virtual_device.page == "playing"
        calls.append(json.loads(args.custom_action_param)["input_mode"])
        virtual_device.page = "p1"
        return MusicPlayer.RunResult(success=True)

    with patch.object(MusicPlayer, "run", side_effect=finish_playing):
        assert tasker.post_task(entry, params).wait().succeeded, controller.clicks
    assert calls == ["sequential"] and controller.clicks == ["manual", "p1", "p2"]

    # 从高档滚回 0 BP。自动原本关闭时，首个点击必须是 BP 弹窗入口。
    zero_cost = frame.copy()
    draw = ImageDraw.Draw(zero_cost)
    draw.rectangle((626, 605, 685, 642), fill=zero_cost.getpixel((627, 609)))
    draw.text((652, 626), "-0", font=latin, fill="white", anchor="mm")
    frames["zero_cost"] = np.asarray(switch_off(zero_cost))[:, :, ::-1].copy()
    frames["zero_from_30"] = np.asarray(switch_off(frame))[:, :, ::-1].copy()
    controller.page, controller.clicks, controller.swipes = "zero_from_30", [], []
    controller.actions = {
        "zero_from_30": action("bp1", 565, 640, 700, 695), "bp2": action("zero_selected", 850, 182, 1000, 255),
        "zero_selected": action("zero_cost", 540, 570, 754, 674),
        "zero_cost": action("playing", 906, 594, 1204, 708),
        "p1": action("p2", 1025, 597, 1250, 680), "p2": action("p5", 1025, 597, 1250, 680),
    }
    params["ContinuousConcert_BPConfig"] = {"attach": {"value": 0}}
    with patch.object(MusicPlayer, "run", side_effect=finish_playing):
        assert tasker.post_task(entry, params).wait().succeeded, controller.clicks
    assert controller.swipes == ["bp1"] and controller.clicks == list(controller.actions)
    assert calls == ["sequential", "sequential"]

    # 从难度不符的编队页返回选曲。先校验选中标记，再确认，进编队后核验难度方可开场。
    params[entry].pop("custom_action_param", None)
    params["ContinuousConcert_AutoConfig"] = {"attach": {"value": True}}
    params["ContinuousConcert_BPConfig"] = {"attach": {"value": 1}}
    params["ContinuousConcert_TeamMode"] = {"attach": {"value": False}}
    normal_case = next(case for case in option["连续打歌难度"]["cases"] if case["name"] == "普通")
    params.update(normal_case["pipeline_override"])
    controller.page, controller.clicks = "p4", []
    controller.actions = {
        "p4": action("difficulty_picker", 0, 0, 111, 92),
        "difficulty_picker": action("difficulty_normal", 793, 427, 905, 501),
        "difficulty_normal": action("unit_normal", 960, 550, 1227, 635),
        "unit_normal": action("p5", 906, 594, 1204, 708),
    }
    assert tasker.post_task(entry, params).wait().succeeded, controller.clicks
    assert controller.clicks == list(controller.actions)

    # 选曲的高亮已切换但编队仍报告旧难度时，必须停止在编队页。
    controller.page, controller.clicks = "difficulty_normal", []
    controller.actions = {"difficulty_normal": action("p4", 960, 550, 1227, 635)}
    assert not tasker.post_task(entry, params).wait().succeeded
    assert controller.clicks == ["difficulty_normal"] and controller.page == "p4"

    # 两种入口都接着使用游戏内当前高亮歌曲。模拟第一击未生效以及第二击进入加载画面。
    params["ContinuousConcert_DifficultyConfig"] = {"attach": {"value": ""}}
    for origin in ("home", "menu"):
        controller.page, controller.clicks = origin, []
        controller.ignored_clicks = {(origin, 1)}
        controller.delayed_updates = {origin: ["entrance_loading"] * 4}
        controller.actions = {
            origin: action("p3", 1080, 523, 1270, 687),
            "p3": action("p4", 960, 550, 1227, 635),
            "p4": action("p1", 906, 594, 1204, 708),
            "p1": action("p2", 1025, 597, 1250, 680),
            "p2": action("p5", 1025, 597, 1250, 680),
        }
        assert tasker.post_task(entry, params).wait().succeeded, (origin, controller.clicks)
        assert controller.clicks == [origin, origin, "p3", "p4", "p1", "p2"] and controller.page == "p5"

    goal_cases = []
    for enabled, goal, first, first_result, events, concerts in (
        (True, 2_009_788, "p4", "p2", "event_pt", 1),
        (True, 2_000_000, "p4", "event_pt", "event_pt", 1),
        (True, 2_010_000, "p4", "p2", "event_pt", 2),
        (False, 2_000_000, "p4", "p2", "event_pt", 2),
        (True, 2_000_000, "p4", "p2", "event_pt_unreadable", 2),
        (True, 2_000_000, "event_pt", "p2", "event_pt", 0),
    ):
        controller.page, controller.clicks = first, []
        before_rewards = first_result == "event_pt"
        controller.actions = {
            "p4": action("p1", 906, 594, 1204, 708), "p1": action(first_result, 1025, 597, 1250, 680),
            "p2": action("p5" if before_rewards else events, 1025, 597, 1250, 680),
            events: action("p2" if before_rewards else "p5", 1000, 594, 1240, 685),
            "p5": action("p3", 1000, 595, 1250, 685), "p3": action("p4", 960, 550, 1227, 635),
        }
        params["ContinuousConcert_EventPtGoalEnabled"] = {"attach": {"value": enabled}}
        params["ContinuousConcert_EventPtGoal"] = {"attach": {"value": str(goal)}}
        params["ContinuousConcert_RoundsConfig"] = {"attach": {"value": 2}}
        assert tasker.post_task(entry, params).wait().succeeded, (goal, controller.clicks)
        assert controller.clicks.count("p4") == concerts and controller.page == "p5", (goal, controller.clicks)
        assert controller.clicks.count(events) == max(1, concerts) and controller.clicks[-1] != "p5"
        goal_cases.append((enabled, goal, first, first_result, events, concerts))
    params.pop("ContinuousConcert_EventPtGoalEnabled")
    params.pop("ContinuousConcert_EventPtGoal")
    params["ContinuousConcert_RoundsConfig"] = {"attach": {"value": 1}}

    controller.delayed_updates.clear()
    for next_unit in ("anniversary_unit", "original_unit"):
        controller.page, controller.clicks = "anniversary_picker", []
        controller.actions = {
            "anniversary_picker": action(next_unit, 955, 550, 1225, 637),
            "anniversary_unit": action("anniversary_score", 906, 594, 1204, 708),
            "anniversary_score": action("p2", 1025, 597, 1250, 680),
            "p2": action("p5", 1025, 597, 1250, 680),
        }
        matched = next_unit == "anniversary_unit"
        assert tasker.post_task(entry, params).wait().succeeded == matched, (next_unit, controller.clicks)
        assert controller.clicks == (list(controller.actions) if matched else ["anniversary_picker"])
        assert controller.page == ("p5" if matched else "original_unit")

    download_options = option["自动下载演唱会资源"]
    assert download_options["default_case"] == "No"
    yes = next(case for case in download_options["cases"] if case["name"] == "Yes")
    download_routes = []
    for auto_download in (False, True):
        controller.page, controller.clicks = "p4", []
        controller.actions = {
            "p4": action("download" if auto_download else "p1", 906, 594, 1204, 708),
            "p1": action("p2", 1025, 597, 1250, 680), "p2": action("p5", 1025, 597, 1250, 680),
        }
        if auto_download:
            controller.actions["download"] = action("p1", 658, 523, 837, 605)
            controller.delayed_updates = {"download": ["download"] * 2 + ["entrance_loading"] * 3}
            params.update(yes["pipeline_override"])
        else:
            # 模拟用户在常规页面等待时限之后手动确认，程序仅观察画面。
            controller.delayed_updates = {"p4": ["download"] * 29 + ["entrance_loading"] * 3}
        assert tasker.post_task(entry, params).wait().succeeded, (auto_download, controller.clicks)
        expected = ["p4", "download", "p1", "p2"] if auto_download else ["p4", "p1", "p2"]
        assert controller.clicks == expected and controller.page == "p5", controller.clicks
        download_routes.append({"automatic": auto_download, "confirm_clicks": controller.clicks.count("download")})
    for node in yes["pipeline_override"]:
        params.pop(node)

    cases = option["连续打歌BP"]["cases"]
    assert [case["name"] for case in cases] == ["0 BP", "1 BP", "2 BP", "3 BP", "6 BP", "10 BP", "30 BP"]
    for current, target in ((0, 1), (0, 30), (1, 6), (1, 10)):
        unit = images["p4"].copy()
        draw = ImageDraw.Draw(unit)
        draw.rectangle((380, 34, 484, 60), fill=unit.getpixel((379, 37)))
        draw.text((431, 47), f"{current}/30", font=latin, fill="white", anchor="mm")
        draw.rectangle((626, 605, 685, 642), fill=unit.getpixel((625, 609)))
        draw.text((652, 626), f"-{target}", font=latin, fill="white", anchor="mm")
        frames[f"余额{current}_{target}"] = np.asarray(unit)[:, :, ::-1].copy()

    params.update(next(case["pipeline_override"] for case in option["BP 不足时自动回复"]["cases"]
                       if case["name"] == "Yes"))
    recovery_routes = []
    controller.delayed_updates.clear()
    for sample, current, target, allow_diamonds, success in (
        ("恢复1BP", 0, 1, False, True), ("恢复6BP", 1, 6, False, True),
        ("恢复10BP", 1, 10, False, True), ("钻石回复", 0, 30, False, False),
        ("组合回复", 0, 30, False, False), ("钻石回复", 0, 30, True, True),
        ("组合回复", 0, 30, True, True),
    ):
        start = f"余额{current}_{target}"
        controller.page, controller.clicks = start, []
        controller.actions = {start: action(sample, 906, 594, 1204, 708)}
        if success:
            controller.actions[sample] = action("p1", 550, 580, 730, 642)
            controller.actions["p1"] = action("p2", 1025, 597, 1250, 680)
            controller.actions["p2"] = action("p5", 1025, 597, 1250, 680)
        params["ContinuousConcert_BPConfig"] = {"attach": {"value": target}}
        params["ContinuousConcert_BPRecoveryDiamondsConfig"] = {"attach": {"value": allow_diamonds}}
        result = tasker.post_task(entry, params).wait()
        assert result.succeeded == success and controller.clicks == list(controller.actions), (sample, controller.clicks)
        assert controller.page == ("p5" if success else sample)
        recovery_routes.append((target, sample, success))

    # 付费按钮无响应时保持原弹窗，任何重试都会违反下面的点击序列。
    controller.page, controller.clicks = "余额0_30", []
    controller.ignored_clicks = {("钻石回复", 1)}
    controller.actions = {
        "余额0_30": action("钻石回复", 906, 594, 1204, 708),
        "钻石回复": action("p1", 550, 580, 730, 642),
    }
    assert not tasker.post_task(entry, params).wait().succeeded
    assert controller.clicks == ["余额0_30", "钻石回复"] and controller.page == "钻石回复"

    report = {"package": bool(package), "rounds": 2, "existing_settlement_counted": False,
              "custom_team_selected": True, "failure_frame_arrow_boxes": boxes,
              "orange_background_arrow_boxes": orange_boxes,
              "arrow_layouts": layout_checks, "image_control_checks": control_checks,
              "entrance_layout_checks": entrance_checks, "played_highlighted_song_from_home_and_menu": True,
              "recovery_layout_checks": recovery_checks, "recovery_routes": recovery_routes,
              "recovery_confirmation_not_retried": True,
              "difficulty_reselected_from_unit": True, "wrong_difficulty_start_clicks": 0, "bp_row_selected": 2,
              "difficulty_pointer_failure_replayed": True,
              "bp_refresh_waited": True, "ignored_reward_click_retried": True,
              "ignored_fans_click_retried": True, "retried_flow_buttons": len(ignored) + 1,
              "no_start_retry_after_bp_changed": True,
              "achievement_popup_before_and_during_settlement": True,
              "switched_auto_on_and_off": True, "scrolled_to_30bp": True, "insufficient_bp_start_clicks": 0,
              "scrolled_to_0bp": True, "already_off_auto_switch_clicks": 0,
              "event_total_pt_reference": 2_009_788, "event_goal_routes": goal_cases,
              "event_pt_320x180_replayed": True,
              "song_version_title_replayed": anniversary_title, "song_wrong_version_start_clicks": 0,
              "song_selected_row_fallback_replayed": True,
              "resource_download_routes": download_routes, "resource_download_320x180_replayed": True,
              "separate_concert_entry": entry, "playing_graphics_without_ocr": True,
              "game_auto_waits_for_results": True, "manual_music_player_modes": calls}
    (out / ("package.json" if package else "source.json")).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=lambda path: Path(path).resolve())
    main(parser.parse_args().package)
