"""读取打歌校准；新环境按正式资源初始化默认七点，不依赖旧运行缓存。"""

import json
from pathlib import Path


class MusicPointsError(ValueError):
    pass


def _read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise MusicPointsError(f"无法读取打歌坐标：{path}；请执行“检测打歌点位”重新校准") from error


def _validate(data, frame_size):
    if not isinstance(data, dict) or set(data) != {str(i) for i in range(1, 8)}:
        raise MusicPointsError("打歌坐标须包含1至7共七个点；请执行“检测打歌点位”重新校准")
    width, height = frame_size
    points = []
    for key in map(str, range(1, 8)):
        point = data[key]
        if (not isinstance(point, list) or len(point) != 2
                or any(type(value) is not int for value in point)
                or not 0 <= point[0] < width or not 0 <= point[1] < height):
            raise MusicPointsError(f"第{key}个打歌坐标无效或超出当前截图；请执行“检测打歌点位”重新校准")
        points.append(point)
    return points


def load_music_points(runtime_root, frame_size):
    """返回(七点坐标, 是否首次初始化)，已有文件无效时保留现场并拒绝点击。"""
    runtime_root = Path(runtime_root)
    cache = runtime_root / "local/temp/Easy.json"
    if cache.exists():
        return _validate(_read_json(cache), frame_size), False
    candidates = [runtime_root / prefix / "resource/base/data/music/default_easy.json"
                  for prefix in ("", "assets")]
    resource = next((path for path in candidates if path.is_file()), None)
    if resource is None:
        raise MusicPointsError("默认打歌坐标资源缺失，请更新资源包或执行“检测打歌点位”")
    default = _read_json(resource)
    if not isinstance(default, dict) or default.get("reference_size") != list(frame_size):
        raise MusicPointsError("默认打歌坐标仅适用于1280×720截图；请执行“检测打歌点位”重新校准")
    data = default.get("points")
    points = _validate(data, frame_size)
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        # 不覆盖初始化期间由校准任务写入的新文件。
        with cache.open("x", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=4)
    except FileExistsError:
        return _validate(_read_json(cache), frame_size), False
    except OSError as error:
        raise MusicPointsError(f"无法保存默认打歌坐标：{cache}；请检查目录写入权限") from error
    return points, True
