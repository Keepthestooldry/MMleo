"""完整验证包的配置准备；保留已有选项，并迁移巡演旧高级输入。"""

from copy import deepcopy


TOUR_INPUTS = (
    ("手动输入巡演执行次数", "输入巡演执行次数", "巡演执行次数", 3),
    ("手动输入巡演关卡", "输入巡演关卡(01~30的二位纯数字)", "选择巡演关卡", 1),
)


def migrate_continuous_concert(config):
    tasks = config.get("TaskItems")
    if not isinstance(tasks, list):
        return
    entry = "Entry_ContinuousConcert"
    existing = next((task for task in tasks if task.get("entry") == entry), None)
    single = next((task for task in tasks if task.get("name") == "临时打歌"
                   and task.get("entry") == "星光演唱会打歌中"), None)
    if not single:
        return
    options = single.get("option", [])
    mode = next((option for option in options if option.get("name") == "临时打歌模式"), None)
    if not mode:
        return
    single["option"] = [option for option in options if option is not mode]
    single["doc"] = "从游戏内的打歌界面开始，只打一场。"
    if mode.get("index") != 1 or existing is not None:
        return

    controls = next((option for option in options if option.get("name") == "临时打歌触控方式"), None)
    repeat_options = list(mode.get("sub_options", []))
    if controls:
        repeat_options.append({**controls, "name": "连续演唱会触控方式"})
    repeat = {"name": "连续演唱会", "entry": entry, "default_check": single.get("default_check", False),
              "option": repeat_options}
    single["default_check"] = False
    tasks.insert(tasks.index(single) + 1, repeat)
    ordering = config.get("CurrentTasks")
    old_key = "临时打歌<|||>星光演唱会打歌中"
    new_key = f"连续演唱会<|||>{entry}"
    if isinstance(ordering, list) and old_key in ordering and new_key not in ordering:
        ordering.insert(ordering.index(old_key) + 1, new_key)


def migrate_config(config):
    result = deepcopy(config)

    def visit(value):
        if isinstance(value, list):
            for child in value:
                visit(child)
        elif isinstance(value, dict):
            migrate_continuous_concert(value)
            if value.get("entry") == "Entry_TourMap":
                advanced = value.get("advanced", [])
                for name, field, parent, default_index in TOUR_INPUTS:
                    old = next((item for item in advanced if item.get("name") == name), None)
                    if old is None:
                        continue
                    data = old.get("data", {})
                    text = data.get(field)
                    if text is None:
                        continue
                    options = value.setdefault("option", [])
                    option = next((item for item in options if item.get("name") == parent), None)
                    if option is None:
                        option = {"name": parent, "index": default_index}
                        options.append(option)
                    children = option.setdefault("sub_options", [])
                    child = next((item for item in children if item.get("name") == name), None)
                    if child is None:
                        children.append({"name": name, "data": {field: str(text)}})
                    else:
                        child.setdefault("data", {}).setdefault(field, str(text))
                    advanced = [item for item in advanced if item.get("name") != name]
                if advanced:
                    value["advanced"] = advanced
                else:
                    value.pop("advanced", None)
            for child in list(value.values()):
                visit(child)

    visit(result)
    return result


def prepare_verification_config(config):
    result = migrate_config(config)
    result.update(MmleoNormalizeLdPlayer=True, NoAutoStart=True, EnableCheckVersion=False,
                  EnableAutoUpdateMFA=False, EnableAutoUpdateResource=False)
    return result
