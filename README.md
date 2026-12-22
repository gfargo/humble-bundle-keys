# humble-bundle-keys

> Pull every Steam key out of your Humble Bundle account into a single CSV.

[![PyPI version](https://img.shields.io/pypi/v/humble-bundle-keys.svg)](https://pypi.org/project/humble-bundle-keys/)
[![Python versions](https://img.shields.io/pypi/pyversions/humble-bundle-keys.svg)](https://pypi.org/project/humble-bundle-keys/)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![CI](https://github.com/gfargo/humble-bundle-keys/actions/workflows/ci.yml/badge.svg)](https://github.com/gfargo/humble-bundle-keys/actions/workflows/ci.yml)
[![Desktop app](https://github.com/gfargo/humble-bundle-keys/actions/workflows/desktop.yml/badge.svg)](https://github.com/gfargo/humble-bundle-keys/actions/workflows/desktop.yml)
[![Latest release](https://img.shields.io/github/v/release/gfargo/humble-bundle-keys)](https://github.com/gfargo/humble-bundle-keys/releases/latest)
[![Downloads](https://img.shields.io/pypi/dm/humble-bundle-keys.svg)](https://pypistats.org/packages/humble-bundle-keys)
[![Sponsor](https://img.shields.io/badge/sponsor-%E2%9D%A4-ea4aaa?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/gfargo)

`humble-bundle-keys` walks every page of your [Humble Bundle](https://www.humblebundle.com) Keys & Entitlements list, drives the Humble Choice membership pages on your behalf, captures every revealed key it finds, and writes them all into a single CSV you can sort, search, and bulk-paste into Steam.

It does NOT log into Steam. It stays inside humblebundle.com so the security model is simple.

> **Not affiliated with or endorsed by Humble Bundle.** Humble Bundle and the Humble logo are trademarks of [Tinybuild](https://www.humblebundle.com). This is an independent open-source tool that automates browser actions you could perform yourself.

---

## Quick start

Requires **Python 3.10+** and a Chromium browser. The tool uses your installed
**Google Chrome** or **Microsoft Edge** when it finds one; otherwise run
`playwright install chromium` (below). Set `HUMBLE_BROWSER=chromium` to always
use Playwright's Chromium, or `HUMBLE_BROWSER=msedge` to pick Edge.

```bash
# Install (using uv, recommended):
uv tool install humble-bundle-keys
playwright install chromium

# Or with pip:
pip install humble-bundle-keys
playwright install chromium
```

```bash
# First run — opens a browser window for login, then walks your library.
humble-bundle-keys

# Recommended first-time flow: read-only preview before anything mutates.
humble-bundle-keys --dry-run -v

# Reveal every unrevealed key you have, soonest deadline first. Asks first,
# opens a browser window, and saves each key as it goes.
humble-bundle-keys --reveal-all
```

After the run, your CSV is at `./humble-bundle-keys.csv` and a full DEBUG-level log is at `~/.humble-bundle-keys/runs/run-<timestamp>.log`.

---

## Desktop app (preview)

A small window for the common jobs: sign in, export every key to a CSV, see
which unrevealed keys are close to their reveal deadline, and (after a
confirmation) reveal a single key, one Humble Choice month, or every
unrevealed key at once (Reveal all, which saves each key as it goes and can be
stopped at any time). A game's title
opens its page on humblebundle.com (↗), and a game Humble lists more than once
in a bundle is labelled "copy 1 of 2", "copy 2 of 2" so each copy stays its
own entry. Everything else stays in the CLI.

![The desktop app after an export of a sample library: 12 keys saved, three keys in Expiring soon with Reveal key… and Reveal month… links, the key table with 6 revealed, 4 unrevealed and 2 expired, a Reveal… link under each unrevealed key, and the Activity panel.](https://raw.githubusercontent.com/gfargo/humble-bundle-keys/main/.github/images/desktop-app-main.png)

<sub>The window after an export, on a sample CSV with invented keys.</sub>

```bash
pip install 'humble-bundle-keys[gui]'    # Linux: also pip install 'pywebview[qt]'
humble-bundle-keys gui
```

It shares the CLI's saved session (`~/.humble-bundle-keys/storage_state.json`),
so signing in once covers both. Export merges into an existing CSV at the
chosen path, so keys saved earlier are kept.

Standalone builds (no Python needed) are attached to each
[GitHub release](https://github.com/gfargo/humble-bundle-keys/releases/latest):

| | Packages |
|---|---|
| macOS, Apple silicon (M1 and later) | `-macos-arm64.dmg`, `-macos-arm64.zip` |
| macOS, Intel | `-macos-x64.dmg`, `-macos-x64.zip` |
| Windows (x64) | installer (`-setup.exe`, no admin needed), portable `.zip` |
| Linux (x64, arm64) | `.AppImage`, `.deb`, `.rpm`, `.tar.gz` |

They aren't code-signed yet: macOS Gatekeeper and Windows SmartScreen will warn
on first launch (on macOS, right-click the app and choose **Open**; on Windows,
**More info → Run anyway**). The `.deb`/`.rpm` install the command
`humble-bundle-keys-desktop`. To build one yourself:

```bash
pip install -e '.[app]'
pyinstaller packaging/humble-bundle-keys.spec --noconfirm
```

See [packaging/README.md](packaging/README.md) for what each package contains.

The app checks GitHub for a newer release when it opens, at most once a day, and
**About** has the version, the links and a **Check now** button:

<img src="https://raw.githubusercontent.com/gfargo/humble-bundle-keys/main/.github/images/desktop-app-about.png" width="560" alt="The About panel: the app icon, version 0.9.2 by @gfargo, what the app does, Sponsor on GitHub and Work with me, and an update check that says 0.9.2 is the latest version.">

## What it does

1. **Logs you in once** in a real Chromium window (so 2FA works normally) and saves the session for reuse.
2. **Reads every key in your library** from Humble's library pages. This changes nothing on your account.
3. **Warns you before keys expire**: unrevealed keys close to their reveal deadline are listed first.
4. **Reveals keys when you ask**: every unrevealed key, or one Humble Choice month.
5. **Writes everything to a CSV** with one row per key.

## What it doesn't do

- ❌ Log into Steam, GOG, Origin, or any other store
- ❌ Store your Humble password
- ❌ Make purchases or modify account settings
- ❌ Gift games to friends (gifts are irrevocable)

---

## Reading and revealing

| What you want | Command | Changes your account? |
| --- | --- | --- |
| Every key in a CSV, plus a warning for keys about to expire | `humble-bundle-keys --merge` | No |
| See what Reveal all would do | `humble-bundle-keys --reveal-all --dry-run` | No |
| Reveal every unrevealed key | `humble-bundle-keys --reveal-all` | Yes |
| Reveal one Humble Choice month | `humble-bundle-keys --browser-claim --membership-only may-2025` | Yes |

`--reveal-all` asks before it starts and opens a visible browser window, because Humble refuses reveals from a hidden one. Keys go soonest deadline first, and each is merged into the CSV as soon as it's revealed, so Ctrl-C loses nothing. It stops after 100 keys unless you raise `--max-claims`. Once a key is shown, Humble counts that game as claimed, and that can't be undone.

Some games can't be revealed. The CSV's `key_status` says why: `unavailable` (Humble has withdrawn it) or `keyless` (Humble delivers it straight to an Epic Games account, so there is no key).

**Since Humble's November 2026 redesign** the old keys page and order API are gone. `--claim-choice`, and `--browser-claim` without a month, depended on them and no longer find anything.

### Reveal deadlines

Humble gives recent Choice games a date by which the key must be revealed (roughly 6 to 12 months after the month). After it the library shows "Key expired" and the key is gone. Older keys have no deadline.

- The CSV's `key_status` column says `revealed`, `unrevealed`, `expired` (never revealed, past its deadline), `unavailable` or `keyless`. `redemption_deadline` holds the date.
- After each run, unrevealed keys whose deadline falls within 30 days are listed, soonest first. Change the window with `--expiring-within DAYS` (`0` turns it off).

📖 **[Full documentation →](https://github.com/gfargo/humble-bundle-keys/wiki)**

---

## Documentation

Comprehensive documentation is available on the **[GitHub Wiki](https://github.com/gfargo/humble-bundle-keys/wiki)**:

- **[Installation](https://github.com/gfargo/humble-bundle-keys/wiki/Installation)** — Install the tool and dependencies
- **[Quick Start](https://github.com/gfargo/humble-bundle-keys/wiki/Quick-Start)** — First run walkthrough
- **[Authentication](https://github.com/gfargo/humble-bundle-keys/wiki/Authentication)** — Sessions, CI usage, troubleshooting login
- **[Extraction Modes](https://github.com/gfargo/humble-bundle-keys/wiki/Extraction-Modes)** — Reading and revealing, in depth
- **[CLI Reference](https://github.com/gfargo/humble-bundle-keys/wiki/CLI-Reference)** — All flags and subcommands
- **[Output Format](https://github.com/gfargo/humble-bundle-keys/wiki/Output-Format)** — CSV columns and merge behavior
- **[What's Claimable](https://github.com/gfargo/humble-bundle-keys/wiki/What's-Claimable)** — Key categories and recoverability
- **[Troubleshooting](https://github.com/gfargo/humble-bundle-keys/wiki/Troubleshooting)** — Common errors and fixes
- **[Architecture](https://github.com/gfargo/humble-bundle-keys/wiki/Architecture)** — System design and module map
- **[Contributing](https://github.com/gfargo/humble-bundle-keys/wiki/Contributing)** — Dev setup, tests, filing bugs

---

## Common flags

| Flag | What it does |
| --- | --- |
| `--dry-run` | Read-only. Walk everything, don't reveal or claim. |
| `--reveal-all` | Reveal every unrevealed key, saving each one as it goes. |
| `--browser-claim` | Reveal one Choice month; needs `--membership-only`. |
| `--max-claims N` | Hard cap on reveals per run. Default 100. |
| `--merge` | Merge with existing CSV instead of overwriting. Rows written before Humble's redesign are matched to the new library's rows. |
| `--membership-only MONTH` | With `--browser-claim`, only this month (`may-2025`). |
| `--expiring-within DAYS` | List unrevealed keys whose reveal deadline is within DAYS days. Default 30; `0` turns it off. |
| `--scraper library` | Read every key from the redesigned library pages (read-only). |
| `-v` / `-vv` | Bump console verbosity. |
| `-y` / `--yes` | Skip confirmation prompts. |

Run `humble-bundle-keys --help` for the full list, or see the [CLI Reference](https://github.com/gfargo/humble-bundle-keys/wiki/CLI-Reference).

---

## Troubleshooting

See the **[Troubleshooting guide](https://github.com/gfargo/humble-bundle-keys/wiki/Troubleshooting)** for common issues. The short version:

- **Cloudflare 403s**: Transient 403s are now auto-retried (up to 3 attempts with backoff). If you see persistent HTML errors, re-run normally.
- **Selector breakage**: Run `humble-bundle-keys diagnose -v` and attach `safe-to-share.zip` to an issue.
- **Session expired**: `humble-bundle-keys logout && humble-bundle-keys`
- **Choice items detected**: The summary now prints a copy-pasteable re-run command with the exact flags needed.

---

## Contributing

Issues and PRs welcome. See the **[Contributing guide](https://github.com/gfargo/humble-bundle-keys/wiki/Contributing)** for dev setup and conventions.

```bash
git clone https://github.com/gfargo/humble-bundle-keys.git
cd humble-bundle-keys
uv venv && source .venv/bin/activate
uv pip install -e ".[dev]"
playwright install chromium
pytest
```

See also [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`SECURITY.md`](SECURITY.md).

---

## Disclaimer

This tool automates browser actions you could perform yourself. It is **not affiliated with or endorsed by Humble Bundle**. Automated access may be against Humble's Terms of Service — use at your own risk. The polite delay between actions exists to keep traffic patterns reasonable.

The tool will never: redeem keys outside humblebundle.com, make purchases, modify account settings, or gift games to friends.

---

## License

[MIT](LICENSE)
