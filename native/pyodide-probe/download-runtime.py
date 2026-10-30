#!/usr/bin/env python3
"""Download the pinned Pyodide core and the science-package dependency closure."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess


VERSION = "314.0.7"
BASE_URL = f"https://cdn.jsdelivr.net/pyodide/v{VERSION}/full/"
ROOT_PACKAGES = ("numpy", "pandas", "matplotlib")
CORE_FILES = (
    "pyodide.mjs",
    "pyodide.asm.mjs",
    "pyodide.asm.wasm",
    "python_stdlib.zip",
)
REPO_ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=BASE_URL)
    parser.add_argument(
        "--output", type=Path,
        default=REPO_ROOT / "tmp/nautilus-pyodide-probe/runtime",
    )
    parser.add_argument(
        "--manifest", type=Path,
        default=Path(__file__).with_name("runtime-manifest.json"),
    )
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)

    def download(filename, expected_hash=None):
        target = args.output / filename
        cached = target.exists()
        data = target.read_bytes() if cached else None
        if data is None or (
            expected_hash and hashlib.sha256(data).hexdigest() != expected_hash
        ):
            data = subprocess.check_output([
                "curl", "--fail", "--location", "--silent", "--show-error",
                "--connect-timeout", "10", "--max-time", "120",
                args.base_url.rstrip("/") + "/" + filename,
            ])
            actual_hash = hashlib.sha256(data).hexdigest()
            if expected_hash and actual_hash != expected_hash:
                raise ValueError(f"SHA256 mismatch: {filename}")
            target.write_bytes(data)
            cached = False
        record = {
            "file": filename,
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "integrity": "official-lock-sha256" if expected_hash else "recorded-sha256",
        }
        print(f"{'cached' if cached else 'downloaded'} {filename}: {len(data):,} bytes", flush=True)
        return data, record

    lock_bytes, lock_record = download("pyodide-lock.json")
    lock = json.loads(lock_bytes)
    packages = lock["packages"]
    required = set()

    def include(name):
        if name in required:
            return
        required.add(name)
        for dependency in packages[name]["depends"]:
            include(dependency)

    for name in ROOT_PACKAGES:
        include(name)

    files = [lock_record]
    for filename in CORE_FILES:
        _, record = download(filename)
        files.append(record)
    for name in sorted(required):
        package = packages[name]
        _, record = download(package["file_name"], package["sha256"])
        record.update({
            "package": name,
            "version": package["version"],
            "depends": package["depends"],
        })
        files.append(record)

    manifest = {
        "pyodide_version": VERSION,
        "base_url": args.base_url.rstrip("/") + "/",
        "python_environment": lock["info"],
        "entry_point": "pyodide.mjs",
        "root_packages": list(ROOT_PACKAGES),
        "total_bytes": sum(record["bytes"] for record in files),
        "files": files,
    }
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    args.manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Complete: {len(files)} files, {manifest['total_bytes']:,} bytes")
    print(f"Manifest: {args.manifest}")


if __name__ == "__main__":
    main()
