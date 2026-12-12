"""独立海选招募：识别当前状态后推进，每轮消费都重新校验。"""

import json
import re
import time
from dataclasses import dataclass

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction
from utils import logger
from .auto_recruit_vision import RecruitVision


@dataclass(frozen=True)
class RecruitOptions:
    batch_size: int = 1
    limit_mode: str = "rounds"
    rounds: int = 1
    max_swipes: int = 8
    timeout: int = 30

    @classmethod
    def parse(cls, raw):
        params = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(params, dict):
            raise ValueError("招募参数必须为对象")
        values = {}
        for key, default in (("batch_size", 1), ("rounds", 1), ("max_swipes", 8), ("timeout", 30)):
            value = params.get(key, default)
            if isinstance(value, bool) or not re.fullmatch(r"[0-9]+", str(value)):
                raise ValueError(f"{key} 必须为正整数")
            values[key] = int(value)
        mode = params.get("limit_mode", "rounds")
        if values["batch_size"] not in (1, 10, 100):
            raise ValueError("抽取档位只能为 1、10 或 100")
        if mode not in ("rounds", "tickets"):
            raise ValueError("停止方式只能为 rounds 或 tickets")
        if not 1 <= values["rounds"] <= 100000:
            raise ValueError("招募轮数须在 1~100000 之间")
        if not 1 <= values["max_swipes"] <= 20 or not 5 <= values["timeout"] <= 300:
            raise ValueError("滑动上限须在 1~20，状态超时须在 5~300 秒")
        return cls(limit_mode=mode, **values)


def read_number(reco):
    """只接受整数或严格三位分组；兼容 OCR 将千分位逗号读成点号。"""
    if not reco or not reco.hit or not reco.best_result:
        return None
    text = re.sub(r"\s", "", reco.best_result.text).replace("，", ",")
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,3}(?:\.[0-9]{3})+)", text):
        return None
    return int(text.replace(",", "").replace(".", ""))


def load_options(context, raw):
    params = json.loads(raw) if isinstance(raw, str) else dict(raw)
    # v5 覆盖 custom_action_param 会整体替换，三个界面选项使用不同节点。
    for key, node in (("batch_size", "BatchConfig"), ("limit_mode", "ModeConfig"), ("rounds", "RoundsConfig")):
        data = context.get_node_data(f"AutoRecruit_{node}")
        if data and "value" in data.get("attach", {}):
            params[key] = data["attach"]["value"]
    return RecruitOptions.parse(params)


