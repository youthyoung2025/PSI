#!/usr/bin/env python3
# Modified in PSI 2.8.0-local (2026-12-16). See CHANGELOG.md.
"""Rebuild the published JavaScript bundle in place, using its source markers as the manifest.

Run from any directory with python tools/build_assets.py. For later releases,
pass e.g. --version 2.8.0 to refresh the local script query strings.
"""
import argparse
import hashlib
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

STATIC = Path(__file__).resolve().parents[1] / "jxc_new" / "static"
BUNDLE = re.compile(r"""<script\b[^>]*?\bsrc=["']/static/dist/(app\.[0-9a-f]{8}\.js)(?=[?"'])""")
MARKER = re.compile(r"^/\* ==== /static/([\w.-]+\.js) ==== \*/$", re.MULTILINE)
SCRIPT = re.compile(r"""(<script\b[^>]*?\bsrc=["']/static/[\w./-]+\.js)(?:\?v=[\w.-]+)?(?=["'])""")
STYLE = re.compile(r"""(<link\b[^>]*?\bhref=["']/static/[\w./-]+\.css)(?:\?v=[\w.-]+)?(?=["'])""")


def replace_if_changed(path, data):
    if path.is_file() and path.read_bytes() == data:
        return
    with NamedTemporaryFile(dir=path.parent, delete=False) as target:
        target.write(data)
    temporary = Path(target.name)
    try:
        temporary.chmod(0o644)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def build(root, version):
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", version):
        raise ValueError("版本号应为 280 或 2.8.0 这样的数字版本")
    query = "?v=" + version.replace(".", "")
    pages = {name: (root / name).read_text(encoding="utf-8")
             for name in ("index.html", "index.src.html", "mobile/index.html")}
    current = BUNDLE.findall(pages["index.html"])
    if len(current) != 1:
        raise ValueError("首页应且仅应引用一个带 8 位摘要的 JS 包")
    old = root / "dist" / current[0]
    # Source archives contain the script order without the generated bundle.
    old.parent.mkdir(exist_ok=True)
    manifest = (old if old.is_file() else root / "bundle.order").read_text(encoding="utf-8")
    names = MARKER.findall(manifest)
    if not names or len(names) != len(set(names)) or manifest.count("/* ==== /static/") != len(names):
        raise ValueError("旧包的源文件标记无效或重复")
    chunks = []
    for name in names:
        source = (root / name).read_text(encoding="utf-8")
        if not source.strip() or MARKER.search(source):
            raise ValueError(f"源文件为空或包含嵌套标记 {name}")
        chunks.append(f"/* ==== /static/{name} ==== */\n{source.rstrip()}\n")
    data = "\n".join(chunks).encode("utf-8")
    bundle = old.with_name("app." + hashlib.sha256(data).hexdigest()[:8] + ".js")
    pages["index.html"] = pages["index.html"].replace(old.name, bundle.name)
    # Publish the new asset before switching references. Never unlink unrelated files.
    replace_if_changed(bundle, data)
    for name, html in pages.items():
        updated = SCRIPT.sub(lambda match: match[1] + query, html)
        updated = STYLE.sub(lambda match: match[1] + query, updated)
        replace_if_changed(root / name, updated.encode("utf-8"))
    if old != bundle and old.is_file():
        old.unlink()
    return bundle


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", default=(STATIC.parent / "VERSION").read_text(encoding="utf-8").strip(),
                        help="本地脚本的缓存版本号")
    args = parser.parse_args()
    print(build(STATIC, args.version))
