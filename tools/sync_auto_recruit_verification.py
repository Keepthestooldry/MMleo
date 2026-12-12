"""增量同步海选图像识别验证包；运行前必须确认验证程序已退出。"""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "upgrade-build"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")


def preserved_hashes():
    paths = [p for name in ("config", "local") for p in (PACKAGE / name).rglob("*") if p.is_file()]
    paths += [PACKAGE / name for name in (
        "libs/MFAAvalonia.Core.dll", "runtimes/win-x64/native/MaaFramework.dll",
        "agent/custom/action/music_player.py", "agent/custom/action/music_capture.py",
        "agent/custom/action/music_points.py", "agent/music_capture_worker.py",
        "launch_verification.py", "启动完整验证版.cmd", "mfa_config.py", "resource/base/image/菜单icon.png")]
    return {p.relative_to(PACKAGE).as_posix(): sha256(p) for p in paths}


def sync():
    if not (PACKAGE / "verification-package.json").is_file():
        raise ValueError("必须在已有完整验证包上增量同步")
    source_interface = json.loads((ROOT / "assets/interface.json").read_text(encoding="utf-8"))
    interface = json.loads((PACKAGE / "interface.json").read_text(encoding="utf-8"))
    assert [t["entry"] for t in source_interface["task"]] == [t["entry"] for t in interface["task"]]
    assert interface["option"] == source_interface["option"], "界面配置有变化，应先核对完整包迁移"
    timestamp = datetime.now(timezone(timedelta(hours=8)))
    backup = ROOT / "local/verification_backups" / ("auto_recruit_vision_" + timestamp.strftime("%Y%m%d_%H%M%S"))
    backup.mkdir(parents=True, exist_ok=False)
    (backup / ".gitignore").write_text("*\n", encoding="utf-8")
    before = preserved_hashes()
    payload = {
        "agent/custom/action/auto_recruit.py": ROOT / "agent/custom/action/auto_recruit.py",
        "agent/custom/action/auto_recruit_vision.py": ROOT / "agent/custom/action/auto_recruit_vision.py",
        "resource/base/pipeline/AutoRecruit.json": ROOT / "assets/resource/base/pipeline/AutoRecruit.json",
        "resource/base/data/auto_recruit/crops.json": ROOT / "assets/resource/base/data/auto_recruit/crops.json",
        "docs/zh_cn/自动海选招募.md": ROOT / "docs/zh_cn/自动海选招募.md",
    }
    crops = json.loads(payload["resource/base/data/auto_recruit/crops.json"].read_text(encoding="utf-8"))
    for crop in crops["crops"].values():
        relative = "resource/base/image/" + crop["image"]
        source = ROOT / "assets" / relative
        assert sha256(source) == crop["sha256"], relative
        payload[relative] = source
    existing = {}
    for relative in [*payload, "interface.json", "verification-package.json", "开始验证.txt"]:
        path = PACKAGE / relative
        assert path.resolve().is_relative_to(PACKAGE.resolve())
        existing[relative] = path.is_file()
        if path.is_file():
            destination = backup / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
    for name in ("config", "local"):
        shutil.copytree(PACKAGE / name, backup / name)
    write_json(backup / "before.json", {"existing_files": existing, "preserved_sha256": before})
    for relative, source in payload.items():
        target = PACKAGE / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        assert sha256(target) == sha256(source), relative
    title = "MMleo 完整验证版 · 海选图像识别"
    if interface.get("custom_title") != title:
        interface["custom_title"] = title
        write_json(PACKAGE / "interface.json", interface)
    notes_path = PACKAGE / "开始验证.txt"
    old_route = "可从主页、招募页、海选页、结果页、海选确认框、TOUCH SCREEN或SKIP启动。"
    menu_route = "可从主页、带云朵菜单按钮的页面、已打开的菜单、招募页、海选页、结果页、海选确认框、TOUCH SCREEN或SKIP启动。"
    notes = notes_path.read_text(encoding="utf-8-sig") if notes_path.is_file() else (
        "海选图像识别测试版（保留全部16项任务）\n"
        "双击“启动完整验证版.cmd”，选择设备和官服/B服，连接后手动开始。\n"
        "先只勾选“自动海选招募”，设置单抽、指定1轮，再分别测试10连和100连。\n"
        "图片定位优先，文字核验/兜底；每个主要阶段默认30秒超时。\n"
        "保留已有任务/设备配置、雷电识别和打歌设置；程序不会自动开始任务。\n"
        "这次是开发分支验证包，不是正式发布；不同设备效果需实测。\n")
    if old_route in notes:
        notes = notes.replace(old_route, menu_route, 1)
    elif menu_route not in notes:
        notes = notes.rstrip() + "\n\n" + menu_route + "\n"
    notes_path.write_text(notes, encoding="utf-8-sig")
    manifest = json.loads((PACKAGE / "verification-package.json").read_text(encoding="utf-8"))
    manifest.update(
        snapshot_updated_at=timestamp.isoformat(timespec="seconds"), restart_required=True,
        agent_sha256=sha256(PACKAGE / "agent/custom/action/auto_recruit.py"),
        auto_recruit_vision_sha256=sha256(PACKAGE / "agent/custom/action/auto_recruit_vision.py"),
        packaged_interface_sha256=sha256(PACKAGE / "interface.json"),
        auto_recruit_image_test={
            "recognition": "template-first-ocr-assisted", "templates": len(crops["crops"]),
            "payload_sha256": {relative: sha256(PACKAGE / relative) for relative in payload},
            "backup": str(backup), "validation": "pending", "live_game_inputs_sent": 0,
        })
    manifest.setdefault("documentation_sha256", {})["自动海选招募.md"] = sha256(PACKAGE / "docs/zh_cn/自动海选招募.md")
    input_comparison = manifest.get("music_input_comparison", {}).get("payload_sha256", {})
    if "开始验证.txt" in input_comparison:
        input_comparison["开始验证.txt"] = sha256(notes_path)
    write_json(PACKAGE / "verification-package.json", manifest)
    assert preserved_hashes() == before, "已有设备/任务/打歌配置或运行组件被修改"
    report = {"backup": str(backup), "payload_files": len(payload), "templates": len(crops["crops"]),
              "configuration_preserved": True, "preserved_sha256": before,
              "payload_sha256": manifest["auto_recruit_image_test"]["payload_sha256"]}
    write_json(ROOT / "debug/auto_recruit_package_sync/installed.json", report)
    print(json.dumps({k: v for k, v in report.items() if not k.endswith("sha256")}, ensure_ascii=False))


if __name__ == "__main__":
    sync()
