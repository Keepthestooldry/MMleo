"""组装本地独立海选测试界面；不下载文件、不修改现用发布包。"""

import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path, PurePosixPath
import shutil
import sys
import zipfile
from copy import deepcopy

from recruit_test_config import prepare_test_config

ROOT = Path(__file__).resolve().parents[1]
GUI_SHA256 = "629f8a635d88c92f6b180d08a3cc3d901d24a11b29a850d1329da80b4f47e541"
GUI_URL = "https://github.com/MaaXYZ/MFAAvalonia/releases/download/v2.6.7/MFAAvalonia-v2.6.7-win-x64.zip"


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")


def make_test_interface(source):
    interface = deepcopy(source)
    interface["name"] = "MMleo 海选招募测试版"
    interface["version"] = "v0.0.0-recruit-test"
    interface["custom_title"] = "MMleo 海选招募测试版（手动开始）"
    # 保留旧海选验证环境；完整发布包由新版构建器负责。
    interface["mfa_min_version"] = "v2.6.7"
    interface["mfa_max_version"] = "v2.6.7"
    interface["task"] = [task for task in interface["task"] if task["entry"] == "Entry_AutoRecruit"]
    if len(interface["task"]) != 1:
        raise ValueError("未找到唯一的自动海选任务入口")
    required = set()
    pending = list(interface["task"][0].get("option", []))
    while pending:
        name = pending.pop()
        if name in required:
            continue
        required.add(name)
        for case in interface["option"][name].get("cases", []):
            pending.extend(case.get("option", []))
    interface["option"] = {key: value for key, value in interface["option"].items() if key in required}
    interface["advanced"] = {key: interface.get("advanced", {})[key] for key in interface["task"][0].get("advanced", [])}
    interface["controller"] = [item for item in interface["controller"] if item["type"] == "Adb"]
    interface["agent"] = {"child_exec": "{PROJECT_DIR}/../.venv/Scripts/python.exe",
                          "child_args": ["-u", "{PROJECT_DIR}/agent/main.py"]}
    interface.pop("mirrorchyan_rid", None)
    interface.pop("mirrorchyan_multiplatform", None)
    return interface


