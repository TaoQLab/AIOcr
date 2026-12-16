"""Windows build driver. All output stays in the checkout. Does not publish."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]



def run(*args):
    print(">", *args, flush=True)
    subprocess.run([sys.executable, "-B", "-u", *args], check=True, cwd=ROOT)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--offline", action="store_true", help="Only use locally cached, hash-checked archives")
    p.add_argument("--test", action="store_true", help="Run isolated installer, tray and desktop integration tests")
    p.add_argument("--quicker-test", action="store_true", help="Check the portable bundle with Quicker 1.x")
    args = p.parse_args()
    if os.name != "nt" or sys.version_info < (3, 13) or sys.maxsize <= 2**32:
        p.error("Use Windows x64 with 64-bit CPython 3.13")
    if not __debug__ or os.environ.get("PYTHONOPTIMIZE"):
        p.error("The build requires assertions")
    app = "standalone"
    flags = ["--offline"] if args.offline else []
    if args.test:
        flags += ["--check-chat"]
    run(app + "/runtime_build.py", *flags)
    run(app + "/build_app.py", "--release")
    if args.test:
        run(app + "/setup/verify_package.py")
        subprocess.run([sys.executable, "-B", "-c",
                        "import runtime_build; runtime_build.verify_ocr_dependencies()"],
                       cwd=ROOT / app, check=True)
        for check in ["setup/verify.py", "verify_tray.py", "verify_release.py", "verify_standalone.py"]:
            run(app + "/" + check)
    run("scripts/package.py")
    if args.quicker_test:
        run("scripts/verify_quicker.py")
    print("Two archives and SHA256SUMS.txt are in dist/. Nothing was uploaded.")


if __name__ == "__main__":
    main()
