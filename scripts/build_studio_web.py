"""Build GitHub Pages from the same Studio HTML, CSS, JS and Python sources."""
import argparse
import hashlib
import json
import shutil
import subprocess
import tomllib
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from evalcore.config import ASSETS_DIR
from evalcore.studio import studio_script

ROOT = Path(__file__).resolve().parents[1]
PYODIDE = "0.29.4"
CDN = f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE}/full/"
CORE = {
    "pyodide-lock.json": "14d2c2dba101277999e17135e653d8f15389ad1437f53eae213bf0c3cdff723d",
    "pyodide.js": "7be9e63eddf6bd8786a5ab71c8689c35731d187e3415fe58d7cb95423b50421a",
    "pyodide.asm.js": "fe75e97ef2c7a10c41f23b96344c553c7c1c62821bb206080dbb24941c06d5f3",
    "pyodide.asm.wasm": "10090fe41e019ae669d512e1f747021a8db2aaab0f6dd6f85fa9368c55d681e3",
    "python_stdlib.zip": "92cb24faa546818f3ef4050fd5bd2b6487bd2042efed2113af141d035f30efb4",
}
PACKAGES = ("pydantic", "pyyaml", "ssl", "hashlib", "sqlite3", "scipy")


def retrieve(directory, url, name, checksum):
    target = directory / name
    if not target.exists():
        subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location", "--retry", "3",
                        "--output", str(target), url], check=True)
    if hashlib.sha256(target.read_bytes()).hexdigest() != checksum:
        raise ValueError(f"Runtime checksum mismatch: {name}")


def runtime(directory):
    directory.mkdir(parents=True, exist_ok=True)
    retrieve(directory, CDN + "pyodide-lock.json", "pyodide-lock.json", CORE["pyodide-lock.json"])
    packages = json.loads((directory / "pyodide-lock.json").read_text())["packages"]
    files = dict(CORE)
    def add(name):
        package = packages[name.lower().replace("_", "-")]
        if package["file_name"] in files:
            return
        files[package["file_name"]] = package["sha256"]
        for dependency in package["depends"]:
            add(dependency)
    for name in PACKAGES:
        add(name)
    jobs = [(CDN + name, name, checksum) for name, checksum in files.items()]
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    dotenv = next(p for p in lock["package"] if p["name"] == "python-dotenv")
    wheel = next(w for w in dotenv["wheels"] if w["url"].endswith("-py3-none-any.whl"))
    jobs.append((wheel["url"], wheel["url"].rsplit("/", 1)[-1], wheel["hash"].removeprefix("sha256:")))
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda args: retrieve(directory, *args), jobs))
    return wheel["url"].rsplit("/", 1)[-1]


def build(destination, revision):
    destination.mkdir(parents=True, exist_ok=True)
    dotenv = runtime(destination / "pyodide")
    retrieve(destination / "pyodide",
             f"https://raw.githubusercontent.com/pyodide/pyodide/{PYODIDE}/LICENSE",
             "LICENSE-PYODIDE", "1f256ecad192880510e84ad60474eab7589218784b9a50bc7ceee34c2b91f1d5")
    html = (ASSETS_DIR / "studio.html").read_text().replace("STUDIO_TOKEN", "browser")
    html = html.replace('<script defer src="/studio.js"></script>',
                        '<script defer src="/studio-web.js"></script>\n    <script defer src="/studio.js"></script>')
    html = html.replace('<title>', '''<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-src blob:; base-uri 'none'; form-action 'none'; object-src 'none'" />
    <title>''')
    html = html.replace('<main class="wrap" id="app"></main>',
                        '<main class="wrap" id="app"><p role="status">Studio hazırlanıyor…</p></main>')
    html = html.replace("Yerel çalışma alanı", "Tarayıcı çalışma alanı")
    (destination / "index.html").write_text(html)
    (destination / "studio.js").write_text(studio_script())
    for name in ("studio.css", "studio-web.js"):
        shutil.copyfile(ASSETS_DIR / name, destination / name)
    worker = (ASSETS_DIR / "studio-web-worker.js").read_text().replace("DOTENV_WHEEL", dotenv)
    (destination / "studio-web-worker.js").write_text(worker)
    for name in ("LICENSE", "LICENSE-STUDIO"):
        shutil.copyfile(ROOT / name, destination / name)
    (destination / ".nojekyll").touch()
    (destination / "source-revision.txt").write_text(revision + "\n")
    source = ROOT / "src"
    with zipfile.ZipFile(destination / "engine.zip", "w", zipfile.ZIP_DEFLATED) as bundle:
        for file in sorted((source / "evalcore").rglob("*")):
            if file.is_file() and file.suffix in {".py", ".js", ".html", ".css", ".json", ".yaml"}:
                bundle.write(file, file.relative_to(source))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    build(args.destination, args.revision)
