"""Build the private Windows sensor-node handoff from this checkout."""
import argparse
from pathlib import Path
from subprocess import check_output
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
SUPPORT = (
    "Start-FISHUT.cmd", "Start-FISHUT.ps1", "Check-Connection.cmd",
    "check-connection.mjs", "requirements-sensor-node.txt", "READ-ME-FIRST.txt",
)
FILES = (
    "sensor-node.mjs", "backend/scripts/serial_bridge.py", "backend/scripts/mqtt_bridge.py",
    "frontend/index.html", "frontend/package.json", "frontend/package-lock.json",
    "frontend/vite.config.ts", "frontend/tsconfig.json", "frontend/tsconfig.app.json",
    "frontend/tsconfig.node.json", "ml/camera_stream.py", "ml/track_fish.py", "ml/overhead.py",
    "ml/top_appearance.py", "ml/top_calibration.py", "ml/vision.py", "ml/assets/top_appearance.npz",
    "data/camera_check/relay.json", "data/camera_check/relay.pem", "ml/models/top_background.npz",
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default="FISHUT-Owner-Setup.zip", help="ZIP filename inside the ignored data folder")
    args = parser.parse_args()
    if Path(args.name).name != args.name or not args.name.lower().endswith(".zip"):
        parser.error("--name must be a ZIP filename without a directory")
    output = ROOT / "data" / args.name
    if output.exists():
        parser.error(f"{output.name} already exists. Choose another --name.")

    frontend = check_output(["git", "ls-files", "-z", "frontend/src", "frontend/public"], cwd=ROOT)
    files = [*FILES, *frontend.decode().rstrip("\0").split("\0")]
    appearance = "ml/models/top_appearance.npz"
    if (ROOT / appearance).is_file():
        files.append(appearance)
    entries = {name: ROOT / name for name in files}
    entries.update({name: ROOT / "setup" / "windows" / name for name in SUPPORT})
    missing = [name for name, source in entries.items() if not source.is_file()]
    if missing:
        parser.error("Missing setup files: " + ", ".join(missing))

    with NamedTemporaryFile(dir=output.parent, delete=False) as temp:
        temporary = Path(temp.name)
    try:
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as archive:
            for name, source in entries.items():
                target = f"FISHUT-Owner-Setup/{name}"
                if name.endswith(".cmd"):
                    data = source.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
                    archive.writestr(target, data)
                else:
                    archive.write(source, target)
        temporary.rename(output)
    finally:
        temporary.unlink(missing_ok=True)

    print(f"Private setup ZIP created: {output}")


if __name__ == "__main__":
    main()
