"""独立测试包的启动配置和旧轮数输入迁移，不操作界面或设备。"""

from copy import deepcopy


def prepare_test_config(config):
    result = deepcopy(config)
    result.update(EnableCheckVersion=False, EnableAutoUpdateMFA=False, EnableAutoUpdateResource=False)
    for key, tasks in result.items():
        if not (key == "TaskItems" or key.endswith(".TaskItems")) or not isinstance(tasks, list):
            continue
        for task in tasks:
            if not isinstance(task, dict) or task.get("entry") != "Entry_AutoRecruit":
                continue
            old_rounds = next((item.get("data", {}).get("海选轮数")
                               for item in task.get("advanced", []) if item.get("name") == "海选招募轮数"), None)
            advanced = [item for item in task.get("advanced", []) if item.get("name") != "海选招募轮数"]
            if advanced:
                task["advanced"] = advanced
            else:
                task.pop("advanced", None)
            options = task.setdefault("option", [])
            mode = next((item for item in options if item.get("name") == "海选停止方式"), None)
            if mode is None:
                mode = {"name": "海选停止方式", "index": 0}
                options.append(mode)
            sub_options = mode.setdefault("sub_options", [])
            rounds = next((item for item in sub_options if item.get("name") == "海选招募轮数"), None)
            if rounds is None:
                rounds = {"name": "海选招募轮数", "data": {"海选轮数": old_rounds or "1"}}
                sub_options.append(rounds)
            else:
                rounds.setdefault("data", {}).setdefault("海选轮数", old_rounds or "1")
    return result
