"""普通演唱会的结算、选队和重新开歌。"""

import json
import re
import time
import unicodedata
from dataclasses import replace

import numpy as np
from PIL import Image

from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction
from utils import logger

from .music_player import MusicPlayer, _capture_frame


PREFIX = "ContinuousConcert_"
BP_AMOUNTS = (0, 1, 2, 3, 6, 10, 30)
DIAMONDS_PER_BP = 20
BUTTON_STABLE_SECONDS = 1
BUTTON_RETRY_SECONDS = 2
BUTTON_MAX_CLICKS = 3
START_RETRY_SECONDS = 4
DOWNLOAD_TIMEOUT = 180
SETTLEMENT_SCREENS = ("score", "rewards", "event_pt", "fans")
ACHIEVEMENT_CLOSE = "歌曲奖励达成_NC"
DIFFICULTIES = {"简单": "Easy", "普通": "Normal", "困难": "Hard", "专家": "Expert"}
PAGE_ANCHORS = {
    "Score", "Rewards", "Fans", "Picker", "Unit", "BPTitle", "AchievementHighScore",
    "HomeShop", "MenuWarehouse", "RecoveryTitle", "EventPtLabel", "DownloadPrompt",
}
IMAGE_CONTROLS = PAGE_ANCHORS | {
    "Success", "Continue", "PickSong", "Start", "AutoLabel", "OpenBP", "CloseBP",
    "AchievementClearCount", ACHIEVEMENT_CLOSE, *("Pick" + suffix for suffix in DIFFICULTIES.values()),
    "HomeConcert", "MenuConcert", "RecoveryConfirm",
    "HomeLevel", "EventNext", "DownloadConfirm",
}
CONCERT_ENTRIES = {"home": "HomeConcert", "menu": "MenuConcert"}
IMAGE_ALTERNATIVES = {
    **{name: ("ConcertEntry",) for name in CONCERT_ENTRIES.values()},
    **{"Pick" + suffix: ("Pick" + suffix + "Six",) for suffix in DIFFICULTIES.values()},
}
CONTROL_ANCHORS = {
    "Success": ("Score", "Rewards"), "Continue": ("Score", "Rewards"),
    "PickSong": ("Picker",), "Start": ("Unit",), "AutoLabel": ("Unit",),
    "OpenBP": ("Unit",), "UnitBack": ("Unit",), "CloseBP": ("BPTitle",),
    "AchievementClearCount": ("AchievementHighScore",),
    "AchievementClose": ("AchievementHighScore",),
    "HomeConcert": ("HomeShop",),
    "MenuConcert": ("MenuWarehouse",),
    "ConcertEntry": ("MenuWarehouse", "HomeShop"),
    "RecoveryConfirm": ("RecoveryTitle",), "RecoveryWhistle": ("RecoveryTitle",),
    "RecoveryDiamond": ("RecoveryTitle",),
    "EventNext": ("EventPtLabel",),
    **{"Pick" + suffix: ("Picker",) for suffix in DIFFICULTIES.values()},
    **{"Pick" + suffix + "Six": ("Picker",) for suffix in DIFFICULTIES.values()},
}
VALUE_ANCHORS = {
    "ScoreSong": ("Score",), "ScoreDifficulty": ("Score",), "PickerSong": ("Picker",),
    "UnitSong": ("Unit",), "UnitDifficulty": ("Unit",), "TeamName": ("Unit",),
    "BPBalance": ("BPBalanceIcon", "Unit"), "BPCost": ("OpenBP", "Unit"),
    "RecoveryCurrent": ("RecoveryTitle",), "RecoveryTarget": ("RecoveryTitle",),
    "EventTotalValue": ("EventPtLabel",),
}
SONG_FIELDS = {"PickerSong", "UnitSong", "ScoreSong"}
TEMPLATE_SCALES = (1.0, 0.88, 1.14)
SCREENS = {
    "score": ("Score", "Continue"),
    "rewards": ("Rewards", "Continue"),
    "fans": ("Fans",),
    "picker": ("Picker", "PickSong"),
    "unit": ("Unit", "Start"),
    "menu": ("MenuWarehouse", "MenuConcert"),
    "home": ("HomeShop", "HomeLevel", "HomeConcert"),
}


def compact(value):
    return "".join(unicodedata.normalize("NFKC", value).split())


def song_name(value):
    # 选曲页和结算页可能少识别曲名首尾的装饰短横线。
    return compact(value).strip("-‐‑–—")


