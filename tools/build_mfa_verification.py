"""离线组装包含全部任务的MFA验证包；不启动GUI、不连接游戏。"""

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import zipfile

from mfa_config import prepare_verification_config
from mfa_gui.package_patch import CORE as PATCHED_GUI_CORE, apply_patch as apply_gui_patch

ROOT = Path(__file__).resolve().parents[1]
VERSIONS = json.loads((ROOT / "tools/mfa_versions.json").read_text(encoding="utf-8"))


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")


def copy_python(base, target):
    if not (base / "python312.dll").is_file() or not (base / "Lib/encodings").is_dir():
        raise ValueError("需要现有的Windows Python 3.12完整运行时")
    target.mkdir(parents=True, exist_ok=True)
    for name in ("python.exe", "pythonw.exe", "python3.dll", "python312.dll",
                 "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        if (base / name).is_file():
            shutil.copy2(base / name, target / name)
    for name in ("DLLs", "Lib", "tcl"):
        if (base / name).is_dir():
            shutil.copytree(base / name, target / name, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("site-packages", "__pycache__", "*.pyc", "test", "tests"))


def build(archive, wheelhouse, output, python_base):
    output = output.resolve()
    if not PATCHED_GUI_CORE.is_file():
        raise ValueError("请先运行tools/mfa_gui/build_patched_mfa.ps1构建设备列表适配")
    if output != ROOT / "upgrade-build":
        raise ValueError("仅允许组装当前仓库的upgrade-build目录")
    if sha256(archive) != VERSIONS["windows_x64_sha256"]:
        raise ValueError("MFA官方包SHA256不符，停止组装")
    marker = output / "verification-package.json"
    if output.exists() and any(output.iterdir()):
        if not marker.is_file() or json.loads(marker.read_text(encoding="utf-8")).get("kind") != "MMleo-full-mfa-verification":
            raise ValueError("已有目录不属于本构建器，保留原文件")
    output.mkdir(exist_ok=True)
    (output / ".gitignore").write_text("*\n", encoding="utf-8")
    write_json(marker, {"kind": "MMleo-full-mfa-verification", "status": "building"})
    with zipfile.ZipFile(archive) as package:
        for entry in package.infolist():
            relative = PurePosixPath(entry.filename)
            target = (output / Path(*relative.parts)).resolve()
            if relative.is_absolute() or not target.is_relative_to(output):
                raise ValueError(f"压缩包路径越界：{entry.filename}")
            # GUI自带根目录副本会被其启动清理；只保留标准libs布局。
            if relative.parts and relative.parts[0] == "MaaAgentBinary":
                continue
            package.extract(entry, output)

    copy_python(python_base, output / "python")
    subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--no-cache-dir",
                    "--find-links", str(wheelhouse), "--target", str(output / "python/Lib/site-packages"),
                    "--upgrade", "-r", str(ROOT / "requirements.txt")], check=True)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".gitignore")
    shutil.copytree(ROOT / "agent", output / "agent", dirs_exist_ok=True, ignore=ignore)
    shutil.copytree(ROOT / "assets/resource", output / "resource", dirs_exist_ok=True, ignore=ignore)
    shutil.copytree(ROOT / "docs", output / "docs", dirs_exist_ok=True, ignore=ignore)
    for name in ("requirements.txt", "LICENSE", "README.md", "logo.ico"):
        shutil.copy2(ROOT / name, output / name)
    (output / "Assets").mkdir(exist_ok=True)
    shutil.copy2(ROOT / "logo.ico", output / "Assets/logo.ico")
    shutil.copy2(ROOT / "tools/mfa_config.py", output / "mfa_config.py")
    interface = json.loads((ROOT / "assets/interface.json").read_text(encoding="utf-8"))
    interface["version"] = "v0.0.0-mfa-verify"
    interface["custom_title"] = f"MMleo 完整验证版 · MFA {VERSIONS['gui_version']}"
    interface["agent"] = {"child_exec": "{PROJECT_DIR}/python/python.exe",
                          "child_args": ["-u", "{PROJECT_DIR}/agent/main.py"]}
    for task in interface["task"]:
        task["default_check"] = False
    write_json(output / "interface.json", interface)
    write_json(output / "config/pip_config.json", {"enable_pip_install": False})
    config_path = output / "config/config.json"
    config = json.loads(config_path.read_text(encoding="utf-8-sig")) if config_path.exists() else {}
    write_json(config_path, prepare_verification_config(config))
    (output / "launch_verification.py").write_text('''"""手动打开完整验证界面，不自动开始任务。"""
import json
import os
from pathlib import Path
import subprocess
from mfa_config import prepare_verification_config
root = Path(__file__).resolve().parent
for path in [root / "config/config.json", *sorted((root / "config/instances").glob("*.json"))]:
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        path.write_text(json.dumps(prepare_verification_config(data), ensure_ascii=False, indent=4), encoding="utf-8")
environment = os.environ.copy()
environment.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
environment["PATH"] = str(root) + os.pathsep + environment.get("PATH", "")
with (root / "launcher.log").open("a", encoding="utf-8") as log:
    subprocess.Popen([str(root / "MFAAvalonia.exe")], cwd=root, env=environment, stdout=log, stderr=log)
''', encoding="utf-8")
    (output / "启动完整验证版.cmd").write_bytes(
        b'@echo off\r\ncd /d "%~dp0"\r\nstart "" "%~dp0python\\pythonw.exe" "%~dp0launch_verification.py"\r\n')
    (output / "开始验证.txt").write_text(
        f"MMleo完整验证包，包含全部{len(interface['task'])}项任务。\n"
        "双击“启动完整验证版.cmd”，选择设备及资源，再勾选需要测试的任务，手动开始。\n"
        "海选轮数仅在指定轮数时显示。巡演选择自定义次数/手动关卡后显示对应输入。\n"
        "内置Python 3.12及依赖；系统还需.NET 10。本机已安装。\n"
        "不复制原发布包的个人配置，不自动运行或更新。旧发布包、旧海选测试包均保留。\n"
        "旧巡演输入迁移会在启动前处理复制到本包中的配置；不要覆盖原包配置。\n",
        encoding="utf-8-sig")
    python = output / "python/python.exe"
    actual = subprocess.check_output([str(python), "-B", "-c",
        "from maa.library import Library; print(Library.version())"], text=True).strip()
    if actual.lstrip("v") != VERSIONS["framework_version"]:
        raise ValueError(f"Python SDK框架版本不符：{actual}")
    manifest = {"kind": "MMleo-full-mfa-verification", "status": "built", **VERSIONS,
                "python_version": "3.12.10", "python_self_contained": True,
                "task_count": len(interface["task"]), "auto_start": False,
                "source_interface_sha256": sha256(ROOT / "assets/interface.json"),
                "packaged_interface_sha256": sha256(output / "interface.json"),
                "agent_sha256": sha256(output / "agent/custom/action/auto_recruit.py"),
                "music_player_sha256": sha256(output / "agent/custom/action/music_player.py"),
                "music_points_helper_sha256": sha256(output / "agent/custom/action/music_points.py"),
                "music_capture_helper_sha256": sha256(output / "agent/custom/action/music_capture.py"),
                "music_capture_worker_sha256": sha256(output / "agent/music_capture_worker.py"),
                "music_status_helper_sha256": sha256(output / "agent/custom/action/music_status.py"),
                "music_status_worker_sha256": sha256(output / "agent/music_status_worker.py"),
                "default_music_points_sha256": sha256(output / "resource/base/data/music/default_easy.json"),
                "wheel_hashes": {p.name: sha256(p) for p in sorted(wheelhouse.glob("*.whl"))}}
    write_json(marker, manifest)
    apply_gui_patch(output)
    manifest = json.loads(marker.read_text(encoding="utf-8"))
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gui-archive", type=Path,
                        default=Path(r"D:\插件\MFAAvalonia") / VERSIONS["windows_x64_archive"])
    parser.add_argument("--wheelhouse", type=Path, default=Path(r"D:\Dependencies\MMleo\mfa-2.16.4\wheels"))
    parser.add_argument("--python-base", type=Path, default=Path(sys.base_prefix))
    args = parser.parse_args()
    build(args.gui_archive, args.wheelhouse, ROOT / "upgrade-build", args.python_base)


if __name__ == "__main__":
    main()
