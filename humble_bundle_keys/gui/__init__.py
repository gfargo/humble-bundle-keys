"""Desktop app: a pywebview window over the scan, claim and export flows.

Run it with ``humble-bundle-keys gui`` (needs the ``[gui]`` extra) or from a
packaged build. The window lives in :mod:`humble_bundle_keys.gui.app`; this
package imports pywebview only when the app starts.
"""

from __future__ import annotations


def run(debug: bool = False) -> int:
    from humble_bundle_keys.gui.app import run as _run

    return _run(debug=debug)