def song_ocr_text(result, wrapped=False):
    if not result:
        return ""
    parts = sorted((r for r in result.filtered_results if r.text.strip()), key=lambda r: r.box[1])
    if not parts:
        return ""
    lines = []
    for part in parts:
        _, y, _, height = part.box
        if lines:
            _, top, _, line_height = lines[-1][0].box
            if top + line_height - y >= min(line_height, height) / 2:
                lines[-1].append(part)
                continue
        lines.append([part])

    first = sorted(lines[0], key=lambda r: r.box[0])
    title = "".join(r.text for r in first)
    if wrapped and len(lines) > 1:
        second = sorted(lines[1], key=lambda r: r.box[0])
        x, y, _, height = first[0].box
        next_x, next_y, _, next_height = second[0].box
        # 续行应与标题左对齐，并紧跟第一行。
        if abs(next_x - x) <= height and next_y - y <= height + next_height:
            title += "".join(r.text for r in second)

    normalized = compact(title)
    return title if normalized.count("(") <= normalized.count(")") else ""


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


def arrow_search_regions(content, roi, direction):
    """返回原截图上的候选区域，兼容拉伸、等比居中及贴边的游戏布局。"""
    x, y, width, height = content
    left, top, w, h = roi
    sx, sy = width / 1280, height / 720
    fit = min(sx, sy)
    # 等比布局的控件有时固定在两侧，有时相对于居中的 16:9 区定位。
    projections = ((sx, sy, 0), (fit, fit, (width - 1280 * fit) / 2),
                   (fit, fit, 0 if direction == "Left" else width - 1280 * fit),
                   (sy, sy, 0 if direction == "Left" else width - 1280 * sy))
    regions = []
    for scale_x, scale_y, offset_x in projections:
        offset_y = (height - 720 * scale_y) / 2
        x1 = round(offset_x + left * scale_x)
        x2 = round(offset_x + (left + w) * scale_x)
        y1 = round(offset_y + top * scale_y)
        y2 = round(offset_y + (top + h) * scale_y)
        if 0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height:
            region = (x + x1, y + y1, x2 - x1, y2 - y1)
            if region not in regions:
                regions.append(region)
    return regions


