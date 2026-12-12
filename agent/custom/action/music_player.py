import os
import json
import time
from utils import logger

from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction
from maa.context import Context
from .music_points import load_music_points
from .music_capture import music_capture, MusicCaptureError
from .music_status import MusicStatus


@AgentServer.custom_action("TargetAreaSearchAndSave")
class   TargetAreaSearchAndSave(CustomAction):
    def run(
        self,
        context: Context,
        argv: CustomAction.RunArg,
    ) -> CustomAction.RunResult:
        #image getting
        img = context.tasker.controller.post_screencap().wait().get()
        reco = context.run_recognition("MusicalTargetRco", img)#在该识别域中识别结果自动按横轴排序，不用再处理
        if reco is None or not reco.hit:
            logger.info("识别出错，内容为空,请检查判定线样式")
            return CustomAction.RunResult(success=False)
        elif not (len(reco.filtered_results)==7) :
            logger.info("目标点不为7个，请检查难度或者更换打歌背景重新识别。如多次失败请更换其他方式。推荐音符速度设置2~4")
            return CustomAction.RunResult(success=False)
        target=reco.filtered_results[0:7]#只针对简单模式，其他模式再看
        clickpoints={}
        flag=0
        for i in target:
            flag+=1
            t=[0,0]
            t[0]=int(i.box[0]+i.box[2]/2)
            t[1]=int(i.box[1]+i.box[3]/2)
            clickpoints[f"{len(clickpoints)+1}"]=t
        path = "local/temp"
        file_path=f"{path}/Easy.json"
        os.makedirs(path, exist_ok=True)#文档操作,没有路径创造路径
        try:
            with open(file_path, 'w', encoding='utf-8') as file:
                json.dump(clickpoints,file)
        
            logger.info(f"数据已成功写入文件: {file_path}")
    
        except Exception as e:
            logger.info(f"写入文件时出错: {e}")
        return CustomAction.RunResult(success=True)

MUSIC_TIMEOUT = 210.0
TOUCH_HOLD = 0.012


def _click_points(controller, targets, stopping):
    for index, (x, y) in targets:
        if stopping():
            return False
        if not controller.post_click(x, y).wait().succeeded:
            if stopping():
                return False
            raise RuntimeError(f"第{index + 1}个点位点击失败")
    return not stopping()


def _pulse_points(controller, targets, stopping):
    """一帧的触点先全部按下，再全部抬起；任意失败也尝试清理所有触点。"""
    pending = []
    error = None
    try:
        for contact, (x, y) in targets:
            if stopping():
                return False
            pending.append(contact)
            if not controller.post_touch_down(x, y, contact=contact).wait().succeeded:
                raise RuntimeError(f"第{contact + 1}个触点按下失败")
        if pending and not stopping():
            time.sleep(TOUCH_HOLD)
    finally:
        for contact in pending:
            try:
                if not controller.post_touch_up(contact=contact).wait().succeeded:
                    # 即使一次抬起失败，也继续清理其他触点，并有限重试该触点。
                    if not controller.post_touch_up(contact=contact).wait().succeeded:
                        error = RuntimeError(f"第{contact + 1}个触点抬起失败")
            except Exception as failure:
                error = failure
        if error is not None:
            raise error
    return not stopping()


def _capture_frame(controller):
    capture = controller.post_screencap().wait()
    image = capture.get() if capture.succeeded else None
    if image is None or getattr(image, "ndim", 0) != 3:
        raise MusicCaptureError("打歌截图失败，任务已停止")
    return image


@AgentServer.custom_action("MusicPlayer")
class MusicPlayer(CustomAction):
    def run(self, context: Context, argv: CustomAction.RunArg, *, controller=None) -> CustomAction.RunResult:
        try:
            params = json.loads(argv.custom_action_param or "{}")
            mode = params.get("input_mode", "multitouch") if isinstance(params, dict) else "multitouch"
            if mode not in ("sequential", "multitouch"):
                raise ValueError(f"未知的打歌触控方式：{mode}")
            if controller is None:
                controller = context.tasker.controller
            with music_capture(controller, os.getcwd()) as capture:
                if capture is not controller:
                    logger.info("打歌已启用独立雷电快速截图，界面设备刷新不会改回普通ADB截图")
                return CustomAction.RunResult(success=self._play(context, capture, controller, mode))
        except Exception as error:
            logger.error(f"打歌已停止：{error}")
            return CustomAction.RunResult(success=False)

    def _play(self, context, capture_controller, controller, mode):
        if context.tasker.stopping:
            return False
        image = _capture_frame(capture_controller)
        shape = image.shape
        points, initialized = load_music_points(os.getcwd(), (shape[1], shape[0]))
        if initialized:
            logger.info("首次运行已初始化1280×720默认七点坐标；点位不准时请执行“检测打歌点位”")
        mode_name = "逐键点按" if mode == "sequential" else "快速多点"
        logger.info(f"打歌触控方式：{mode_name}；暂停和结束状态由后台进程识别")
        # Win32的contact是鼠标键，不能作为七个手指使用。
        multitouch = getattr(controller, "info", {}).get("type") != "win32"
        deadline = time.monotonic() + MUSIC_TIMEOUT

        def stopping():
            return context.tasker.stopping or time.monotonic() >= deadline

        captures = batches = 0
        capture_seconds = batch_seconds = 0.0
        with MusicStatus(context, os.getcwd(), shape) as status:
            try:
                while not stopping():
                    state = status.observe(image)
                    if state == "ended":
                        return True
                    if state == "playing":
                        targets = [(i, point) for i, point in enumerate(points)
                                   if not (image[point[1], point[0]] == [255, 255, 255]).all()]
                        if targets:
                            start = time.monotonic()
                            if mode == "sequential":
                                if not _click_points(controller, targets, stopping):
                                    return False
                            else:
                                groups = [targets] if multitouch else [[(0, point)] for _, point in targets]
                                for group in groups:
                                    if not _pulse_points(controller, group, stopping):
                                        return False
                            batches += 1
                            batch_seconds += time.monotonic() - start
                        else:
                            time.sleep(0.002)
                    else:
                        # 首帧状态未确认或处于暂停时，继续送最新截图但不发送触控。
                        time.sleep(0.02)
                    if stopping():
                        return False
                    start = time.monotonic()
                    image = _capture_frame(capture_controller)
                    capture_seconds += time.monotonic() - start
                    captures += 1
                    if image.shape != shape:
                        raise MusicCaptureError("打歌过程中截图尺寸改变，请重新校准")
                if not context.tasker.stopping:
                    logger.error("打歌超过210秒，已停止并释放触点")
                return False
            finally:
                logger.info("打歌性能：截图平均{:.1f}ms（{}帧），触控批次平均{:.1f}ms（{}批），"
                            "后台状态检查{}次、最长{:.1f}ms".format(
                    1000 * capture_seconds / max(1, captures), captures,
                    1000 * batch_seconds / max(1, batches), batches, status.scans, status.max_scan_ms))
