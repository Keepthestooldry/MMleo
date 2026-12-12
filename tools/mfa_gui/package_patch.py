"""Install the built GPL device-list adaptation into the isolated verification package."""

from datetime import datetime, timezone, timedelta
import difflib
import hashlib
import json
from pathlib import Path
import shutil
import zipfile

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "debug/mfa_gui_source/v2.16.4"
CORE = SOURCE / "MFAAvalonia/bin/Release/net10.0/win-x64/MFAAvalonia.Core.dll"
COMMIT = "edfb87ac7a049a50b7921658cc206265c8b9e4e5"
ARCHIVE_SHA256 = "4451efe9bd99c836c683354c6d3f9dbf5ddb25cc2e18f3b7c117730222452746"


def apply_patch(package):
    package = Path(package).resolve()
    if package != ROOT / "upgrade-build":
        raise ValueError("Only the isolated full verification package is supported")
    if not CORE.is_file():
        raise ValueError("Build the pinned MFA GUI patch first: tools/mfa_gui/build_patched_mfa.ps1")
    archive = Path("D:/插件/MFAAvalonia/MFAAvalonia-v2.16.4-source.zip")
    if hashlib.sha256(archive.read_bytes()).hexdigest() != ARCHIVE_SHA256:
        raise ValueError("Official source archive checksum changed")
    patch_dir = package / "source-patches/MFAAvalonia-v2.16.4"
    patch_dir.mkdir(parents=True, exist_ok=True)
    patch = []
    files = ["MFAAvalonia/Configuration/ConfigurationKeys.cs",
             "MFAAvalonia/Helper/MmleoLdPlayerDevices.cs",
             "MFAAvalonia/ViewModels/Pages/TaskQueueViewModel.cs",
             "MFAAvalonia/Helper/Converters/DeviceDisplayConverter.cs"]
    with zipfile.ZipFile(archive) as source_zip:
        for relative in files:
            name = f"MFAAvalonia-{COMMIT}/{relative}"
            before = source_zip.read(name).decode("utf-8-sig").splitlines(keepends=True) if name in source_zip.namelist() else []
            after = (SOURCE / relative).read_text(encoding="utf-8").splitlines(keepends=True)
            patch.extend(difflib.unified_diff(before, after, fromfile="a/" + relative, tofile="b/" + relative))
    (patch_dir / "mmleo-ldplayer.patch").write_text("".join(patch), encoding="utf-8")
    shutil.copy2(SOURCE / "LICENSE", patch_dir / "LICENSE")
    (patch_dir / "README.txt").write_text(
        f"MFAAvalonia official v2.16.4 + local LDPlayer device-discovery adaptation.\n"
        f"GPL-3.0; original license and reproducible source patch are included.\n"
        f"Official source commit: {COMMIT}\n"
        f"https://github.com/MaaXYZ/MFAAvalonia/tree/{COMMIT}\n"
        f"Source archive SHA256: {ARCHIVE_SHA256}\n"
        "Build from the MMleo-dev workspace with tools/mfa_gui/build_patched_mfa.ps1.\n"
        "The adaptation normalizes actual VM-owned endpoints and device identities, not only names.\n",
        encoding="utf-8")
    shutil.copy2(CORE, package / "libs/MFAAvalonia.Core.dll")
    marker = package / "verification-package.json"
    if marker.exists():
        manifest = json.loads(marker.read_text(encoding="utf-8"))
        manifest["gui_local_patch"] = dict(name="ldplayer-discovery-1", source_commit=COMMIT,
            source_archive_sha256=ARCHIVE_SHA256,
            core_sha256=hashlib.sha256(CORE.read_bytes()).hexdigest(),
            source_patch_sha256=hashlib.sha256((patch_dir / "mmleo-ldplayer.patch").read_bytes()).hexdigest(),
            source_patch="source-patches/MFAAvalonia-v2.16.4/mmleo-ldplayer.patch")
        manifest["snapshot_updated_at"] = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
        marker.write_text(json.dumps(manifest, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")


if __name__ == "__main__":
    apply_patch(ROOT / "upgrade-build")
