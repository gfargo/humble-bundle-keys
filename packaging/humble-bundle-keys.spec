# PyInstaller spec for the desktop app.
#
#   pip install -e '.[app]'          # plus 'pywebview[qt]' on Linux
#   pyinstaller packaging/humble-bundle-keys.spec --noconfirm
#
# Output: dist/Humble Bundle Keys.app (macOS) or dist/humble-bundle-keys/
# (Windows, Linux). One folder rather than one file: a one-file build unpacks
# Node.js (~100 MB) to a temp dir on every launch.
#
# No browser is bundled. The app drives the user's installed Chrome or Edge
# through Playwright's `channel=` and falls back to Playwright's Chromium
# (`playwright install chromium`) only if neither is installed.

import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent  # noqa: F821 - defined by PyInstaller
VERSION = re.search(
    r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(), re.M
).group(1)
NAME = "Humble Bundle Keys"

datas = [
    (str(ROOT / "humble_bundle_keys" / "gui" / "index.html"), "humble_bundle_keys/gui"),
]
# Playwright's driver: Node.js plus the JS package it runs.
datas += collect_data_files("playwright", include_py_files=False)

hiddenimports = collect_submodules("humble_bundle_keys")

a = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "launch.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "pytest", "ruff", "IPython", "numpy"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="humble-bundle-keys",
    console=False,
    # Let macOS's arm64/x86_64 builders produce their native binary.
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    upx=False,
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    name="humble-bundle-keys",
    upx=False,
)

if sys.platform == "darwin":
    app = BUNDLE(  # noqa: F821
        coll,
        name=f"{NAME}.app",
        bundle_identifier="com.github.gfargo.humble-bundle-keys",
        version=VERSION,
        info_plist={
            "CFBundleDisplayName": NAME,
            "CFBundleShortVersionString": VERSION,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
        },
    )
