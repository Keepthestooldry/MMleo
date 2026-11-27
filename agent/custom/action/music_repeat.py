"""普通演唱会的结算、选队和重新开歌。"""

import json
import re
import time
import unicodedata
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction
from utils import logger

from .music_player import MusicPlayer, _capture_frame


PREFIX = "TemporaryLive_"
BP_AMOUNTS = (0, 1, 2, 3, 30)
BUTTON_STABLE_SECONDS = 1
BUTTON_RETRY_SECONDS = 2
BUTTON_MAX_CLICKS = 3
START_RETRY_SECONDS = 4
SETTLEMENT_SCREENS = ("score", "rewards", "fans")
ACHIEVEMENT_CLOSE = "歌曲奖励达成_NC"
SCREENS = {
    "score": ("Score", "Continue"),
    "rewards": ("Rewards", "Continue"),
    "fans": ("Fans",),
    "picker": ("Picker", "PickSong"),
    "unit": ("Unit", "Start"),
    "playing": ("MusicTargetAreaSearch",),
}


def compact(value):
    return "".join(unicodedata.normalize("NFKC", value).split())


def song_name(value):
    # 选曲页和结算页可能少识别曲名首尾的装饰短横线。
    return compact(value).strip("-‐‑–—")


def content_box(image):
    """只去除成对、近对称的纯黑边；不把演出黑色顶栏当成设备留白。"""
    height, width = image.shape[:2]
    dark = np.max(image[:, :, :3], axis=2) <= 3
    bounds = []
    for lines in (dark.all(axis=0), dark.all(axis=1)):
        first, last, length = 0, len(lines), len(lines)
        while first < length and lines[first]:
            first += 1
        while last > first and lines[last - 1]:
            last -= 1
        trailing = length - last
        if min(first, trailing) < 8 or abs(first - trailing) > max(4, .1 * max(first, trailing)):
            first, last = 0, length
        # 全黑、过大黑区不能当成设备留白。
        if last - first < length * 0.6:
            first, last = 0, length
        bounds.append((first, last))
    (left, right), (top, bottom) = bounds
    return [left, top, right - left, bottom - top]


@lru_cache(maxsize=2)
def arrow_template(name):
    root = Path(__file__).resolve().parents[3]
    for base in (root / "resource/base/image", root / "assets/resource/base/image"):
        path = base / name
        if path.is_file():
            with Image.open(path) as image:
                return np.asarray(image.convert("L")) > 0
    raise FileNotFoundError(f"缺少连续演唱会箭头模板 {name}")


