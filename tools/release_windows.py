"""Build the portable Windows release from staged or committed source."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

from runtime_windows import bundle

BASE = Path(__file__).resolve().parents[1]
NAME = "MapForge"
PROJECT = BASE / "desktop" / (NAME + ".csproj")
INCLUDE = {"mapforge", "vendor", "recipes", "ui", "wowexport_scripts", "docs", "config.json",
           "MapForge.bat", "README.md", "CREDITS.md", "LICENSE", "THIRD_PARTY.md"}


def tracked():
    names = subprocess.check_output(["git", "ls-files", "-z"], cwd=BASE).decode("utf-8").split("\0")
    for filename in names:
        if not filename or filename.split("/")[0] not in INCLUDE:
            continue
        src = BASE / filename
        if not src.is_file() or src.resolve() != src or src.name == "config.local.json":
            raise ValueError(f"Unexpected packaging input {filename}")
        if src.suffix.lower() in {".pk3", ".gla", ".glm", ".wav", ".ban", ".bnm", ".pak", ".zip", ".pdb"}:
            raise ValueError(f"Local asset in release list {filename}")
        yield src


def notice_files(target):
    spec = json.loads((BASE / "desktop/obj/project.assets.json").read_text(encoding="utf-8-sig"))
    packages = Path(next(iter(spec["packageFolders"])))
    ids = ("Microsoft.Web.WebView2", "Microsoft.NETCore.App.Runtime.win-x64",
           "Microsoft.WindowsDesktop.App.Runtime.win-x64")
    for name in ids:
        matches = [p for p in spec["libraries"] if p.lower().startswith(name.lower() + "/")]
        if not matches:
            matches = [
                name + "/" + item["version"].strip("[]").split(",")[0].strip()
                for fw in spec["project"]["frameworks"].values()
                for item in fw.get("downloadDependencies", []) if item["name"].lower() == name.lower()
            ]
        if not matches:
            raise ValueError("No version from NuGet for " + name)
        folder = packages / matches[0].lower()
        chosen = [f for f in folder.iterdir() if f.name.lower() in
                  {"license.txt", "notice.txt", "third-party-notices.txt", "license"}]
        if not any(f.stem.lower() == "license" for f in chosen):
            raise FileNotFoundError(f"Missing license for {name}")
        for src in chosen:
            shutil.copyfile(src, target / (name + "-" + src.name))


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build(out: Path, cache: Path, local: Path | None):
    out.mkdir(parents=True, exist_ok=True)
    label = NAME + "-windows-x64"
    domain = out / label
    if domain.exists() or (out / (label + ".zip")).exists():
        raise FileExistsError("Use a new empty release output directory")
    subprocess.run(["pwsh", "-NoProfile", "-File", str(PROJECT.parent / "Icon.ps1")],
                   cwd=PROJECT.parent, check=True)
    cmd = ["dotnet", "publish", str(PROJECT), "-c", "Release", "-r", "win-x64",
           "--self-contained", "true", "-m:1", "-p:UseSharedCompilation=false"]
    if local:
        cmd.extend(["--source", str(local), "-p:NuGetAudit=false"])
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        subprocess.run(cmd + ["-o", tmp], cwd=BASE, check=True)
        domain.mkdir()
        shutil.copyfile(Path(tmp) / (NAME + ".exe"), domain / (NAME + ".exe"))
    for src in tracked():
        target = domain / src.relative_to(BASE)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
    licenses = domain / "licenses"
    licenses.mkdir()
    notice_files(licenses)
    bundle(domain, cache)
    files = sorted(p for p in domain.rglob("*") if p.is_file())
    content = {p.relative_to(domain).as_posix(): digest(p) for p in files}
    sums = domain / "SHA256SUMS.txt"
    sums.write_text("".join(v + "  " + k + "\n" for k, v in content.items()), encoding="utf-8")
    archive = out / (label + ".zip")
    with ZipFile(archive, "x", ZIP_DEFLATED, compresslevel=5) as z:
        for p in [*files, sums]:
            z.write(p, p.relative_to(domain))
    with ZipFile(archive, "r") as z:
        if len(z.namelist()) != len(files) + 1 or z.testzip():
            raise ValueError("Archive verification failed")
    checksum = digest(archive)
    out.joinpath(archive.name + ".sha256").write_text(checksum + "  " + archive.name + "\n", encoding="ascii")
    print(archive.name, len(files) + 1, "files", archive.stat().st_size, "bytes", checksum)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=BASE / "artifacts")
    parser.add_argument("--cache", type=Path, default=BASE / "build/downloads")
    parser.add_argument("--nuget", type=Path, help="Local NuGet package directory for an offline build")
    cli = parser.parse_args()
    build(cli.out.resolve(), cli.cache.resolve(), cli.nuget.resolve() if cli.nuget else None)
