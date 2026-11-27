"""使用原始截图和虚拟触控验证连续演唱会。"""

import argparse
import json
import sys
from pathlib import Path
from unittest.mock import patch

import maa
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from maa.controller import CustomController
from maa.library import Library
from maa.resource import Resource
from maa.tasker import LoggingLevelEnum, Tasker

ROOT = Path(__file__).resolve().parents[1]


def main(package):
    sys.path.insert(0, str((package or ROOT) / "agent"))
    from custom.action.music_repeat import LiveFrame, MusicPlayer, MusicRepeat

    Library.open(Path(maa.__file__).parent / "bin", agent_server=False)
    out = ROOT / "debug/music_repeat_validation"
    out.mkdir(parents=True, exist_ok=True)
    Tasker.set_log_dir(out / "native")
    Tasker.set_stdout_level(LoggingLevelEnum.Error)
    Tasker.set_debug_mode(False)
    sample_dir = ROOT / ".local/music_repeat_samples"
    images = {name: Image.open(sample_dir / f"{name}.png").convert("RGB").resize((1280, 720))
              for name in ("p1", "p2", "p3", "p4", "p5", "bp1", "bp2", "achievement")}
    fonts = Path("C:/Windows/Fonts")
    latin = ImageFont.truetype(str(fonts / "arialbd.ttf"), 26)
    chinese = ImageFont.truetype(str(fonts / "msyhbd.ttc"), 25)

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
    images["other"] = alt
    left_only = alt.copy()
    ImageDraw.Draw(left_only).rectangle((1201, 297, 1279, 409), fill=(49, 24, 85))
    images["left_only"] = left_only

    selected2 = images["bp1"].copy()
    options = images["bp1"]
    selected2.paste(options.crop((816, 186, 999, 255)), (816, 296))
    selected2.paste(options.crop((816, 296, 999, 365)), (816, 186))
    images["bp2_selected"] = selected2
    bottom = options.copy()
    draw = ImageDraw.Draw(bottom)
    draw.rectangle((318, 417, 366, 459), fill=bottom.getpixel((321, 419)))
    draw.text((342, 440), "30", font=latin, fill="white", anchor="mm")
    images["bp_bottom"] = bottom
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
            assert self.page == "bp1" and 665 <= x1 <= 715 and y1 > y2
            self.swipes.append(self.page)
            self.page = "bp_bottom"
            return True

    resources = Resource()
    resources.use_cpu()
    assert resources.post_bundle((package or ROOT / "assets") / "resource/base").wait().succeeded
    def arrow_boxes(image):
        bgr = np.asarray(image.convert("RGB"))[:, :, ::-1].copy()
        frame = LiveFrame(resources, bgr, {})
        return [frame.team_arrow(side) for side in ("Left", "Right")]

    boxes = arrow_boxes(alt)
    assert all(boxes) and all(abs(box[1] + box[3] // 2 - 353) < 5 for box in boxes), boxes
    assert abs(boxes[0][0] + boxes[0][2] // 2 - 36) < 5, boxes
    assert abs(boxes[1][0] + boxes[1][2] // 2 - 1244) < 5, boxes
    assert all(arrow_boxes(alt.resize((1920, 1080)))), "缩放后漏检箭头"
    assert arrow_boxes(left_only) == [boxes[0], None]
    recolored = np.asarray(alt).copy()
    for x, w in ((0, 76), (1202, 78)):
        region = recolored[299:405, x:x + w]
        region[region[:, :, 2] > region[:, :, 1]] = (20, 50, 100)
    assert arrow_boxes(Image.fromarray(recolored)) == boxes
    reversed_arrows = alt.copy()
    for rect in ((0, 299, 76, 405), (1202, 299, 1280, 405)):
        reversed_arrows.paste(alt.crop(rect).transpose(Image.Transpose.FLIP_LEFT_RIGHT), rect)
    assert arrow_boxes(reversed_arrows) == [None, None]
    assert arrow_boxes(Image.new("RGB", (1280, 720), "yellow")) == [None, None]
    assert all(arrow_boxes(images[p]) == [None, None] for p in ("p1", "p2", "p3", "p5"))
    assert resources.register_custom_action("MusicRepeat", MusicRepeat())
    controller = Controller()
    assert controller.post_connection().wait().succeeded
    tasker = Tasker()
    assert tasker.bind(resources, controller)

    interface = json.loads(((package or ROOT / "assets") / "interface.json").read_bytes())
    option = interface["option"]
    entry = next(task["entry"] for task in interface["task"] if task["name"] == "临时打歌")
    params = {"星光演唱会打歌中": {"next": []}}
    for label, choice in [("临时打歌模式", "连续打歌"), ("游戏内自动打歌", "Yes"),
                          ("连续打歌BP", "2 BP"), ("连续打歌队伍", "按队名选择")]:
        selected = next(case for case in option[label]["cases"] if case["name"] == choice)
        for node, overrides in selected.get("pipeline_override", {}).items():
            params.setdefault(node, {}).update(overrides)
    params["TemporaryLive_RoundsConfig"] = {"attach": {"value": 2}}
    params["TemporaryLive_TeamNameConfig"] = {"attach": {"value": "刷粉"}}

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
    params["TemporaryLive_RoundsConfig"] = {"attach": {"value": 1}}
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
    params["TemporaryLive_AutoConfig"] = {"attach": {"value": False}}
    params["TemporaryLive_BPConfig"] = {"attach": {"value": 30}}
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
    params["TemporaryLive_AutoConfig"] = {"attach": {"value": True}}
    params["TemporaryLive_RoundsConfig"] = {"attach": {"value": 1}}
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
    params["TemporaryLive_AutoConfig"] = {"attach": {"value": False}}
    params["TemporaryLive_BPConfig"] = {"attach": {"value": 2}}
    params[entry]["custom_action_param"] = {"input_mode": "sequential"}
    calls = []

    def finish_playing(context, args):
        assert controller.page == "playing"
        calls.append(json.loads(args.custom_action_param)["input_mode"])
        controller.page = "p1"
        return MusicPlayer.RunResult(success=True)

    with patch.object(MusicPlayer, "run", side_effect=finish_playing):
        assert tasker.post_task(entry, params).wait().succeeded, controller.clicks
    assert calls == ["sequential"] and controller.clicks == ["manual", "p1", "p2"]
    report = {"package": bool(package), "rounds": 2, "existing_settlement_counted": False,
              "custom_team_selected": True, "failure_frame_arrow_boxes": boxes, "bp_row_selected": 2,
              "bp_refresh_waited": True, "ignored_reward_click_retried": True,
              "ignored_fans_click_retried": True, "retried_flow_buttons": len(ignored) + 1,
              "no_start_retry_after_bp_changed": True,
              "achievement_popup_before_and_during_settlement": True,
              "switched_auto_on_and_off": True, "scrolled_to_30bp": True, "insufficient_bp_start_clicks": 0,
              "game_auto_waits_for_results": True, "manual_music_player_modes": calls}
    (out / ("package.json" if package else "source.json")).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=lambda path: Path(path).resolve())
    main(parser.parse_args().package)