class LiveFrame:
    def __init__(self, context, image, regions):
        self.context = context
        self.image = image
        self.regions = regions
        self.content = content_box(image)
        self.matches = {}

    def roi(self, box):
        x, y, width, height = self.content
        left, top, w, h = box
        return [x + round(left * width / 1280), y + round(top * height / 720),
                max(1, round(w * width / 1280)), max(1, round(h * height / 720))]

    def match(self, name, region=None):
        node = name if name in ("MusicTargetAreaSearch", ACHIEVEMENT_CLOSE) else PREFIX + name
        if region is None:
            if node not in self.regions:
                data = self.context.get_node_data(node)
                self.regions[node] = data["recognition"]["param"]["roi"]
            region = self.roi(self.regions[node])
        key = node, tuple(region)
        if key not in self.matches:
            result = self.context.run_recognition(node, self.image, {node: {"roi": region}})
            self.matches[key] = result if result and result.hit else None
        return self.matches[key]

    def text(self, name, region=None):
        hit = self.match(name, region)
        return compact(hit.best_result.text) if hit else ""

    def button(self, name):
        hit = self.match(name)
        return hit.box if hit else None

    def team_arrow(self, direction):
        node = PREFIX + direction
        if node not in self.regions:
            self.regions[node] = self.context.get_node_data(node)["attach"]
        config = self.regions[node]
        x, y, width, height = self.roi(config["roi"])
        _, _, base_w, base_h = config["roi"]
        patch = self.image[y:y + height, x:x + width]
        if not patch.size:
            return None
        if patch.shape[:2] != (base_h, base_w):
            patch = np.asarray(Image.fromarray(patch).resize((base_w, base_h), Image.Resampling.BILINEAR))
        blue, green, red = patch.astype(np.int16).transpose(2, 0, 1)
        yellow = ((red >= 160) & (green >= 145) & (np.minimum(red, green) - blue >= 65)
                  & (np.abs(red - green) <= 85))
        shape = arrow_template(config["template"])
        h, w = shape.shape
        # 比较黄色区域的交并比；整块黄色和反方向箭头都不能通过。
        windows = np.lib.stride_tricks.sliding_window_view(yellow, (h, w))
        intersection = np.count_nonzero(windows & shape, axis=(-2, -1))
        union = np.count_nonzero(windows, axis=(-2, -1)) + np.count_nonzero(shape) - intersection
        scores = intersection / union
        top, left = np.unravel_index(scores.argmax(), scores.shape)
        if scores[top, left] < 0.85:
            return None
        return [x + round(int(left) * width / base_w), y + round(int(top) * height / base_h),
                max(1, round(w * width / base_w)), max(1, round(h * height / base_h))]

    def team_name(self):
        hit = self.match("TeamName")
        return unicodedata.normalize("NFKC", hit.best_result.text).strip() if hit else ""

    def screen(self, names):
        for name in names:
            if all(self.match(marker) for marker in SCREENS[name]):
                return name
        return None

    def achievement_visible(self):
        return (self.green_ratio([110, 28, 400, 35]) > 0.8
                and self.match("AchievementHighScore") and self.match("AchievementClearCount"))

    def green_ratio(self, box):
        x, y, w, h = self.roi(box)
        patch = self.image[y:y + h, x:x + w]
        return ((patch[..., 0] >= 90) & (patch[..., 1] >= 182) &
                (patch[..., 2] <= 50)).mean()

    def auto_state(self):
        if not self.match("AutoLabel"):
            return None
        status = self.text("AutoState").upper()
        green = self.green_ratio([811, 603, 80, 40]) > 0.60
        if status == "ON" and green:
            return True
        if status == "OFF" and not green:
            return False
        return None

    def team_identity(self):
        name = self.team_name()
        if not name:
            return None
        for slot in range(12):
            if self.green_ratio([491 + 26.8 * slot, 572, 5, 5]) > 0.60:
                return slot, name
        return None, name

    def bp_rows(self):
        matches = self.match("BPButtons")
        if not matches:
            return {}
        _, top, _, height = self.roi([0, 161, 1280, 397])
        x, _, width, row_height = self.roi([315, 0, 51, 45])
        rows = {}
        for button in matches.filtered_results:
            bx, by, bw, bh = button.box
            center = by + bh // 2
            start = center - row_height // 2
            # 没完全露出的档位先滚动，避免把半行的“30”读成“3”。
            if start < top or start + row_height > top + height:
                continue
            amount = self.text("BPAmount", [x, start, width, row_height])
            if amount.isdecimal():
                number = int(amount)
                if number in rows:
                    raise RuntimeError(f"BP 弹窗中有重复识别的 {number} BP，无法确定档位")
                rows[number] = compact(button.text), (bx, by, bw, bh)
        return rows


