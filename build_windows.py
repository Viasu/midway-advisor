"""Build an independent Windows x64 portable directory using PyInstaller."""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def stage_assets(directory):
    profile_path = ROOT / "midway/vision/profiles/zh_cn_1440p/profile.json"
    profile = json.loads(profile_path.read_text(encoding="utf8"))
    target = directory / "profile.json"
    references = directory / "references"
    references.mkdir(parents=True, exist_ok=True)
    for layout in [profile, *profile["layouts"]]:
        if "reference" not in layout:
            continue
        source = (profile_path.parent / layout["reference"]).resolve()
        shutil.copy2(source, references / source.name)
        layout["reference"] = f"references/{source.name}"
    target.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf8")
    return target, references


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    profile, references = stage_assets(output / "staging")
    data = [(ROOT / filename, ".") for filename in ("seed.json", "heroes.json", "index.html", "panel.html")]
    data.append((ROOT / "tests/replays/manual.json", "tests/replays"))
    for suffix in ("*.json", "*.ps1"):
        for source in (ROOT / "midway").rglob(suffix):
            if source.name != "profile.json":
                data.append((source, source.parent.relative_to(ROOT).as_posix()))
    profile_dest = "midway/vision/profiles/zh_cn_1440p"
    data.extend(((profile, profile_dest), (references, profile_dest + "/references")))
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed",
               "--name", "MidwayAdvisor", "--distpath", str(output / "dist"), "--workpath", str(output / "build"),
               "--specpath", str(output), "--paths", str(ROOT), "--hidden-import", "winrt", "--collect-all", "av"]
    for source, destination in data:
        command.extend(("--add-data", f"{source}:{destination}"))
    command.append(str(ROOT / "windows_entry.py"))
    subprocess.run(command, cwd=ROOT, check=True)
    bundle = output / "dist" / "MidwayAdvisor"
    (bundle / "使用说明.txt").write_text(
        "Midway Advisor v0.9-dev · Windows x64 便携版\n\n"
        "请完整解压，双击 MidwayAdvisor.exe 启动桌面程序。\n"
        "内置 Python、Qt、视频解码组件、离线数据和 OCR 模板。\n"
        "使用截图识别时需要 Windows 中文（简体）和英文 OCR 语言组件。\n"
        "本地控制台使用 127.0.0.1 随机端口，默认离线运行。\n"
        "启动日志位于 %LOCALAPPDATA%\\MidwayAdvisor\\startup.log。\n"
        "退出程序可关闭主窗口或使用系统托盘中的退出功能。\n",
        encoding="utf-8-sig",
    )
    print(f"Portable application: {bundle / 'MidwayAdvisor.exe'}", flush=True)


if __name__ == "__main__":
    main()
