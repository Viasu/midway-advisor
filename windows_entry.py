"""Entry point for the portable Windows application."""
import json
import multiprocessing
import os
import sys
import traceback
from pathlib import Path


def verify_package():
    from PySide6.QtGui import QImage
    import av
    import app
    from desktop import DEFAULT_VISION_PROFILE, demo
    from midway.vision.ocr_pipeline import OCRPipeline, load_profile
    from winrt.windows.graphics.capture import GraphicsCaptureSession
    from winrt.windows.graphics.capture.interop import create_for_window
    from winrt.windows.graphics.directx.direct3d11.interop import create_direct3d11_device
    from winrt.windows.graphics.imaging import SoftwareBitmap

    profile = load_profile(DEFAULT_VISION_PROFILE)
    raw = json.loads(DEFAULT_VISION_PROFILE.read_text(encoding="utf-8"))
    sample = QImage(str(DEFAULT_VISION_PROFILE.parent / raw["reference"]))
    pipeline = OCRPipeline(profile)
    result = pipeline.submit(sample, "package-check", 0, single_frame=True)
    values = {item.field: item.value for item in result.pending}
    if result.scene != "shop" or values.get("gold") != 1538 or values.get("hero_locked") != "void-spirit":
        raise RuntimeError(f"Bundled OCR check failed: {result.scene}, {values}")
    first_result, _ = next(demo())
    for filename in ("index.html", "panel.html"):
        if not (app.ROOT / filename).read_bytes():
            raise RuntimeError(f"Missing page: {filename}")
    print(json.dumps({"ready": True, "heroes": len(app.CAT), "layouts": len(profile.layouts),
                      "ocr_scene": result.scene, "ocr_gold": values["gold"],
                      "ocr_hero": values["hero_locked"], "demo_action": first_result["advice"]["action"],
                      "av": av.__version__, "winrt_imports": bool(GraphicsCaptureSession and create_for_window
                          and create_direct3d11_device and SoftwareBitmap)}, ensure_ascii=False), flush=True)


def main():
    log = None
    if getattr(sys, "frozen", False) and sys.stdout is None:
        default = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "MidwayAdvisor" / "startup.log"
        path = Path(os.environ.get("MIDWAY_STARTUP_LOG", str(default)))
        path.parent.mkdir(parents=True, exist_ok=True)
        log = path.open("a", encoding="utf8", buffering=1)
        sys.stdout = sys.stderr = log
    try:
        if "--verify-package" in sys.argv:
            verify_package()
            return 0
        from desktop import main as desktop_main
        return desktop_main()
    except Exception:
        traceback.print_exc()
        return 1
    finally:
        if log is not None:
            log.flush()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
