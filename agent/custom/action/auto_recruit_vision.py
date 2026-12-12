"""海选图像定位：模板优先，文字兜底；数字与消费信息始终由OCR核验。

在截图坐标系内搜索，按画面边缘/已定位控件确定范围；所有结果映射回输入截图。
不拉伸不同比例画面、不修改全局截图选项，不影响其他任务。
"""

from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np
from PIL import Image


@dataclass
class RecruitMatch:
    box: list
    best_result: object
    scale: float
    method: str
    hit: bool = True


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


def clip_box(box, width, height):
    x, y, w, h = box
    left, top = max(0, round(x)), max(0, round(y))
    right, bottom = min(width, round(x + w)), min(height, round(y + h))
    return [left, top, max(0, right - left), max(0, bottom - top)]


class RecruitVision:
    def __init__(self, context):
        self.context = context
        self.frame = None
        self.results = {}
        self.variants = {}
        self.hint = 1.0
        self.nodes = {}

    def _node(self, name):
        if name not in self.nodes:
            self.nodes[name] = self.context.get_node_data("AutoRecruit_" + name) or {}
        return self.nodes[name]

    def _prepare(self, image):
        if self.frame is image:
            return
        if (not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] != 3
                or min(image.shape[:2]) == 0):
            raise ValueError("海选截图须为三通道图像")
        self.frame = image
        self.content = content_box(image)
        self.results, self.variants = {}, {}
        _, _, width, height = self.content
        self.normal = 720 / min(width, height)

    def _variant(self, scale):
        if scale not in self.variants:
            x, y, w, h = self.content
            factor = self.normal / scale
            size = (max(1, round(w * factor)), max(1, round(h * factor)))
            self.variants[scale] = np.asarray(Image.fromarray(self.frame[y:y + h, x:x + w]).resize(
                size, Image.Resampling.LANCZOS)).copy()
        return self.variants[scale]

    def _region(self, meta):
        if "anchor" in meta:
            anchor = self.recognize(meta["anchor"], self.frame)
            if anchor is None:
                return None
            dx, dy, w, h = meta["offset"]
            return [anchor.box[0] + dx * anchor.scale, anchor.box[1] + dy * anchor.scale,
                    w * anchor.scale, h * anchor.scale]
        x, y, w, h = self.content
        rx, ry, rw, rh = meta.get("search", [0, 0, 1, 1])
        return [x + rx * w, y + ry * h, rw * w, rh * h]

    def _ocr(self, name, region, scale=1.0, method="ocr"):
        if region is None or self.context.tasker.stopping:
            return None
        box = clip_box(region, self.frame.shape[1], self.frame.shape[0])
        if min(box[2:]) < 2:
            return None
        node = "AutoRecruit_" + name
        detail = self.context.run_recognition(node, self.frame, {node: {"roi": box}})
        if detail and detail.hit:
            return RecruitMatch(list(detail.box), detail.best_result, scale, method)
        return None

    def recognize(self, name, image):
        self._prepare(image)
        if name in self.results:
            return self.results[name]
        data = self._node(name)
        kind = data.get("recognition")
        if isinstance(kind, dict):
            kind = kind.get("type")
        meta = data.get("attach", {}).get("visual", {})
        region = self._region(meta)
        result = None
        if region is not None and kind == "TemplateMatch":
            x, y, _, _ = self.content
            # 除同短边比例外，兼容UI随屏幕宽度缩放的平板布局。
            width_scale = self.content[2] * self.normal / 1280
            scales = [self.hint, 1.0, width_scale, 0.75, 0.85, 1.15, 1.25]
            if "anchor" in meta:
                anchor = self.results[meta["anchor"]]
                scales.insert(0, anchor.scale * self.normal)
            tried = set()
            for scale in scales:
                if self.context.tasker.stopping:
                    break
                scale = round(scale, 3)
                if not 0.6 <= scale <= 1.5 or scale in tried:
                    continue
                tried.add(scale)
                variant = self._variant(scale)
                factor = self.normal / scale
                roi = clip_box([(region[0] - x) * factor, (region[1] - y) * factor,
                                region[2] * factor, region[3] * factor], variant.shape[1], variant.shape[0])
                if min(roi[2:]) < 2:
                    continue
                node = "AutoRecruit_" + name
                detail = self.context.run_recognition(node, variant, {node: {"roi": roi}})
                if not detail or not detail.hit:
                    continue
                bx, by, bw, bh = detail.box
                mapped = clip_box([x + bx / factor, y + by / factor, bw / factor, bh / factor],
                                  image.shape[1], image.shape[0])
                result = RecruitMatch(mapped, SimpleNamespace(text=""), 1 / factor, "template")
                if meta.get("guard"):
                    dx, dy, w, h = meta["guard_roi"]
                    guard = self._ocr(meta["guard"], [mapped[0] + dx / factor, mapped[1] + dy / factor,
                                                     w / factor, h / factor], 1 / factor, "template+ocr")
                    if guard is None:
                        result = None
                        continue
                    result.best_result, result.method = guard.best_result, guard.method
                self.hint = scale
                break
        if result is None and meta.get("fallback"):
            fallback_region = self._region({"search": meta["fallback_search"]}) if "fallback_search" in meta else region
            result = self._ocr(meta["fallback"], fallback_region, self.hint / self.normal, "ocr-fallback")
        elif result is None and kind == "OCR":
            scale = self.hint / self.normal
            if "anchor" in meta and self.results.get(meta["anchor"]):
                scale = self.results[meta["anchor"]].scale
            result = self._ocr(name, region, scale)
        self.results[name] = result
        return result

    def action_override(self, name):
        if name != "SwipeBanner" or self.frame is None:
            return {}
        x, y, w, h = self.content
        return {"AutoRecruit_SwipeBanner": {
            "begin": [round(x + w * 0.08), round(y + h * 0.9), 3, 3],
            "end": [round(x + w * 0.08), round(y + h * 0.33), 3, 3],
        }}
