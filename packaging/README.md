# Desktop app packaging

The desktop app is the `humble_bundle_keys.gui` window frozen with PyInstaller
(`humble-bundle-keys.spec`, entry point `launch.py`), then wrapped per
platform by `.github/workflows/desktop.yml`:

| Platform | Arch | Packages | Built on |
|---|---|---|---|
| macOS 11+ | arm64, x64 | `.dmg`, `.zip` | `macos-15`, `macos-15-intel` |
| Windows 10+ | x64 | `-setup.exe` (per user, no admin), portable `.zip` | `windows-latest` |
| Linux, glibc 2.35+ | x64 | `.AppImage`, `.deb`, `.rpm`, `.tar.gz` | `ubuntu-22.04` |
| Linux, glibc 2.39+ | arm64 | `.AppImage`, `.deb`, `.rpm`, `.tar.gz` | `ubuntu-24.04-arm` |

Every package is smoke-tested on its runner: the `.dmg` is mounted, the
installer and the `.deb` are installed, the AppImage is run, and the app
inside runs `--self-test` (Playwright starts a browser and loads a page; on
Linux Qt WebEngine also renders a page offscreen).

## Files

- `launch.py`: entry point, and `--self-test`.
- `humble-bundle-keys.spec`: one-folder build. On Linux it drops Qt modules
  nothing links (QML, Quick3D, Multimedia...) and all but the en-US Chromium
  locale, about 130 MB.
- `icons/`: app icon (`icon.png` 1024 px master, `.icns`, `.ico`, 512 px PNG).
  The same key glyph as the website's favicon.
- `linux/`: `.desktop` entry, `AppRun` for the AppImage, `nfpm.yaml` for the
  `.deb`/`.rpm` (installs to `/opt/humble-bundle-keys`, command
  `humble-bundle-keys-desktop`, so it doesn't clash with the pip CLI).
- `windows/installer.iss`: Inno Setup script.

## Browsers

No browser is bundled. The app drives an installed Chrome or Edge and falls
back to Playwright's Chromium. Google ships no Chrome for Linux arm64, so
there the user needs Playwright's Chromium (`playwright install chromium`
with the same Playwright version) or must set `HUMBLE_BROWSER` to an
installed channel.

## Size

Node.js (Playwright's driver) is most of the macOS and Windows builds and
can't be dropped. Linux also carries Qt WebEngine (~200 MB unpacked).

## Signing (not done yet)

- **macOS**: needs an Apple Developer ID Application certificate. Sign the
  `.app` with the hardened runtime (`codesign --options runtime`), including the
  bundled `node` binary, which needs the `com.apple.security.cs.allow-jit` and
  `allow-unsigned-executable-memory` entitlements. Then `xcrun notarytool
  submit --wait` and `xcrun stapler staple` the `.dmg`. Until then: right-click
  the app, **Open**.
- **Windows**: Authenticode-sign `humble-bundle-keys.exe`, the bundled
  `node.exe` and the installer (an EV/OV certificate in an HSM, or Azure
  Trusted Signing). Until then SmartScreen shows "Windows protected your PC":
  **More info → Run anyway**.
- **Linux**: nothing required. The packages could get a GPG signature if they
  are ever published to an apt/rpm repository.