class LiveFrame:
    def __init__(self, context, image, regions):
        self.context = context
        self.image = image
        self.regions = regions
        self.content = content_box(image)
        x, y, width, height = self.content
        fit = min(width / 1280, height / 720)
        fitted_w, fitted_h = round(1280 * fit), round(720 * fit)
        centered = [x + (width - fitted_w) // 2, y + (height - fitted_h) // 2, fitted_w, fitted_h]
        self.layouts = (self.content,) if centered == self.content else (self.content, centered)
        self.layout = None
        self.matches = {}
        self.templates = {}
        self.image_boxes = {}
        self.anchors = {}

    def roi(self, box, layout=None):
        x, y, width, height = layout or self.layout or self.content
        left, top, w, h = box
        return [x + round(left * width / 1280), y + round(top * height / 720),
                max(1, round(w * width / 1280)), max(1, round(h * height / 720))]

    def node(self, name):
        return name if name in ("MusicTargetAreaSearch", "MusicalTargetRco", ACHIEVEMENT_CLOSE) else PREFIX + name

    def node_info(self, node):
        if node not in self.regions:
            data = self.context.get_node_data(node)
            self.regions[node] = data["recognition"]["param"]["roi"], data.get("attach", {})
        return self.regions[node]

    def recognize(self, node, region, normalized):
        x, y, width, height = region
        frame_h, frame_w = self.image.shape[:2]
        if width < 1 or height < 1 or x < 0 or y < 0 or x + width > frame_w or y + height > frame_h:
            return None
        key = node, tuple(region), normalized
        if key not in self.matches:
            w, h = normalized
            if (width, height) == (w, h):
                result = self.context.run_recognition(node, self.image, {node: {"roi": list(region)}})
            else:
                patch = Image.fromarray(self.image[y:y + height, x:x + width])
                image = np.ascontiguousarray(patch.resize((w, h), Image.Resampling.LANCZOS))
                result = self.context.run_recognition(node, image, {node: {"roi": [0, 0, w, h]}})
                if result and result.hit:
                    def mapped(box):
                        bx, by, bw, bh = box
                        return [x + round(bx * width / w), y + round(by * height / h),
                                max(1, round(bw * width / w)), max(1, round(bh * height / h))]

                    result = replace(result, box=mapped(result.box),
                                     best_result=replace(result.best_result, box=mapped(result.best_result.box)),
                                     filtered_results=[replace(row, box=mapped(row.box)) for row in result.filtered_results])
            self.matches[key] = result if result and result.hit else None
        return self.matches[key]

    def preferred_layouts(self):
        return (self.layout,) if self.layout else self.layouts

    def visual(self, name, area=None):
        key = name, tuple(area) if area is not None else None
        if key not in self.templates:
            self.templates[key] = self.find_template(name, area)
        return self.templates[key]

    def find_template(self, name, area):
        node = PREFIX + "Image" + name
        template_roi, attach = self.node_info(node)
        reference = attach["reference"]
        region = area or template_roi
        anchors = CONTROL_ANCHORS.get(name, ())
        anchor = next((self.anchors[a] for a in anchors if a in self.anchors), None)
        candidates = []
        for layout in self.preferred_layouts():
            region_box = self.roi(region, layout)
            if area is None and anchor and anchor[1] == layout:
                shifted = self.anchored_roi(region, anchor)
                if shifted != region_box:
                    candidates.append((shifted, layout))
            candidates.append((region_box, layout))
        for scale in TEMPLATE_SCALES:
            normalized = tuple(max(1, round(n / scale)) for n in region[2:])
            if any(a < b for a, b in zip(normalized, reference[2:])):
                continue
            best, score = None, -1.0
            for region_box, layout in candidates:
                hit = self.recognize(node, region_box, normalized)
                if hit and hit.best_result.score > score:
                    best, score = (hit.box, layout, reference), hit.best_result.score
            if best:
                return best
        return None

    def match(self, name, region=None):
        node = self.node(name)
        base, _ = self.node_info(node)
        if region is not None:
            _, _, w, h = self.layout or self.content
            return self.recognize(node, region, (max(1, round(region[2] * 1280 / w)),
                                                 max(1, round(region[3] * 720 / h))))
        normalized = tuple(base[2:])
        if name in IMAGE_CONTROLS:
            primary = "AchievementClose" if name == ACHIEVEMENT_CLOSE else name
            for variant in (primary, *IMAGE_ALTERNATIVES.get(name, ())):
                found = self.visual(variant)
                if not found:
                    continue
                box, layout, _ = found
                checked_roi = self.anchored_roi(base, found)
                result = self.recognize(node, checked_roi, normalized)
                if result and self.box_contains_center(box, result.box):
                    self.image_boxes[name] = box
                    if name in PAGE_ANCHORS:
                        self.layout = layout
                        self.anchors[name] = found
                    return result
        for layout in self.preferred_layouts():
            result = self.recognize(node, self.roi(base, layout), normalized)
            if result:
                if name in PAGE_ANCHORS:
                    self.layout = layout
                return result
        return None

    def anchored_roi(self, region, anchor):
        box, layout, reference = anchor
        x, y, w, h = self.roi(region, layout)
        rx, ry, _, _ = self.roi(reference, layout)
        return [x + box[0] - rx, y + box[1] - ry, w, h]

    @staticmethod
    def box_contains_center(box, other):
        x, y, w, h = box
        ox, oy, ow, oh = other
        return x <= ox + ow / 2 <= x + w and y <= oy + oh / 2 <= y + h

    def text(self, name, region=None):
        return compact(self.raw_text(name, region))

    def raw_text(self, name, region=None):
        hit = self.text_result(name, region)
        if name in SONG_FIELDS:
            title = song_ocr_text(hit, wrapped=name == "PickerSong")
            if not title and name == "PickerSong" and region is None:
                title = self.selected_row_title()
            return title
        return hit.best_result.text if hit else ""

    def text_result(self, name, region=None):
        if region is None and name in VALUE_ANCHORS:
            node = self.node(name)
            base, _ = self.node_info(node)
            for candidate in VALUE_ANCHORS[name]:
                anchor = self.anchors.get(candidate) or self.visual(candidate)
                if anchor:
                    region = self.anchored_roi(base, anchor)
                    # 小画面的组合页标题字号较小，放大后能保留汉字细节。
                    scale = 2 if name == "UnitSong" and anchor[1][3] < 480 else 1
                    hit = self.recognize(node, region, (base[2] * scale, base[3] * scale))
                    if hit:
                        return hit
            region = None
        return self.match(name, region)

    def selected_row_title(self):
        marker = self.visual("PickerSelection")
        if not marker:
            return ""
        node = self.node("PickerListSong")
        base, _ = self.node_info(node)
        region = self.anchored_roi(base, marker)
        # 左侧列表的字号较小，放大该行后再读字。
        return song_ocr_text(self.recognize(node, region, (base[2] * 2, base[3] * 2)))

    def button(self, name):
        if name == "EventNext" and name in self.image_boxes:
            return self.image_boxes[name]
        hit = self.match(name)
        return self.image_boxes.get(name, hit.box) if hit else None

    def team_arrow(self, direction):
        node = PREFIX + direction
        roi, _ = self.node_info(node)
        w, h = roi[2:]
        best_score, box = -1.0, None
        for x, y, width, height in arrow_search_regions(self.content, roi, direction):
            patch = self.image[y:y + height, x:x + width]
            if (width, height) != (w, h):
                patch = np.asarray(Image.fromarray(patch).resize((w, h), Image.Resampling.LANCZOS))
            options = {"roi": [0, 0, w, h]}
            # 小图放大后黄箭头边缘发虚，正常分辨率仍使用默认门槛。
            if height < h * 0.4:
                options["threshold"] = [0.55]
            hit = self.context.run_recognition(node, np.ascontiguousarray(patch), {node: options})
            if hit and hit.hit and hit.best_result.score > best_score:
                best_score = hit.best_result.score
                bx, by, bw, bh = hit.box
                box = [x + round(bx * width / w), y + round(by * height / h),
                       max(1, round(bw * width / w)), max(1, round(bh * height / h))]
        return box

    def team_name(self):
        return unicodedata.normalize("NFKC", self.raw_text("TeamName")).strip()

    def event_total_pt(self):
        value = self.text("EventTotalValue")
        if re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,3}(?:\.[0-9]{3})+", value):
            return int(value.replace(",", "").replace(".", ""))
        return None

    def screen(self, names):
        for name in names:
            if name == "event_pt":
                if self.event_pt_visible():
                    return name
                continue
            if name == "playing":
                if self.playing_visible():
                    return name
                continue
            # 目录仍可能露出主页的等级和侧栏，优先使用目录独有的控件。
            if name == "home" and self.match("MenuWarehouse"):
                continue
            if all(self.match(marker) for marker in SCREENS[name]):
                return name
        return None

    def event_pt_visible(self):
        if self.match("EventPtLabel") and self.match("EventNext"):
            return True
        label = self.visual("EventPtLabel")
        button = self.visual("EventNext")
        if not label or not button or label[1] != button[1]:
            return False
        box, layout, reference = button
        if not self.box_contains_center(self.anchored_roi(reference, label), box):
            return False
        self.layout = layout
        self.anchors["EventPtLabel"] = label
        self.image_boxes["EventNext"] = box
        return True

    def download_visible(self):
        if self.match("DownloadPrompt"):
            return True
        # 小图上正文可能读不全，两处模板须在同一画面中对齐，按钮仍核验文字。
        prompt = self.visual("DownloadPrompt")
        confirm = self.visual("DownloadConfirm")
        if not prompt or not confirm or prompt[1] != confirm[1]:
            return False
        box, layout, reference = confirm
        if not self.box_contains_center(self.anchored_roi(reference, prompt), box):
            return False
        if not self.match("DownloadConfirm"):
            return False
        self.layout = layout
        return True

    def playing_visible(self):
        ring_matches = self.match("MusicalTargetRco")
        if ring_matches:
            _, _, width, _ = self.layout or self.content
            centers = [ring.box[0] + ring.box[2] / 2 for ring in ring_matches.filtered_results]
            if len(centers) >= 3 and max(centers) - min(centers) > width * 0.3:
                return True
        return bool(self.match("MusicTargetAreaSearch"))

    def achievement_visible(self):
        return (any(self.green_ratio([110, 28, 400, 35], layout) > 0.8 for layout in self.layouts)
                and self.match("AchievementHighScore") and self.match("AchievementClearCount"))

    def green_ratio(self, box, layout=None, anchor=None):
        x, y, w, h = self.anchored_roi(box, anchor) if anchor else self.roi(box, layout)
        patch = self.image[y:y + h, x:x + w]
        return bool(patch.size) and ((patch[..., 0] >= 90) & (patch[..., 1] >= 182) &
                                     (patch[..., 2] <= 50)).mean()

    def auto_state(self):
        anchor = self.visual("AutoLabel") or self.visual("OpenBP")
        if not anchor and not self.match("AutoLabel"):
            return None
        green = self.green_ratio([811, 603, 80, 40], anchor=anchor) > 0.60
        region, _ = self.node_info(PREFIX + "AutoState")
        box = self.anchored_roi(region, anchor) if anchor else None
        status = self.text("AutoState", box).upper()
        if status == "ON" and green:
            return True
        if status == "OFF" and not green:
            return False
        return None

    def auto_button(self):
        box = self.button("AutoLabel")
        if box:
            return box
        anchor = self.visual("OpenBP")
        return self.anchored_roi([811, 603, 73, 40], anchor) if anchor else None

    def team_identity(self):
        name = self.team_name()
        if not name:
            return None
        for slot in range(12):
            if self.green_ratio([491 + 26.8 * slot, 572, 5, 5]) > 0.60:
                return slot, name
        return None, name

    def picker_difficulty(self, difficulty):
        name = "Pick" + DIFFICULTIES[difficulty]
        button = self.button(name)
        if not button:
            return None, False
        viewport = self.layout or self.content
        x, _, width, _ = viewport
        center = round((button[0] + button[2] / 2 - x) * 1280 / width)
        _, top, search_w, search_h = self.node_info(PREFIX + "ImageDifficultyPointer")[0]
        pointer = self.visual("DifficultyPointer", [center - search_w // 2, top, search_w, search_h])
        return button, pointer is not None

    def unit_difficulty(self, expected=""):
        # 原版上标用于优先定位；实际档位仍由可读的游戏文字确认。
        difficulties = (expected,) if expected else DIFFICULTIES
        for difficulty in difficulties:
            badge = self.visual("Unit" + DIFFICULTIES[difficulty])
            if badge:
                box, layout, _ = badge
                _, _, width, height = layout
                result = self.recognize(PREFIX + "UnitDifficulty", box,
                                        (max(1, round(box[2] * 1280 / width)),
                                         max(1, round(box[3] * 720 / height))))
                if result and compact(result.best_result.text) == difficulty:
                    return difficulty
        return self.text("UnitDifficulty")

    def bp_button_images(self):
        _, top, _, height = self.layout or self.content
        buttons = []
        for name, status in (("BPChoose", "确定"), ("BPSelected", "设置中")):
            ranges = [(151, 569)]
            while ranges and len(buttons) < 10:
                y1, y2 = ranges.pop()
                match = self.visual(name, [846, y1, 164, y2 - y1])
                if not match:
                    continue
                box, _, _ = match
                buttons.append((status, box))
                start = round((box[1] - top) * 720 / height)
                end = round((box[1] + box[3] - top) * 720 / height)
                ranges.extend((a, b) for a, b in ((y1, start), (end, y2)) if b - a >= 29)
        return buttons

    def bp_amount(self, center, digit_box):
        _, top, _, height = self.layout or self.content
        center_y = round((center - top) * 720 / height)
        label_box = self.roi([316, center_y - 22, 108, 45])
        label = None
        for value in BP_AMOUNTS:
            if not self.visual(f"BPAmount{value}", [321, center_y - 34, 54, 66]):
                continue
            if label is None:
                label = self.text("BPRowCost", label_box).partition("消")[0]
            if label == str(value) or (value == 0 and label in {"O", "o", "。", "○"}):
                return value
        if label is None:
            label = self.text("BPRowCost", label_box).partition("消")[0]
        if label.isdecimal():
            return int(label)
        amount = self.text("BPAmount", digit_box)
        return int(amount) if amount.isdecimal() else None

    def bp_rows(self):
        images = self.bp_button_images()
        matches = self.match("BPButtons")
        buttons = []
        for button in matches.filtered_results if matches else ():
            status = compact(button.text)
            box = next((image for label, image in images
                        if label == status and self.box_contains_center(image, button.box)), button.box)
            buttons.append((status, box))
        for status, box in images:
            if not any(self.box_contains_center(box, checked) or self.box_contains_center(checked, box)
                       for _, checked in buttons):
                buttons.append((status, box))
        _, top, _, height = self.roi([0, 161, 1280, 397])
        x, _, width, row_height = self.roi([315, 0, 51, 45])
        rows = {}
        for status, box in buttons:
            _, by, _, bh = box
            center = by + bh // 2
            start = center - row_height // 2
            # 没完全露出的档位先滚动，避免把半行的“30”读成“3”。
            if start < top or start + row_height > top + height:
                continue
            number = self.bp_amount(center, [x, start, width, row_height])
            if number is not None:
                if number in rows:
                    raise RuntimeError(f"BP 弹窗中有重复识别的 {number} BP，无法确定档位")
                rows[number] = status, box
        return rows

    def recovery_quote(self, current, target):
        if not self.match("RecoveryTitle"):
            return None
        current_bp = re.search(r"即将在([0-9]+|[Oo])BP状态下开始演唱会", self.text("RecoveryCurrent"))
        target_bp = re.search(r"消耗数量\(([0-9]+)BP\)", self.text("RecoveryTarget"))
        if not current_bp or not target_bp:
            return None
        if int(current_bp[1].upper().replace("O", "0")) != current or int(target_bp[1]) != target:
            return None

        # 检查消耗行，只有识别出的图标及其旁边的数字可以包含内容。
        region = [365, 346, 601, 39]
        title = self.anchors.get("RecoveryTitle")
        x, y, w, h = self.anchored_roi(region, title) if title else self.roi(region)
        row = self.image[y:y + h, x:x + w]
        if row.shape[:2] != (h, w):
            return None
        covered = np.zeros(w, dtype=bool)
        amounts = []
        _, _, count_w, count_h = self.roi([0, 0, 60, 33])
        dy = round(4 * (self.layout or self.content)[3] / 720)
        for name in ("RecoveryWhistle", "RecoveryDiamond"):
            item = self.visual(name)
            if item is None:
                amounts.append(0)
                continue
            ix, iy, iw, _ = item[0]
            amount = self.text("RecoveryCount", [ix + iw + 1, iy + dy, count_w, count_h])
            left = ix - x - 2
            right = ix + iw + count_w + 1 - x
            if not amount.isdecimal() or not int(amount) or not 0 <= left < right <= w:
                return None
            if covered[left:right].any():
                return None
            covered[left:right] = True
            amounts.append(int(amount))
        if (np.min(row[:, ~covered], axis=2) < 210).any():
            return None
        whistles, diamonds = amounts
        if diamonds % DIAMONDS_PER_BP or whistles + diamonds // DIAMONDS_PER_BP != target - current:
            return None
        box = self.button("RecoveryConfirm")
        return (box, whistles, diamonds) if box else None


class RepeatSession:
    def __init__(self, context, argv, rounds, automatic, bp, team, requested_difficulty="",
                 recover_bp=False, allow_diamonds=False, pt_goal=None, auto_download=False):
        self.context = context
        self.argv = argv
        self.controller = context.tasker.controller
        self.rounds = rounds
        self.automatic = automatic
        self.bp = bp
        self.recover_bp = recover_bp
        self.allow_diamonds = allow_diamonds
        self.team = team
        self.requested_difficulty = requested_difficulty
        self.pt_goal = pt_goal
        self.auto_download = auto_download
        self.pt_goal_reached = False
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
        page, frame = self.wait(
            lambda view: "download" if view.download_visible() else view.screen(names),
            "等待演唱会页面切换超时", timeout, handle_achievement=handle_achievement,
        )
        if page != "download":
            return page, frame

        self.handle_download(frame)
        # 只接续本场。手动取消并返回编队时，不会再次点击开场。
        after_download = tuple(name for name in names if name == "playing" or name in SETTLEMENT_SCREENS)
        return self.wait(lambda view: view.screen(after_download), "资源下载后未进入演奏或结算",
                         max(timeout, DOWNLOAD_TIMEOUT), handle_achievement=handle_achievement)

    def handle_download(self, frame):
        if self.auto_download:
            def confirmation(view):
                return view.button("DownloadConfirm") if view.download_visible() else None

            box = confirmation(frame)
            if not box:
                box, _ = self.wait(confirmation, "无法核对下载确认弹窗的「好的」按钮", timeout=8)
            logger.info("连续打歌：确认下载演唱会资源，等待下载完成")
            self.click(box)
            self.wait(lambda view: not view.download_visible(), "点击「好的」后资源下载弹窗未消失",
                      timeout=DOWNLOAD_TIMEOUT)
            return

        logger.warning("连续打歌：已暂停，等待手动确认资源下载")
        while frame.download_visible():
            if self.context.tasker.stopping:
                raise RuntimeError("用户已停止任务")
            time.sleep(1)
            frame = self.frame()

    def check_song(self, raw_song, difficulty=""):
        name = song_name(raw_song)
        if not name or (self.song and name != self.song):
            raise RuntimeError(f"无法核对原曲目，期望「{self.song}」，读到「{name}」")
        self.song = name
        if difficulty:
            if self.difficulty and difficulty != self.difficulty:
                raise RuntimeError(f"歌曲难度不一致，期望「{self.difficulty}」，读到「{difficulty}」")
            self.difficulty = difficulty

    def choose_difficulty(self, frame):
        target = self.requested_difficulty
        if not target:
            return

        def option(view):
            if view.screen(("picker",)) and song_name(view.text("PickerSong")) == self.song:
                return view.picker_difficulty(target)
            return None, False

        if not option(frame)[1]:
            self.click_until(lambda view: option(view)[0], lambda view: option(view)[1],
                             f"选择难度 {target}", timeout=12)

    def return_to_picker(self, frame):
        current = frame.unit_difficulty(self.requested_difficulty)
        if not current:
            raise RuntimeError("无法确认组合选择页的歌曲难度")
        if current == self.requested_difficulty:
            return "unit", frame
        self.check_song(frame.text("UnitSong"))

        def back_button(view):
            if (view.screen(("unit",)) and not view.match("BPTitle")
                    and song_name(view.text("UnitSong")) == self.song
                    and view.unit_difficulty(self.requested_difficulty) == current):
                match = view.visual("UnitBack")
                return match[0] if match else None
            return None

        return self.click_until(back_button, lambda view: view.screen(("picker",)), "返回选曲调整难度")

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
                    return view.auto_button()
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

    def recover_and_start(self, current, balance_text):
        previous = None

        def verify(view):
            nonlocal previous
            quote = view.recovery_quote(current, self.bp)
            if quote is None:
                previous = None
                return None
            _, whistles, diamonds = quote
            if diamonds and not self.allow_diamonds:
                raise RuntimeError("BP 回复需要钻石，请开启「允许使用钻石回复」")
            amounts = whistles, diamonds
            confirmed = amounts == previous
            previous = amounts
            return quote if confirmed else None

        quote, _ = self.wait(verify, "无法核对 BP 回复目标或道具、钻石消耗", timeout=8)
        box, whistles, diamonds = quote
        logger.info(f"BP 不足：从 {current} 补到 {self.bp} BP，消耗限时哨子 {whistles}、钻石 {diamonds}")
        self.click(box)

        def accepted(view):
            if view.match("RecoveryTitle"):
                return False
            return not view.match("Unit") or view.text("BPBalance") != balance_text

        self.wait(accepted, "点击「回复并开始」后未确认离开 BP 回复弹窗", timeout=12)

    def start(self, frame):
        difficulty = frame.unit_difficulty(self.requested_difficulty)
        if not difficulty:
            raise RuntimeError("无法核对组合选择页的歌曲难度")
        if self.requested_difficulty and difficulty != self.requested_difficulty:
            raise RuntimeError(f"组合选择页仍为「{difficulty}」，未选中「{self.requested_difficulty}」")
        self.check_song(frame.text("UnitSong"), difficulty)
        frame = self.choose_team(frame)
        frame = self.set_auto(frame)
        frame = self.set_bp(frame)
        difficulty = frame.unit_difficulty(self.requested_difficulty)
        if not difficulty:
            raise RuntimeError("无法核对组合选择页的歌曲难度")
        self.check_song(frame.text("UnitSong"), difficulty)
        if self.team and frame.team_name() != self.team:
            raise RuntimeError(f"开场前队伍名称未匹配「{self.team}」")
        if frame.auto_state() != self.automatic or self.bp_cost(frame) != self.bp:
            raise RuntimeError("开场前的自动状态或 BP 档位与设置不一致")
        balance_text = frame.text("BPBalance") if self.bp else ""
        needs_recovery = False
        if self.bp:
            balance = re.fullmatch(r"([0-9]+)/[0-9]+", balance_text)
            if not balance:
                raise RuntimeError(f"无法确认 BP 余额，开场需要 {self.bp} BP")
            current = int(balance[1])
            needs_recovery = current < self.bp
            if needs_recovery and not self.recover_bp:
                raise RuntimeError(f"BP 不足，开场需要 {self.bp} BP")
        team = frame.team_identity()

        def same_start(view):
            if not view.match("Unit") or view.match("BPTitle"):
                return None
            if needs_recovery and view.match("RecoveryTitle"):
                return None
            if self.bp and view.text("BPBalance") != balance_text:
                return None
            if (song_name(view.text("UnitSong")) != self.song
                    or view.unit_difficulty(self.requested_difficulty) != self.difficulty
                    or view.team_identity() != team
                    or view.auto_state() is not self.automatic or self.bp_cost(view) != self.bp):
                return None
            return view.button("Start")

        def left_start_state(view):
            # 组合页离开或 BP 已变化时，交由演奏识别确认，避免重复扣 BP。
            if not view.match("Unit") or view.download_visible():
                return True
            current_balance = view.text("BPBalance") if self.bp else ""
            return bool(current_balance and current_balance != balance_text)

        logger.info(f"连续打歌：第 {self.completed + 1}/{self.rounds} 场，{self.song}，{self.bp} BP")
        if needs_recovery:
            self.click_until(same_start, lambda view: view.match("RecoveryTitle"), "打开 BP 回复",
                             interval=START_RETRY_SECONDS)
            self.recover_and_start(current, balance_text)
        else:
            self.click_until(same_start, None, "开始演唱会",
                             interval=START_RETRY_SECONDS, stop_after_click=left_start_state)

    def play(self, already_playing=False):
        if not self.automatic:
            if not already_playing:
                self.await_screen("playing")
            result = MusicPlayer().run(self.context, self.argv, controller=self.controller)
            if not result.success:
                raise RuntimeError("演奏中止")
            # 演奏截图进程退出后重新取得当前任务的截图和触控控制器。
            self.controller = self.context.tasker.controller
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
            if page == "picker" and self.requested_difficulty:
                _, applied = view.picker_difficulty(self.requested_difficulty)
                if not applied:
                    return None
            return view.button(button)

        return self.click_until(same_page, lambda view: view.screen(next_pages), label,
                                handle_achievement=page in SETTLEMENT_SCREENS)

    def check_event_pt_goal(self):
        if self.pt_goal is None:
            return
        previous = None

        def read_stable(view):
            nonlocal previous
            value = view.event_total_pt() if view.screen(("event_pt",)) else None
            matched = value is not None and value == previous
            previous = value
            return value if matched else None

        try:
            total, _ = self.wait(read_stable, "无法确认累计活动积分", timeout=5, handle_achievement=True)
        except TimeoutError:
            logger.warning("未能读取累计活动积分，继续按设定场数运行")
            return
        self.pt_goal_reached = total >= self.pt_goal
        logger.info(f"活动累计 PT {total:,}／目标 {self.pt_goal:,}"
                    + ("，收尾后结束任务" if self.pt_goal_reached else "，继续演唱会"))

    def settle(self, page, frame, check_difficulty=True):
        if page == "score":
            if not frame.match("Success"):
                raise RuntimeError("未确认演唱会成功，停在结算页")
            self.check_song(frame.text("ScoreSong"), frame.text("ScoreDifficulty") if check_difficulty else "")
            page, frame = self.turn_page("score", "Continue", ("rewards", "event_pt", "fans"), "得分页继续")
        seen = set()
        while page in ("rewards", "event_pt"):
            seen.add(page)
            if page == "rewards":
                if not frame.match("Success"):
                    raise RuntimeError("未确认演唱会成功，停在奖励页")
                next_pages = ("fans",) if "event_pt" in seen else ("event_pt", "fans")
                page, frame = self.turn_page("rewards", "Continue", next_pages, "奖励页继续")
            else:
                self.check_event_pt_goal()
                next_pages = ("fans",) if "rewards" in seen else ("rewards", "fans")
                page, frame = self.turn_page("event_pt", "EventNext", next_pages, "活动 PT 下一步")
        return frame

    def run(self):
        page, frame = self.await_screen(*SETTLEMENT_SCREENS, "picker", "unit", "menu", "home", "playing",
                                        handle_achievement=True)
        if page in CONCERT_ENTRIES:
            page, frame = self.turn_page(page, CONCERT_ENTRIES[page], ("picker",), "进入演唱会")
        played = page == "playing"
        joined = played and bool(self.requested_difficulty)
        if played:
            page, frame = self.play(already_playing=True)
        while self.completed < self.rounds:
            if page in SETTLEMENT_SCREENS:
                known_difficulty = frame.text("ScoreDifficulty") if joined and page == "score" else ""
                verify_difficulty = not self.requested_difficulty or (played and not joined)
                frame = self.settle(page, frame, check_difficulty=verify_difficulty)
                if played and (not joined or known_difficulty == self.requested_difficulty):
                    self.completed += 1
                    logger.info(f"连续打歌：已结算 {self.completed}/{self.rounds} 场")
                if self.completed == self.rounds or self.pt_goal_reached:
                    return
                page, frame = self.turn_page("fans", "Fans", ("picker",), "前往歌曲选择")
            if page == "unit" and self.requested_difficulty:
                page, frame = self.return_to_picker(frame)
            if page == "picker":
                self.check_song(frame.text("PickerSong"))
                self.choose_difficulty(frame)
                _, frame = self.turn_page("picker", "PickSong", ("unit",), "选曲确定")
            self.start(frame)
            page, frame = self.play()
            played = True
            joined = False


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
            difficulty = setting("DifficultyConfig")
            if difficulty and difficulty not in DIFFICULTIES:
                raise ValueError("连续打歌难度无效")
            recover_bp = setting("BPRecoveryConfig")
            allow_diamonds = setting("BPRecoveryDiamondsConfig")
            if type(recover_bp) is not bool or type(allow_diamonds) is not bool:
                raise ValueError("BP 回复开关无效")
            auto_download = setting("AutoDownloadConfig")
            if type(auto_download) is not bool:
                raise ValueError("自动下载演唱会资源开关无效")
            pt_goal = None
            pt_enabled = setting("EventPtGoalEnabled")
            if type(pt_enabled) is not bool:
                raise ValueError("活动目标 PT 开关无效")
            if pt_enabled:
                value = str(setting("EventPtGoal"))
                if not re.fullmatch(r"[1-9][0-9]{0,11}", value):
                    raise ValueError("活动目标 PT 必须是 1 到 999999999999 的整数")
                pt_goal = int(value)
            RepeatSession(context, argv, rounds, automatic, bp, team, difficulty,
                          recover_bp=recover_bp, allow_diamonds=allow_diamonds, pt_goal=pt_goal,
                          auto_download=auto_download).run()
            return True
        except (KeyError, TypeError, ValueError, RuntimeError, TimeoutError) as error:
            logger.error(f"连续打歌停止：{error}")
            return False
