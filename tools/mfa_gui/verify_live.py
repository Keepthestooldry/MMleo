"""Read-only device enumeration and the compiled MFA normalization probe; no GUI/input."""

import json
import argparse
from pathlib import Path
import subprocess

from maa.library import Library
from maa.toolkit import Toolkit

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "upgrade-build"
OUT = ROOT / "debug/mfa_gui_validation"
OUT.mkdir(parents=True, exist_ok=True)
Library.open(PACKAGE / "runtimes/win-x64/native")
devices = Toolkit.find_adb_devices()
data = [dict(name=d.name, adb_path=str(d.adb_path), address=d.address,
             screencap_methods=d.screencap_methods, input_methods=d.input_methods,
             config=d.config) for d in devices]
# MFA also restores manually saved connection records, which Toolkit may omit.
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--saved-config", type=Path, default=PACKAGE / "config/instances/default.json")
saved_path = parser.parse_args().saved_config
saved = json.loads(saved_path.read_text(encoding="utf-8-sig")).get("AdbDevice", {})
if saved.get("AdbSerial"):
    config = saved.get("Config", "{}")
    if isinstance(config, str):
        config = json.loads(config)
    record = dict(name=saved["Name"], adb_path=saved["AdbPath"], address=saved["AdbSerial"],
                  screencap_methods=saved["ScreencapMethods"], input_methods=saved["InputMethods"], config=config)
    if record not in data:
        data.append(record)
source = OUT / "devices_before.json"
source.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
subprocess.run(["D:/Dependencies/dotnet/runtime/10.0.404/dotnet.exe",
                str(ROOT / "debug/mfa_gui_probe/DeviceProbe.dll"), str(PACKAGE),
                "--live", str(source), str(OUT / "devices_after.json")], check=True)
