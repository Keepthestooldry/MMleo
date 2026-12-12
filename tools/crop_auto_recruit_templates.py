"""从用户提供的原图裁剪海选模板；只处理图片，不连接游戏。"""

import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
# 坐标基于原图归一化后的1280×720画面；不截入账号余额和角色卡面。
CROPS = {
    "home_entry": (1, (951, 568, 1064, 689)),
    "menu_panel": (12, (605, 239, 695, 328)),
    "menu_scout": (12, (945, 632, 1054, 683)),
    "lobby": (2, (945, 36, 1073, 70)),
    "banner": (2, (49, 552, 177, 592)),
    "banner_selected": (3, (48, 358, 178, 400)),
    "pool_title": (3, (787, 186, 1056, 263)),
    "pool_ticket": (3, (535, 37, 569, 64)),
    "result_ticket": (6, (849, 37, 886, 65)),
    "pull1": (3, (695, 545, 874, 678)),
    "pull10": (3, (887, 545, 1066, 678)),
    "pull100": (3, (1079, 545, 1258, 678)),
    "confirm_title": (4, (573, 94, 708, 130)),
    "confirm_ok": (4, (655, 533, 838, 605)),
    "cancel": (4, (440, 533, 625, 605)),
    "touch": (5, (307, 327, 969, 394)),
    "skip": (8, (1100, 23, 1248, 61)),
    "result_title": (6, (10, 37, 112, 76)),
    "result_ok": (6, (1043, 613, 1256, 678)),
    "repeat": (6, (787, 611, 1007, 681)),
}


def crop(directory):
    output = ROOT / "assets/resource/base/image/AutoRecruit"
    output.mkdir(parents=True, exist_ok=True)
    manifest = {"reference_size": [1280, 720], "source": "user screenshots", "crops": {}}
    for name, (index, box) in CROPS.items():
        source = directory / f"image{index}.png"
        with Image.open(source) as original:
            frame = original.convert("RGB").resize((1280, 720), Image.Resampling.LANCZOS)
            template = frame.crop(box)
        if name == "repeat":
            # MAA标准green_mask：屏蔽次数文字，只匹配原按钮边框和纹理。
            # 1/10/100档位仍必须再由OCR严格校验，不能只凭通用绿色按钮点击。
            ImageDraw.Draw(template).rectangle((43, 5, 183, 62), fill=(0, 255, 0))
        target = output / f"{name}.png"
        template.save(target)
        manifest["crops"][name] = {
            "source": source.name, "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "box": list(box), "image": f"AutoRecruit/{name}.png",
            "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
            "green_mask": name == "repeat",
        }
    target = ROOT / "assets/resource/base/data/auto_recruit/crops.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
    print(f"Cropped {len(CROPS)} templates into {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("screenshots", type=Path)
    crop(parser.parse_args().screenshots)
