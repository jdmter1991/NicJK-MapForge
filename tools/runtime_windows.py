"""Assemble the offline Windows interpreter from pinned PSF and PyPI downloads."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import urllib.request
from zipfile import ZipFile

DIST = "python-3.14.11-embed-amd64.zip"
PSF = "https://www.python.org/ftp/python/3.14.11/" + DIST
ARTIFACTS = {
    DIST: "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964",
    "numpy-2.6.0-cp314-cp314-win_amd64.whl":
        "5b527e3b2b601d6c9cd38ff18bdc06c8a78f22d79f2c691044d0e21302c57774",
    "pillow-13.0.0-cp314-cp314-win_amd64.whl":
        "f7cbb7a64e7ec664775195e4f81923bc8a93d9451b963f844e59118f63147a7a",
}


def fetch(cache: Path, filename: str) -> Path:
    """Download only for a source build. No installer or runtime network access."""
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / filename
    if not target.is_file():
        url = PSF
        if filename != DIST:
            project, version, *_ = filename.split("-")
            with urllib.request.urlopen(f"https://pypi.org/pypi/{project}/{version}/json", timeout=60) as res:
                info = json.load(res)
            wheel = next(item for item in info["urls"] if item["filename"] == filename)
            url = wheel["url"]
            if not url.startswith("https://files.pythonhosted.org/") or wheel["digests"]["sha256"] != ARTIFACTS[filename]:
                raise ValueError(f"Unexpected wheel metadata for {filename}")
        with urllib.request.urlopen(url, timeout=180) as res:
            data = res.read()
        if hashlib.sha256(data).hexdigest() != ARTIFACTS[filename]:
            raise ValueError(f"Checksum mismatch for {filename}")
        target.write_bytes(data)
    if hashlib.sha256(target.read_bytes()).hexdigest() != ARTIFACTS[filename]:
        raise ValueError(f"Checksum mismatch in build cache for {filename}")
    return target


def bundle(folder: Path, cache: Path) -> None:
    py = folder / "runtime"
    py.mkdir()
    packages = py / "Lib/site-packages"
    packages.mkdir(parents=True)
    for filename in ARTIFACTS:
        out = py if filename == DIST else packages
        with ZipFile(fetch(cache, filename)) as z:
            for info in z.infolist():
                path = out / info.filename
                if not path.resolve().is_relative_to(out.resolve()) or ".data/" in info.filename:
                    raise ValueError(f"Unexpected embedded path {info.filename}")
                if info.is_dir():
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as inp, path.open("xb") as f:
                    shutil.copyfileobj(inp, f)
    (py / "python314._pth").write_text(
        "python314.zip\n.\nLib/site-packages\n..\nimport site\n", encoding="ascii"
    )