class RepeatSession:
    def __init__(self, context, argv, rounds, automatic, bp, team):
        self.context = context
        self.argv = argv
        self.controller = context.tasker.controller
        self.rounds = rounds
        self.automatic = automatic
        self.bp = bp
        self.team = team
        self.completed = 0
        self.song = ""
        self.difficulty = ""
        self.regions = {}

    def frame(self):
        return LiveFrame(self.context, _capture_frame(self.controller), self.regions)

    def wait(self, check, reason, timeout=25, *, handle_achievement=False, reset_button=None):
        deadline = time.monotonic() + timeout
        latest_deadline = deadline + 25
        while time.monotonic() < deadline and not self.context.tasker.stopping:
            frame = self.frame()
            if handle_achievement and frame.achievement_visible():
                started = time.monotonic()
                frame = self.close_achievement()
                deadline = min(latest_deadline, deadline + (time.monotonic() - started))
                if reset_button is not None:
                    reset_button()
            result = check(frame)
            if result is not None and result is not False:
                return result, frame
            time.sleep(0.25)
        if self.context.tasker.stopping:
            raise RuntimeError("用户已停止任务")
        raise TimeoutError(reason)

    def click(self, box):
        if self.context.tasker.stopping:
            raise RuntimeError("用户已停止任务")
        x, y, w, h = box
        if not self.controller.post_click(x + w // 2, y + h // 2).wait().succeeded:
            logger.warning("触控未报告成功，继续检查画面")
        time.sleep(0.35)

    def click_until(self, button, applied, label, *, timeout=25,
                    interval=BUTTON_RETRY_SECONDS, stop_after_click=None, handle_achievement=False):
        visible_since = None
        last_click = None
        clicks = 0

        def check(view):
            nonlocal visible_since, last_click, clicks
            result = applied(view) if applied is not None else None
            if result:
                return result
            if clicks and stop_after_click is not None and stop_after_click(view):
                return True
            box = button(view)
            if box is None:
                visible_since = None
                return None
            if clicks >= BUTTON_MAX_CLICKS:
                return None
            now = time.monotonic()
            if visible_since is None:
                visible_since = now
            if (now - visible_since >= BUTTON_STABLE_SECONDS
                    and (last_click is None or now - last_click >= interval)):
                if clicks:
                    logger.info(f"连续打歌：「{label}」状态未变化，第 {clicks + 1} 次点击")
                self.click(box)
                last_click = now
                clicks += 1
                visible_since = None
            return None

        def reset_button():
            nonlocal visible_since
            visible_since = None

        return self.wait(check, f"「{label}」点击后未确认预期状态", timeout,
                         handle_achievement=handle_achievement, reset_button=reset_button)

    def close_achievement(self):
        logger.info("连续打歌：检测到歌曲成就弹窗，正在关闭")
        _, frame = self.click_until(
            lambda view: view.button(ACHIEVEMENT_CLOSE) if view.achievement_visible() else None,
            lambda view: not view.achievement_visible() and view.screen(SETTLEMENT_SCREENS),
            "关闭歌曲成就",
        )
        return frame

    def await_screen(self, *names, timeout=25, handle_achievement=False):
        return self.wait(lambda view: view.screen(names), "等待演唱会页面切换超时", timeout,
                         handle_achievement=handle_achievement)

    def check_song(self, raw_song, difficulty=""):
        name = song_name(raw_song)
        if not name or (self.song and name != self.song):
            raise RuntimeError(f"无法核对原曲目，期望「{self.song}」，读到「{name}」")
        self.song = name
        if difficulty:
            if self.difficulty and difficulty != self.difficulty:
                raise RuntimeError(f"歌曲难度不一致，期望「{self.difficulty}」，读到「{difficulty}」")
            self.difficulty = difficulty

    def choose_team(self, frame):
        if not self.team:
            return frame
        visited = set()
        for direction in ("Right", "Left"):
            traversed = set()
            for _ in range(12):
                identity = frame.team_identity()
                if not identity:
                    identity, frame = self.wait(lambda view: view.team_identity(), "队伍名称无法识别")
                if identity[1] == self.team:
                    return frame
                if identity in traversed:
                    break
                traversed.add(identity)
                visited.add(identity)
                if len(visited) >= 12 or frame.team_arrow(direction) is None:
                    break

                def current_arrow(view):
                    if view.match("Unit") and view.team_identity() == identity:
                        return view.team_arrow(direction)
                    return None

                def changed(view):
                    found = view.team_identity() if view.match("Unit") else None
                    return found if found and found != identity else None

                try:
                    label = "向右切换队伍" if direction == "Right" else "向左切换队伍"
                    _, frame = self.click_until(current_arrow, changed, label, timeout=10)
                except TimeoutError:
                    frame = self.frame()
                    break
            if len(visited) >= 12:
                break
        raise RuntimeError(f"未找到队伍「{self.team}」")

    def set_auto(self, frame):
        state = frame.auto_state()
        if state is None:
            raise RuntimeError("无法确认游戏内自动状态")
        if state != self.automatic:
            def auto_button(view):
                if view.match("Unit") and view.auto_state() is state:
                    return view.button("AutoLabel")
                return None

            _, frame = self.click_until(
                auto_button,
                lambda view: view.match("Unit") and view.auto_state() is self.automatic,
                "自动",
            )
        return frame

    def set_bp(self, frame):
        if self.bp_cost(frame) == self.bp:
            return frame
        self.click_until(
            lambda view: view.button("OpenBP") if view.match("Unit") else None,
            lambda view: view.match("BPTitle"),
            "BP 消耗",
        )
        preferred = 1 if self.bp == 0 else -1
        for direction in (preferred, -preferred):
            for attempt in range(4):
                _, dialog = self.wait(lambda view: bool(view.match("BPTitle")), "未打开 BP 消耗设置")
                if self.bp in dialog.bp_rows():
                    return self.select_bp()
                if attempt < 3:
                    x, y, _, _ = dialog.roi([690, 510 if direction < 0 else 205, 1, 1])
                    _, end, _, _ = dialog.roi([690, 205 if direction < 0 else 510, 1, 1])
                    if self.context.tasker.stopping:
                        raise RuntimeError("用户已停止任务")
                    if not self.controller.post_swipe(x, y, x, end, 380).wait().succeeded:
                        raise RuntimeError("滑动 BP 列表失败")
                    time.sleep(0.40)
        raise RuntimeError(f"BP 消耗设置中找不到 {self.bp} BP")

    def select_bp(self):
        def current_row(view):
            return view.bp_rows().get(self.bp) if view.match("BPTitle") else None

        def confirm_button(view):
            item = current_row(view)
            return item[1] if item and item[0] == "确定" else None

        def selected(view):
            if view.match("BPTitle"):
                item = current_row(view)
                return "dialog" if item and item[0] == "设置中" else None
            return "unit" if view.match("Unit") and self.bp_cost(view) == self.bp else None

        state, frame = self.click_until(confirm_button, selected, f"确定 {self.bp} BP")
        if state == "unit":
            return frame

        _, frame = self.click_until(
            lambda view: view.button("CloseBP") if view.match("BPTitle") else None,
            lambda view: (not view.match("BPTitle") and view.match("Unit")
                          and self.bp_cost(view) == self.bp),
            f"关闭 BP 设置并确认 {self.bp} BP",
        )
        return frame

    @staticmethod
    def bp_cost(frame):
        value = frame.text("BPCost").replace("−", "-").lstrip("-")
        return int(value) if value.isdecimal() else None

    def start(self, frame):
        frame = self.choose_team(frame)
        frame = self.set_auto(frame)
        frame = self.set_bp(frame)
        difficulty = frame.text("UnitDifficulty")
        if not difficulty:
            raise RuntimeError("无法核对组合选择页的歌曲难度")
        self.check_song(frame.text("UnitSong"), difficulty)
        if self.team and frame.team_name() != self.team:
            raise RuntimeError(f"开场前队伍名称未匹配「{self.team}」")
        if frame.auto_state() != self.automatic or self.bp_cost(frame) != self.bp:
            raise RuntimeError("开场前的自动状态或 BP 档位与设置不一致")
        balance_text = frame.text("BPBalance") if self.bp else ""
        if self.bp:
            balance = re.fullmatch(r"([0-9]+)/[0-9]+", balance_text)
            if not balance or int(balance[1]) < self.bp:
                raise RuntimeError(f"BP 不足或无法确认，开场需要 {self.bp} BP")
        team = frame.team_identity()

        def same_start(view):
            if not view.match("Unit") or view.match("BPTitle"):
                return None
            if self.bp and view.text("BPBalance") != balance_text:
                return None
            if (song_name(view.text("UnitSong")) != self.song
                    or view.text("UnitDifficulty") != self.difficulty
                    or view.team_identity() != team
                    or view.auto_state() is not self.automatic or self.bp_cost(view) != self.bp):
                return None
            return view.button("Start")

        def left_start_state(view):
            # 组合页离开或 BP 已变化时，交由演奏识别确认，避免重复扣 BP。
            if not view.match("Unit"):
                return True
            current_balance = view.text("BPBalance") if self.bp else ""
            return bool(current_balance and current_balance != balance_text)

        logger.info(f"连续打歌：第 {self.completed + 1}/{self.rounds} 场，{self.song}，{self.bp} BP")
        self.click_until(same_start, None, "开始演唱会",
                         interval=START_RETRY_SECONDS, stop_after_click=left_start_state)

    def play(self, already_playing=False):
        if not self.automatic:
            if not already_playing:
                self.await_screen("playing")
            result = MusicPlayer().run(self.context, self.argv)
            if not result.success:
                raise RuntimeError("演奏中止")
        return self.await_screen(*SETTLEMENT_SCREENS, timeout=240 if self.automatic else 25,
                                 handle_achievement=True)

    def turn_page(self, page, button, next_pages, label):
        def same_page(view):
            if not view.screen((page,)):
                return None
            if page in ("score", "rewards") and not view.match("Success"):
                return None
            if page == "picker" and song_name(view.text("PickerSong")) != self.song:
                return None
            return view.button(button)

        return self.click_until(same_page, lambda view: view.screen(next_pages), label,
                                handle_achievement=page in SETTLEMENT_SCREENS)

    def settle(self, page, frame):
        if page == "score":
            if not frame.match("Success"):
                raise RuntimeError("未确认演唱会成功，停在结算页")
            self.check_song(frame.text("ScoreSong"), frame.text("ScoreDifficulty"))
            page, frame = self.turn_page("score", "Continue", ("rewards", "fans"), "得分页继续")
        if page == "rewards":
            if not frame.match("Success"):
                raise RuntimeError("未确认演唱会成功，停在奖励页")
            _, frame = self.turn_page("rewards", "Continue", ("fans",), "奖励页继续")
        return frame

    def run(self):
        page, frame = self.await_screen(*SETTLEMENT_SCREENS, "picker", "unit", "playing",
                                        handle_achievement=True)
        played = page == "playing"
        if played:
            page, frame = self.play(already_playing=True)
        while self.completed < self.rounds:
            if page in SETTLEMENT_SCREENS:
                frame = self.settle(page, frame)
                if played:
                    self.completed += 1
                    logger.info(f"连续打歌：已结算 {self.completed}/{self.rounds} 场")
                    if self.completed == self.rounds:
                        return
                page, frame = self.turn_page("fans", "Fans", ("picker",), "前往歌曲选择")
            if page == "picker":
                self.check_song(frame.text("PickerSong"))
                _, frame = self.turn_page("picker", "PickSong", ("unit",), "选曲确定")
            self.start(frame)
            page, frame = self.play()
            played = True


@AgentServer.custom_action("MusicRepeat")
class MusicRepeat(CustomAction):
    def run(self, context, argv):
        def setting(name):
            return context.get_node_data(PREFIX + name)["attach"]["value"]

        try:
            rounds, automatic, bp = setting("RoundsConfig"), setting("AutoConfig"), setting("BPConfig")
            if isinstance(rounds, str) and rounds.isdecimal():
                rounds = int(rounds)
            if type(rounds) is not int or not 1 <= rounds <= 9999:
                raise ValueError("连续打歌场数必须是 1 到 9999 的整数")
            if type(automatic) is not bool or type(bp) is not int or bp not in BP_AMOUNTS:
                raise ValueError("自动开关或 BP 档位无效")
            team = ""
            if setting("TeamMode"):
                raw_name = setting("TeamNameConfig")
                if not isinstance(raw_name, str) or not raw_name.strip():
                    raise ValueError("请输入队伍名称")
                team = unicodedata.normalize("NFKC", raw_name).strip()
            RepeatSession(context, argv, rounds, automatic, bp, team).run()
            return True
        except (KeyError, TypeError, ValueError, RuntimeError, TimeoutError) as error:
            logger.error(f"连续打歌停止：{error}")
            return False