class RecruitSession:
    """会话计数保存在本次调用中，不写回资源，也不影响其他任务。"""

    REVEAL_READY_SECONDS = 1.0
    REVEAL_RETRY_SECONDS = 2.0
    REVEAL_MAX_CLICKS = 3

    def __init__(self, context, options, clock=time.monotonic, sleep=time.sleep, vision=None):
        self.context = context
        self.options = options
        self.clock = clock
        self.sleep = sleep
        self.vision = vision
        self.phase = "detect"
        self.check_recruit_alerts = False
        self.deadline = clock() + options.timeout
        self.completed = 0
        self.swipes = 0
        self.pending_draw = False
        self.finishing_previous = False
        self.adopted_confirm = False
        self.reveal_started = False
        self.reveal_control = None
        self.reveal_control_since = None
        self.reveal_clicks = {}
        self.reveal_last_click_at = {}
        self.popup_clicks = 0
        self.next_action_at = 0
        self.stable_key = None
        self.stable_count = 0
        self.reason = ""
        self.wait_reason = ""

    def _finish(self, success, reason):
        self.reason = reason
        message = f"海选招募：{reason}；已完成 {self.completed} 轮，共 {self.completed * self.options.batch_size} 抽"
        if success:
            logger.info(message)
        else:
            logger.error(message)
        return success

    def _phase(self, name):
        self.phase = name
        if name in ("pool", "confirm", "draw", "wait_skip", "reveal", "result"):
            self.check_recruit_alerts = True
        self.deadline = self.clock() + self.options.timeout
        self.wait_reason = ""
        self.stable_key = None
        self.stable_count = 0
        self.reveal_control = None
        self.reveal_control_since = None
        if name in ("draw", "wait_skip", "reveal"):
            self.reveal_clicks.clear()
            self.reveal_last_click_at.clear()

    def _stable(self, key):
        if key == self.stable_key:
            self.stable_count += 1
        else:
            self.stable_key, self.stable_count = key, 1
        return self.stable_count >= 2

    def _reco(self, name, image):
        if self.vision is not None:
            return self.vision.recognize(name, image)
        detail = self.context.run_recognition(f"AutoRecruit_{name}", image)
        return detail if detail and detail.hit else None

    def _act(self, name, reco=None):
        if self.context.tasker.stopping:
            return False
        box = reco.box if reco else [0, 0, 0, 0]
        if self.vision is not None:
            detail = self.context.run_action(f"AutoRecruit_{name}", box,
                                            pipeline_override=self.vision.action_override(name))
        else:
            detail = self.context.run_action(f"AutoRecruit_{name}", box)
        self.stable_key = None
        self.stable_count = 0
        # 已发送的点击不因下一帧仍显示旧画面而重复发送。
        self.next_action_at = self.clock() + 0.7
        return bool(detail and detail.success)

    def _is_pool(self, image):
        return self._reco("PoolTitle", image) and self._reco("Lobby", image)

    def _detect_start(self, image):
        """先识别入口页面；弹窗优先于背景，不把旧结果计入新轮数。"""
        previous = False
        if self._reco("ConfirmTitle", image) and self._reco("ConsumeText", image):
            phase = "confirm"
        elif self._reco("WarehouseNotice", image):
            phase, previous = "reveal", True
        elif self._reco("ResultTitle", image) and self._reco("ResultOK", image):
            phase = "result"
        elif self._reco("Touch", image):
            phase, previous = "draw", True
        elif self._reco("Skip", image):
            phase, previous = "wait_skip", True
        elif self._reco("MenuPanel", image):
            phase = "navigate"
        elif self._is_pool(image):
            phase = "pool"
        elif (self._reco("Lobby", image) or self._reco("Home", image)
              or self._reco("MenuButton", image)):
            phase = "navigate"
        else:
            self.stable_key = None
            return None
        if not self._stable(("start", phase, previous)):
            return None
        self.finishing_previous = previous
        self.adopted_confirm = phase == "confirm"
        self._phase(phase)
        logger.info(f"海选招募：已识别启动页面，接续阶段 {phase}")
        return None

    def _navigate(self, image):
        if self.phase in ("navigate", "wait_menu") and self._reco("MenuPanel", image):
            entry = self._reco("MenuScout", image)
            if entry:
                if not self._act("MenuScout", entry):
                    return self._finish(False, "点击菜单招募失败")
                self._phase("wait_lobby")
            else:
                self.wait_reason = "菜单已打开，等待识别菜单中的招募"
        elif self.phase == "wait_menu":
            self.wait_reason = "已点击右上角菜单，等待菜单打开"
        elif self._is_pool(image):
            self._phase("pool")
        elif self.phase in ("pool", "wait_pool"):
            return None
        elif self._reco("Lobby", image):
            banner = self._reco("Banner", image)
            if banner:
                if not self._act("Banner", banner):
                    return self._finish(False, "点击海选 banner 失败")
                self._phase("wait_pool")
            elif self.swipes >= self.options.max_swipes:
                return self._finish(False, "达到 banner 滑动上限，未找到海选招募")
            else:
                if not self._act("SwipeBanner"):
                    return self._finish(False, "滑动招募 banner 失败")
                self.swipes += 1
        elif self.phase == "navigate":
            entry = self._reco("HomeEntry", image) if self._reco("Home", image) else None
            if entry:
                if not self._act("HomeEntry", entry):
                    return self._finish(False, "点击主页招募失败")
                self._phase("wait_lobby")
            else:
                menu = self._reco("MenuButton", image)
                if menu:
                    if not self._act("MenuButton", menu):
                        return self._finish(False, "点击右上角菜单失败")
                    self._phase("wait_menu")
        return None

    def _select(self, image):
        if not self._is_pool(image):
            return None
        balance = read_number(self._reco("PoolTickets", image))
        if balance is None:
            self.stable_key = None
            return None
        if not self._stable(("pool", balance)):
            return None
        if balance < self.options.batch_size:
            return self._finish(True, "海选招募券不足所选档位，停止且不降档")
        name = f"Pull{self.options.batch_size}"
        button = self._reco(name, image)
        if button:
            if not self._act(name, button):
                return self._finish(False, "点击抽取按钮失败")
            self._phase("confirm")
        return None

    def _confirm(self, image):
        title = self._reco("ConfirmTitle", image)
        body = self._reco("ConsumeText", image)
        if not title or not body:
            self.stable_key = None
            self.wait_reason = "未识别到海选招募标题或消耗正文"
            return None
        text = re.sub(r"\s", "", body.best_result.text)
        expected = f"消耗海选招募券{self.options.batch_size}张"
        # 先等待同一正文连续出现，再对异常正文停止；不点击任何未知 OK。
        if text != expected:
            if self.adopted_confirm and re.fullmatch(r"消耗海选招募券(?:1|10|100)张", text):
                cancel = self._reco("CancelConfirm", image)
                if cancel and self._stable(("cancel-previous", text)):
                    if not self._act("CancelConfirm", cancel):
                        return self._finish(False, "取消旧档位招募确认框失败")
                    self.adopted_confirm = False
                    self._phase("wait_pool")
                    logger.info("海选招募：已取消旧档位确认框，重新选择当前设置的档位")
                return None
            if self._stable(("wrong-consume", text)):
                return self._finish(False, f"确认框消耗与所选档位不符：{text}")
            return None
        before = read_number(self._reco("BeforeTickets", image))
        after = read_number(self._reco("AfterTickets", image))
        ok = self._reco("ConfirmOK", image)
        if before is None or after is None or not ok:
            self.stable_key = None
            missing = []
            if before is None:
                missing.append("扣券前余额无法识别为整数")
            if after is None:
                missing.append("扣券后余额无法识别为整数")
            if not ok:
                missing.append("确认按钮未识别")
            self.wait_reason = "、".join(missing)
            return None
        self.wait_reason = ""
        if not self._stable(("confirm", text, before, after)):
            return None
        if before < self.options.batch_size:
            return self._finish(True, "确认框海选招募券不足，停止")
        if before - after != self.options.batch_size:
            return self._finish(False, f"确认框票券前后差值与所选档位不符：{before} → {after}，应消耗{self.options.batch_size}张")
        if not self._act("ConfirmOK", ok):
            return self._finish(False, "确认招募失败")
        self.pending_draw = True
        self.finishing_previous = False
        self.adopted_confirm = False
        self.reveal_started = False
        self.popup_clicks = 0
        self._phase("draw")
        return None

    def _click_reveal_control(self, name, reco):
        """先等待控件持续出现，再有限重试；发送点击不代表游戏已切换界面。"""
        now = self.clock()
        if self.reveal_control != name:
            self.reveal_control = name
            self.reveal_control_since = now
            return None
        if now - self.reveal_control_since < self.REVEAL_READY_SECONDS:
            return None
        attempts = self.reveal_clicks.get(name, 0)
        label = "TOUCH SCREEN" if name == "Touch" else "SKIP"
        if attempts >= self.REVEAL_MAX_CLICKS:
            self.wait_reason = f"{label}已点击{attempts}次，仍未切换界面"
            return None
        if attempts and now - self.reveal_last_click_at[name] < self.REVEAL_RETRY_SECONDS:
            return None
        if now >= self.deadline:
            return None
        if not self._act(name, reco):
            return self._finish(False, f"点击 {label} 失败")
        attempts += 1
        self.reveal_clicks[name] = attempts
        self.reveal_last_click_at[name] = self.clock()
        self.reveal_started = True
        # 保持本轮同一个截止时间；下一帧仍需检测原按钮和后续界面。
        self.phase = "wait_skip" if name == "Touch" else "reveal"
        self.wait_reason = f"已点击{label}{attempts}次，等待界面切换"
        logger.info(f"海选招募：已点击 {label}（{attempts}/{self.REVEAL_MAX_CLICKS}），等待界面切换")
        return None

    def _draw(self, image):
        result = self._reco("ResultTitle", image)
        result_ok = self._reco("ResultOK", image) if result else None
        if result and result_ok and self.reveal_started:
            self.reveal_control = None
            self.reveal_control_since = None
            if not self._stable("result"):
                return None
            if not self.pending_draw:
                if self.finishing_previous:
                    self.finishing_previous = False
                    logger.info("海选招募：已完成启动前的招募展示，不计入本次轮数")
                    self._phase("result")
                    return None
                return self._finish(False, "结果页不属于本次已确认招募，停止")
            self.pending_draw = False
            self.completed += 1
            logger.info(f"海选招募：第 {self.completed} 轮完成")
            if self.options.limit_mode == "rounds" and self.completed >= self.options.rounds:
                return self._finish(True, "已达到指定轮数，停留在结果页")
            self._phase("result")
            return None
        self.stable_key = None
        # 仅在本轮已确认后处理招募动画中的明确控件。
        if self._reco("WarehouseNotice", image):
            button = self._reco("NoticeOK", image)
            if button:
                self.reveal_control = None
                self.reveal_control_since = None
                return self._dismiss("NoticeOK", button)
        close = self._reco("CloseReveal", image)
        if close:
            self.reveal_control = None
            self.reveal_control_since = None
            return self._dismiss("CloseReveal", close)
        # 后续控件优先；已显示 SKIP 时，不再重试 TOUCH。
        skip = self._reco("Skip", image)
        if skip:
            return self._click_reveal_control("Skip", skip)
        if self.phase in ("draw", "wait_skip"):
            touch = self._reco("Touch", image)
            if touch:
                return self._click_reveal_control("Touch", touch)
        self.reveal_control = None
        self.reveal_control_since = None
        self.wait_reason = "等待招募展示控件或结果页"
        return None

    def _dismiss(self, name, reco):
        if self.popup_clicks >= 20:
            return self._finish(False, "招募展示弹窗处理达到上限")
        if not self._act(name, reco):
            return self._finish(False, "关闭招募展示弹窗失败")
        self.reveal_started = True
        self.popup_clicks += 1
        return None

    def _result(self, image):
        if not self._reco("ResultTitle", image):
            return None
        balance = read_number(self._reco("ResultTickets", image))
        if balance is not None and balance < self.options.batch_size:
            if self._stable(("exhausted", balance)):
                return self._finish(True, "剩余海选招募券不足所选档位，停止且不降档")
            return None
        name = f"Repeat{self.options.batch_size}"
        repeat = self._reco(name, image)
        if repeat:
            if not self._act(name, repeat):
                return self._finish(False, "点击继续招募失败")
            self._phase("confirm")
        else:
            # 单抽/十连的结果布局若不同，回海选页重新选同一档位。
            ok = self._reco("ResultOK", image)
            if ok:
                if not self._act("ResultOK", ok):
                    return self._finish(False, "返回海选页面失败")
                self._phase("wait_pool")
        return None

    def run(self):
        while not self.context.tasker.stopping:
            if self.clock() >= self.deadline:
                detail = f"；{self.wait_reason}" if self.wait_reason else ""
                return self._finish(False, f"等待 {self.phase} 超时，保留现场{detail}")
            capture = self.context.tasker.controller.post_screencap().wait()
            image = capture.get() if capture.succeeded else None
            if image is None:
                return self._finish(False, "截图失败")
            if self.clock() < self.next_action_at:
                self.sleep(0.2)
                continue
            # 导航到海选前跳过异常弹窗的文字识别，进入海选流程后再检查。
            if self.check_recruit_alerts:
                if self._reco("NetworkError", image):
                    return self._finish(False, "检测到网络或游戏异常，停止并保留弹窗")
                if self._reco("Insufficient", image):
                    return self._finish(True, "检测到票券不足提示，停止")
            if self.phase == "detect":
                outcome = self._detect_start(image)
            elif self.phase in ("navigate", "wait_menu", "wait_lobby", "wait_pool"):
                # 遇到已知招募弹窗时重新判定；仍需通过完整消费校验。
                if self._reco("ConfirmTitle", image):
                    self._phase("detect")
                    outcome = None
                else:
                    outcome = self._navigate(image)
            elif self.phase == "pool":
                outcome = self._select(image)
            elif self.phase == "confirm":
                outcome = self._confirm(image)
            elif self.phase in ("draw", "wait_skip", "reveal"):
                outcome = self._draw(image)
            else:
                outcome = self._result(image)
            if outcome is not None:
                return outcome
            self.sleep(0.2)
        return self._finish(False, "用户已停止任务")


@AgentServer.custom_action("AutoRecruit")
class AutoRecruit(CustomAction):
    def run(self, context: Context, argv: CustomAction.RunArg) -> CustomAction.RunResult:
        try:
            options = load_options(context, argv.custom_action_param)
            success = RecruitSession(context, options, vision=RecruitVision(context)).run()
        except Exception:
            logger.exception("自动海选招募失败，未自动重试消费")
            success = False
        return CustomAction.RunResult(success=success)
