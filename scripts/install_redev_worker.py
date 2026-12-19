"""Install the reviewed HEAD as a user-only macOS LaunchAgent. No keys in the plist."""
import argparse
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
from uuid import UUID

LABEL = "com.realtysignal.redev-geometry"
REPO = Path(__file__).resolve().parents[1]
FILES = ["__init__.py", "config.py", "db.py", "district_geometry.py", "jsonx.py", "web/sudo_gu.geojson"]
FILES += ["ingest/" + module + ".py" for module in (
    "__init__", "building", "transaction_source", "redev_location", "redev_roads", "redev_addresses",
    "redev_parcels", "redev_geometry", "redev_evidence", "redev_sync", "redev_worker")]


def install(args):
    os.umask(0o077)
    library = Path.home() / "Library"
    root = library / "Application Support" / "SignalAPT" / "redev"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    domain = f"gui/{os.getuid()}"
    plist = library / "LaunchAgents" / (LABEL + ".plist")
    plist.parent.mkdir(parents=True, exist_ok=True)
    if not (REPO / ".env").is_file():
        raise SystemExit("Missing local .env")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip()
    # Pin the worker to a clean snapshot. Branch changes cannot run new code on a timer.
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp) / "worker"
        for name in FILES:
            target = stage / "realty_signal" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(subprocess.check_output(
                ["git", "show", f"{commit}:src/realty_signal/{name}"], cwd=REPO))
        shutil.copyfile(args.railway, stage / "railway")
        (stage / "railway").chmod(0o700)
        python = [sys.executable, "-E", "-B", "-S", "-m", "realty_signal.ingest.redev_worker"]
        subprocess.run([*python, "--help"], cwd=stage, check=True, stdout=subprocess.DEVNULL)
        subprocess.run([stage / "railway", "--version"], check=True, stdout=subprocess.DEVNULL)
        worker = root / commit
        if not worker.exists():
            stage.rename(worker)
    command = [*python, "--railway", str(worker / "railway"), "--project", str(args.project),
               "--environment", str(args.environment), "--service", str(args.service),
               "--env-file", str(REPO / ".env"), "--status-file", str(root / "last-run.json")]
    spec = {"Label": LABEL, "ProgramArguments": command, "WorkingDirectory": str(worker),
            "RunAtLoad": True, "StartInterval": 6 * 3600, "ProcessType": "Background"}
    tmp_plist = plist.with_suffix(".tmp")
    tmp_plist.write_bytes(plistlib.dumps(spec))
    tmp_plist.replace(plist)
    subprocess.run(["launchctl", "bootout", domain + "/" + LABEL], stderr=subprocess.DEVNULL)
    subprocess.run(["launchctl", "bootstrap", domain, plist], check=True)
    print(LABEL, commit, "interval", spec["StartInterval"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--railway", required=True, type=Path)
    for field in ("project", "environment", "service"):
        parser.add_argument("--" + field, required=True, type=UUID)
    install(parser.parse_args())
