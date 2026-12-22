"""Offline startup diagnostics without changing application settings or data."""
import argparse
import hashlib
import importlib.metadata
import json
import platform
import subprocess
import sys

from midway.engine.recipes import default_recipe_graph, recipe_coverage
from sync_data import CAT, read


def report(desktop=False, ocr=False):
    result = {"version": "0.9-dev", "python": platform.python_version(), "platform": platform.system(),
              "platform_release": platform.release(), "checks": {}, "ready": True}
    try:
        data = read()
        graph = default_recipe_graph()
        items = {name for hero in data["heroes"].values() for source in hero.values() for name in source.get("items", {})}
        result["checks"]["snapshot"] = {"heroes": len(CAT), "id": hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]}
        result["checks"]["recipes"] = {"id": graph.fingerprint, **recipe_coverage(graph, items)}
    except (OSError, ValueError, KeyError) as error:
        result["checks"]["data_error"] = str(error)
        result["ready"] = False
    if desktop or ocr:
        packages = ["PySide6-Essentials", "av"]
        if sys.platform == "win32":
            packages += ["winrt-runtime", "winrt-Windows.Graphics.Capture", "winrt-Windows.Graphics.DirectX.Direct3D11.Interop"]
        versions = {}
        for package in packages:
            try:
                versions[package] = importlib.metadata.version(package)
            except importlib.metadata.PackageNotFoundError:
                versions[package] = None
                result["ready"] = False
        result["checks"]["desktop_dependencies"] = versions
    if ocr:
        try:
            check = subprocess.run([sys.executable, "-B", "-m", "midway.vision.ocr_live_check"],
                                   capture_output=True, timeout=45, check=True)
            result["checks"]["ocr_synthetic"] = json.loads(check.stdout.decode("utf8"))
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            result["checks"]["ocr_error"] = str(error)
            result["ready"] = False
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Midway Advisor 离线诊断")
    parser.add_argument("--desktop", action="store_true")
    parser.add_argument("--ocr", action="store_true", help="实际调用本机 OCR 识别临时合成画面")
    args = parser.parse_args(argv)
    status = report(args.desktop, args.ocr)
    print(json.dumps(status, indent=2))
    return 0 if status["ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