def build(archive, output):
    output = output.resolve()
    if output.parent != ROOT or output.name != "test-build":
        raise ValueError("仅允许在当前开发仓库的 test-build 目录组装")
    if not archive.is_file() or sha256(archive) != GUI_SHA256:
        raise ValueError("GUI 压缩包不存在或与官方 v2.6.7 SHA256 不符")
    if importlib.metadata.version("maafw") != "5.6.0":
        raise ValueError("请使用项目 .venv 中已经验证的 maafw 5.6.0 运行")
    python = ROOT / ".venv/Scripts/python.exe"
    if Path(sys.executable).resolve() != python.resolve():
        raise ValueError("必须使用当前项目 .venv/Scripts/python.exe")
    marker = output / "test-package.json"
    if output.exists() and any(output.iterdir()):
        if not marker.is_file() or json.loads(marker.read_text(encoding="utf-8")).get("kind") != "MMleo-recruit-local-test":
            raise ValueError("目标目录非本工具生成的测试包，保留现有内容并停止")
    output.mkdir(exist_ok=True)
    (output / ".gitignore").write_text("# 本地可运行测试包及用户配置，不提交。\n*\n", encoding="utf-8")
    write_json(marker, {"kind": "MMleo-recruit-local-test", "status": "building"})

    with zipfile.ZipFile(archive) as package:
        # 官方包为平铺布局；解压前逐项确认路径不会越出目标目录。
        for entry in package.infolist():
            relative = PurePosixPath(entry.filename)
            target = (output / Path(*relative.parts)).resolve()
            if relative.is_absolute() or not target.is_relative_to(output):
                raise ValueError(f"不安全的压缩包路径：{entry.filename}")
        package.extractall(output)

    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".gitignore")
    shutil.copytree(ROOT / "agent", output / "agent", dirs_exist_ok=True, ignore=ignore)
    shutil.copytree(ROOT / "assets/resource", output / "resource", dirs_exist_ok=True, ignore=ignore)
    for name in ("logo.ico", "LICENSE"):
        shutil.copy2(ROOT / name, output / name)
    shutil.copy2(ROOT / "docs/zh_cn/自动海选招募.md", output / "自动海选招募说明.md")
    shutil.copy2(ROOT / "tools/recruit_test_config.py", output / "recruit_test_config.py")
    native = ROOT / ".venv/Lib/site-packages/maa/bin"
    # GUI 与 Agent 使用同一版本的原生库；同时覆盖 GUI 的标准 native 布局。
    shutil.copytree(native, output / "runtimes/win-x64/native", dirs_exist_ok=True)
    shutil.copytree(ROOT / ".venv/Lib/site-packages/MaaAgentBinary", output / "libs/MaaAgentBinary",
                    dirs_exist_ok=True, ignore=ignore)

    interface = make_test_interface(json.loads((ROOT / "assets/interface.json").read_text(encoding="utf-8")))
    write_json(output / "interface.json", interface)
    write_json(output / "config/pip_config.json", {"enable_pip_install": False})
    config_path = output / "config/config.json"
    config = json.loads(config_path.read_text(encoding="utf-8-sig")) if config_path.exists() else {}
    write_json(config_path, prepare_test_config(config))
    settings = {"NoAutoStart": "True", "EnableCheckVersion": "False", "EnableAutoUpdateMFA": "False",
                "EnableAutoUpdateResource": "False", "UseDirectML": "False", "ShouldMinimizeToTray": "False"}
    settings_path = output / "appsettings.json"
    existing = json.loads(settings_path.read_text(encoding="utf-8-sig")) if settings_path.exists() else {}
    write_json(settings_path, {**existing, **settings})
    (output / "launch_test.py").write_text('''"""手动启动隔离测试界面，不自动执行任务。"""
import json
import os
from pathlib import Path
import subprocess
from recruit_test_config import prepare_test_config

root = Path(__file__).resolve().parent
settings_path = root / "appsettings.json"
settings = json.loads(settings_path.read_text(encoding="utf-8-sig")) if settings_path.exists() else {}
settings.update(NoAutoStart="True", EnableCheckVersion="False", EnableAutoUpdateMFA="False", EnableAutoUpdateResource="False")
settings_path.write_text(json.dumps(settings, ensure_ascii=False, indent=4), encoding="utf-8")
config_path = root / "config/config.json"
config = json.loads(config_path.read_text(encoding="utf-8-sig")) if config_path.exists() else {}
config_path.write_text(json.dumps(prepare_test_config(config), ensure_ascii=False, indent=4), encoding="utf-8")
environment = os.environ.copy()
environment["PYTHONUTF8"] = "1"
environment["PYTHONDONTWRITEBYTECODE"] = "1"
with (root / "launcher.log").open("a", encoding="utf-8") as log:
    subprocess.Popen([str(root / "MFAAvalonia.exe")], cwd=root, env=environment, stdout=log, stderr=log)
''', encoding="utf-8")
    (output / "启动海选测试.cmd").write_bytes(
        b'@echo off\r\ncd /d "%~dp0"\r\nstart "" "%~dp0..\\.venv\\Scripts\\pythonw.exe" "%~dp0launch_test.py"\r\n')
    (output / "开始测试.txt").write_text('''海选招募独立测试版

1. 打开模拟器和游戏，可停在主页或招募流程中的已知节点（确认框、TOUCH、SKIP、结果等）。
2. 双击本目录“启动海选测试.cmd”。
3. 选择官服/B服，以及与游戏对应的模拟器设备。
4. 任务只提供“自动海选招募”。先选择“单抽、指定轮数”，在出现的轮数输入框填1。
5. 手动点击“开始任务”。正常应完成1次招募，停止在结果页。
6. 再测试单抽2轮、10连1轮、100连2轮。结果页每完成一轮计数一次。
7. 遇到异常点击停止，保留截图及本目录 debug、logs 日志。

这个测试包不自动开始招募；不会更新或覆盖原来的 MMleo 软件。
这里是源码快照：源码有新修复时，请关闭测试界面，再重新运行构建工具同步。
本地复用上一级 .venv 和 D:/python/3.12.10，不能只把 test-build 目录移到其他电脑。
''', encoding="utf-8-sig")
    sources = {
        "agent/custom/action/auto_recruit.py": ROOT / "agent/custom/action/auto_recruit.py",
        "resource/base/pipeline/AutoRecruit.json": ROOT / "assets/resource/base/pipeline/AutoRecruit.json",
    }
    manifest = {"kind": "MMleo-recruit-local-test", "status": "built", "gui_version": "v2.6.7",
                "gui_url": GUI_URL, "gui_archive": str(archive.resolve()), "gui_sha256": GUI_SHA256,
                "framework_version": "5.6.0", "python": str(python),
                "source_hashes": {name: sha256(path) for name, path in sources.items()},
                "source_task_count": 1, "default_batch": 1, "default_rounds": 1,
                "auto_start": False, "auto_update": False}
    write_json(marker, manifest)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    print(f"启动入口：{output / '启动海选测试.cmd'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gui-archive", type=Path,
                        default=Path(r"D:\插件\MFAAvalonia\MFAAvalonia-v2.6.7-win-x64.zip"))
    args = parser.parse_args()
    build(args.gui_archive, ROOT / "test-build")


if __name__ == "__main__":
    main()
