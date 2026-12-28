import argparse
import hashlib
import json
import re
import shutil
from pathlib import Path

from club_web.offline import PWA_PARAMS
from club_web.rendering import VERSION_FILE

ROOT = Path(__file__).parent
THEME_LAYER = "lux.css"
VERSION_LENGTH = 12
VERSIONED_IMAGE = "themis-alive*.webp"
MODULE_IMPORT = re.compile(r'((?:from\s+|import\()"\./[\w-]+\.js)"')
PRECACHE_SKIP_JS = frozenset(
    {"course.js", "program-editor.js", "format.js", "audio.js", "support.js", "office-actions.js"}
)
PRECACHE_FONTS = frozenset(
    {
        "HSESans-Thin.woff2",
        "HSESans-Regular.woff2",
        "HSESans-SemiBold.woff2",
        "HSESans-Bold.woff2",
        "HSESans-Italic.woff2",
    }
)


def responsive_css(css):
    additions = []
    for match in re.finditer(r"@media\s*\(max-width:\s*(\d+)px\)\s*\{", css):
        depth, end = 1, match.end()
        while depth and end < len(css):
            depth += (css[end] == "{") - (css[end] == "}")
            end += 1
        if not depth:
            additions.append(f"@container club-layout (max-width:{match[1]}px){{" + css[match.end() : end])
    return css + "\n" + "\n".join(additions)


def versioned_files(destination):
    return sorted(
        [*(destination / "assets").glob("*.js"), destination / "assets/site.css", destination / "fonts/fonts.css"]
    )


def compute_version(destination):
    digest = hashlib.sha256()
    for path in [*versioned_files(destination), *sorted((destination / "assets").glob(VERSIONED_IMAGE))]:
        digest.update(path.name.encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:VERSION_LENGTH]


def stamp_assets(destination, version):
    for module in (destination / "assets").glob("*.js"):
        module.write_text(MODULE_IMPORT.sub(rf'\1?v={version}"', module.read_text(encoding="utf-8")), encoding="utf-8")
    (destination / VERSION_FILE).write_text(version, encoding="utf-8")


def built_assets(destination, version):
    files = [
        f"./{path.relative_to(destination).as_posix()}?v={version}"
        for path in versioned_files(destination)
        if path.name not in PRECACHE_SKIP_JS
    ]
    files += [
        "./assets/offline.js",
        *[
            f"./fonts/{path.name}"
            for path in sorted((destination / "fonts").glob("*.woff2"))
            if path.name in PRECACHE_FONTS
        ],
    ]
    return files


def build_public(destination):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    source = ROOT.parent / "public"
    if not source.exists():
        source = Path("/repo/frontend/public")
    if source != destination:
        shutil.copytree(source, destination, dirs_exist_ok=True)
    assets = destination / "assets"
    assets.mkdir(exist_ok=True)
    styles = ROOT / "styles"
    files = [
        styles / "tokens.css",
        styles / "index.css",
        *sorted(
            path
            for path in styles.glob("*.css")
            if path.name not in ("tokens.css", "index.css", THEME_LAYER) and not path.name.startswith(".")
        ),
        styles / THEME_LAYER,
    ]
    (assets / "site.css").write_text(
        "\n".join(responsive_css(path.read_text(encoding="utf-8")) for path in files), encoding="utf-8"
    )
    for browser_file in (ROOT / "browser").glob("*.js"):
        if browser_file.name.startswith(".") or browser_file.name == "service-worker.js":
            continue
        shutil.copyfile(browser_file, assets / browser_file.name)
    version = compute_version(destination)
    stamp_assets(destination, version)
    worker = (ROOT / "browser/service-worker.js").read_text(encoding="utf-8")
    files = built_assets(destination, version)
    worker = worker.replace("const BUILT_ASSETS = [];", "const BUILT_ASSETS = " + json.dumps(files) + ";")
    worker = worker.replace("const PWA_PARAMS = {};", "const PWA_PARAMS = " + json.dumps(PWA_PARAMS) + ";")
    digest = hashlib.sha256(worker.encode())
    static_files = [path for path in destination.iterdir() if path.is_file() and path.name != "sw.js"]
    for directory in (assets, destination / "fonts"):
        static_files.extend(path for path in directory.rglob("*") if path.is_file())
    for path in sorted(static_files, key=lambda path: path.relative_to(destination).as_posix()):
        content = path.read_bytes()
        digest.update(path.relative_to(destination).as_posix().encode() + b"\0")
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    worker = re.sub(
        r"const CACHE = `\$\{CACHE_PREFIX\}[^`]*`;",
        "const CACHE = `${CACHE_PREFIX}" + digest.hexdigest()[:16] + "`;",
        worker,
    )
    (destination / "sw.js").write_text(worker, encoding="utf-8")


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(ROOT.parent / "public"))
    args = parser.parse_args()
    build_public(args.output)


if __name__ == "__main__":
    run()
