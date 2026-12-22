# Changelog

All notable changes to `humble-bundle-keys` will be documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.13.0] — 2026-12-22

### Added

- `--reveal-all` on the command line: reveals every unrevealed key in the library, as the desktop app's Reveal all does. It reads the library, says how many keys it found, asks (unless `--yes`), then works through them in a visible browser window, soonest deadline first. Each key is merged into `--output` as soon as it's revealed, so Ctrl-C loses nothing. `--dry-run` lists the keys instead, and `--max-claims` (default 100) caps the run. The exit code is 1 when the run ended early, because the window closed, Humble signed you out, or errors repeated.
- Desktop app: the table, the counts and Expiring soon update after each key during a Reveal all, and the line beside the buttons says which key it's on ("Revealing key 3 of 40").

### Changed

- `--browser-claim` without a month, which found nothing since Humble removed its order API, now says so and points to `--reveal-all`.
- README: describes how the tool works on the redesigned site. It still recommended commands that stopped working in November.

## [0.12.1] — 2026-12-22

### Fixed

- Export: when Humble's library page replaces itself with "Oops, something went wrong!", the app loads it once more, then tries again in a visible browser window (#42, #28). The hidden browser an export normally uses may be what Humble's firewall refuses; the log now records the HTTP status of a refused library request. Runs with `--no-interactive` never open a window. This replaces 0.12.0's guess that the page's language was the cause.
- Being signed out part way through a reveal no longer marks keys Unavailable. The login page, and the "page not found" a signed-out reader can get, were taken for withdrawn games, so a Reveal all could mark every remaining key. The run now stops and asks you to sign in. (An export clears any marks made by mistake.)
- Reveal a Choice month: games already marked Unavailable or On Epic no longer use up the number of keys the app asked about, which could leave a real key unrevealed.
- Reveal a Choice month: if the browser window closes or Humble signs you out part way, the keys already revealed are saved. They used to be dropped until the next export.
- Desktop app: a CSV that can't be written (Excel locks an open file on Windows) no longer stops Reveal all or loses the key just revealed. The keys stay in the window and are saved with the next key. If the file is still locked at the end, the app offers to save somewhere else.

## [0.12.0] — 2026-12-20

### Added

- Games Humble delivers straight to a linked store account, with no key, are recognised (#43). Their library page has a **Redeem on Epic Games** button instead of Reveal. A reveal that finds one marks it `key_status=keyless`, shown as **On Epic** in the desktop app, with a **No key** chip. Such a game is never offered for Reveal or counted in Reveal all, and doesn't count as a failure. It stays in Expiring soon with **Redeem on Humble ↗**, because it can still pass its redeem-by date. The tool doesn't redeem these: that would mean signing in to Epic. The mark survives a fresh export. Epic games that come with a key, like Fort Solis, reveal as before.
- Export logs the field names of Epic library entries at debug level (never the key) to find how Humble's data marks keyless entries, so a later version can recognise them at export without a reveal.

### Fixed

- Export could stop with "Timeout 30000ms exceeded" right after signing in: the library's "Search by name" box was on the page, then gone by the time the app typed into it (#42, Windows 11). The app now asks Humble for its pages in English, so the wording it looks for (the search box, Reveal, "page not found") is there whatever the computer's language. If the box changes before typing, it looks for it again. If there's still no box, the error says the library couldn't be read, and the log names what the page showed instead.

## [0.11.3] — 2026-12-19

### Fixed

- Closing the browser window during a reveal now says so ("The browser window closed before the app was done with it. Leave the window open until it closes by itself…") instead of showing Playwright's "Target page, context or browser has been closed". Reveal all stops at once when the window closes, and says the keys revealed so far are saved. It used to fail three more keys and then suggest checking the sign-in. Found in a tester's run log, where two month reveals ended this way about 9 seconds in.
- A withdrawn key whose library address shows the game's store page (Add to Cart, and no library entry in the page's data) is marked Unavailable, like one that shows "page not found". Seen for Streets of Rage 4 in the same log.

## [0.11.2] — 2026-12-19

### Fixed

- Reveal a Choice month ends by naming the games it couldn't reveal, grouped by why: no longer on Humble (now Unavailable), out of stock (try again later), or no reveal button found. It used to end with a count ("Done: 3 keys newly revealed. 7 of 10 games now have a key."), so a game that failed earlier in the log was easy to miss and to try again. The names are in the Activity log and in the line beside the buttons.
- Desktop app: a long message beside the buttons no longer makes the window's content wider than the window. The message can take two lines, and the whole of it shows when you hover over it.

## [0.11.1] — 2026-12-19

### Fixed

- A key Humble has withdrawn (still in the library list, but its page says "page not found") is marked **Unavailable** after a reveal finds it gone: its Reveal link goes, Reveal all and Expiring soon skip it, and the CSV records `key_status=unavailable`. It used to stay Unrevealed with a deadline, and every Reveal tried it again and failed the same way. The next export re-reads Humble's list and rechecks it. Reported on Windows for Streets of Rage 4 and three June 2026 Choice games.
- When Humble answers a reveal with "Unable to Redeem: temporarily out of stock", the app says so and leaves the key Unrevealed to try later. It used to say the page had no reveal button it recognised.
- The status line says why one key wasn't revealed (withdrawn, or out of stock), so it's clear whether clicking Reveal again can help.
- A library page load that Chrome reports as `net::ERR_ABORTED` is tried once more instead of failing the reveal.
- A reveal on a "page not found" page gives up at once instead of looking for a button for 10 seconds.
- Desktop app: the toolbar buttons stay on one line when the status message beside them is long.

## [0.11.0] — 2026-12-19

### Added

- Desktop app: **Reveal all unrevealed…** in the toolbar (and File > Reveal All Unrevealed Keys…) reveals every unrevealed key in the table, from every bundle and Choice month, in one browser window. The button shows how many keys it will reveal, and the app asks first, with the count and roughly how long it will take. Keys that expire soonest go first. Each key is saved to the CSV as soon as it's revealed, so **Stop** (or a closed window) keeps everything revealed so far. A key that can't be revealed is skipped and reported; three errors in a row (an expired sign-in, say) end the run. Rows from an old CSV that don't link to their own library page are counted but skipped, with a note to export again.

## [0.10.6] — 2026-12-10

### Changed

- Desktop app: a CSV dropped on the window opens, as with Open a CSV…. Anything else dropped there is refused with a note in Activity; it used to replace the app's page with the file.
- Desktop app: the table's column headers are buttons, so the columns sort from the keyboard (Tab, then Enter or Space). Sorting ignores case and accents, reads numbers in titles as numbers ("Game 2" before "Game 10"), sorts Store by the name shown, and keeps rows with no deadline last in either direction.
- Desktop app: screen readers hear when a task starts and how it ended, not the elapsed time every second.

### Removed

- The DOM scraper for Humble's old `/home/keys` page, which the November 2026 redesign took away. `--scraper auto` now stops with advice (run `diagnose`) when the library can't be read, instead of falling back to a page that no longer exists.
- `--scraper dom` now stops with a message pointing at `--scraper library`. `--expand-bundles`, `--max-pages` and `--debug-dir` are hidden from `--help`. They are still accepted, print a note that they do nothing, and will be removed in a later version.

## [0.10.5] — 2026-12-10

### Fixed

- Desktop app: the update notice waits until the download for your computer is attached to the release. It used to appear as soon as the PyPI files went up, while the desktop builds were still running. Until then a manual check says the download is still being built, and the launch check asks again next time instead of a day later.
- Desktop app: a second click on Reveal while the question is open does nothing, instead of leaving Reveal unable to respond. File > Open and File > Export wait until the question is answered, and an action started while another task runs says so in Activity instead of doing nothing.
- The saved sign-in (`~/.humble-bundle-keys/storage_state.json`) and the cached orders are readable only by you (mode 600; their folders 700). A session saved by an earlier version is tightened the next time it is used.
- Log lines no longer carry whole keys: `--browser-claim` logs the first five characters.
- A request made inside the browser page gives up after 20 seconds instead of hanging the run.
- `--max-claims` counts claim attempts, not keys received, so a claim that used a Choice slot and then failed still counts. `--claim-choice` and `--browser-claim` now share one budget instead of getting the full cap each.
- `--dry-run` no longer resets the library's saved Sort & Filter choices, which Humble stores on your account.
- CI runs the desktop app's tests (it installs the `gui` extra), and the Rosetta check is tested against a fake `sysctlbyname` instead of a `sysctl` subprocess, which made it fail at random.

## [0.10.4] — 2026-12-10

### Fixed

- A CSV saved from Excel ("CSV UTF-8") no longer loses keys on `--merge` or in the desktop app. The byte-order mark Excel adds used to blank every title, so rows from one order merged into one. Rows with missing cells no longer crash the merge or the app's search box.
- The CSV is written to a temporary file and then swapped in, so Ctrl-C or a full disk during the write leaves the previous CSV whole.
- Merging keeps both copies of a game from one order in CSVs written before 0.7, where the copies share a link. A row written twice with the same key is still kept once.
- Desktop app: Reveal a Choice month stops at the number of keys the dialog named. It used to reveal every unrevealed key Humble listed for that month, which could be more when the CSV was out of date.
- Desktop app: saving as `keys-12.10.2026` writes `keys-12.10.2026.csv`. The extension used to replace the last dot's part, so it wrote into `keys-12.10.csv`, a file the save dialog never asked about.
- `diagnose`: `safe-to-share.zip` leaves out page screenshots, which can show revealed keys and the account name. Gamekeys are now redacted in every form they appear in (`?key=`, `/order/<gamekey>` and the `gamekey` JSON field), not only `gamekey=`.

## [0.10.3] — 2026-12-08

### Added

- Desktop app: the reveal dialog names which copy it reveals, for example "Reveal Hades II (copy 2 of 2)?", when a game is listed more than once.

## [0.10.2] — 2026-12-08

### Added

- Desktop app: when Humble lists the same game more than once in one bundle, the table and Expiring soon label each one "copy 1 of 2", "copy 2 of 2". Each copy is its own entry with its own key, so none is hidden.

## [0.10.1] — 2026-12-08

### Added

- Desktop app: a game's title, in the table and in Expiring soon, opens that key's page on humblebundle.com in your browser (marked ↗).

### Fixed

- Revealing one key looks for Humble's Reveal button for up to 10 seconds instead of once after 2. When there's still none, the Activity panel says what the page showed: Humble's "page not found" (sign in and export again), or the page's heading and buttons.

## [0.10.0] — 2026-12-08

### Added

- **Desktop app: reveal one key.** Every unrevealed key in the table now has a Reveal… link under its status, and each key in Expiring soon has a Reveal key… link. The app asks first, naming the game and where it came from, then opens a browser window on that key's page in your Humble library, reveals it, and saves it to your CSV. The new key shows next to the buttons. This works for Choice, Monthly and bundle keys alike. Rows from CSVs written before 0.7 (Humble's library redesign) don't link to their own page; export your keys again to get the link.

## [0.9.3] — 2026-12-08

### Changed

- **README: screenshots of the desktop app and more badges.** The Desktop app section shows the window after an export and the About panel. New badges show the desktop build, the latest release, monthly downloads and a link to sponsor the app. This release exists so the PyPI page gets the new README; the code is the same as 0.9.2.

## [0.9.2] — 2026-12-08

### Changed

- **Desktop app: the icon in the window.** The header and the About panel showed a blue square with a K in it. They now show the app icon, the same bold key as in the Dock and the taskbar.

## [0.9.1] — 2026-12-07

### Changed

- **Desktop app: a new icon.** The thin outline key is now a thick, rounded key on the app's blue, which stays readable in the Dock, the taskbar and a 16 px file list. The icon files are built from one drawing, `packaging/icons/icon.svg`, with `packaging/icons/build.sh`.

## [0.9.0] — 2026-12-07

### Added

- **Desktop app: an About panel.** It says what the app does, which version is running and who made it (@gfargo), with links to sponsor the app on GitHub Sponsors and to hire me. Open it from the footer or from Help > About Humble Bundle Keys.
- **Desktop app: a check for updates.** On launch, at most once a day, the app asks GitHub whether a newer release is out. When one is, the footer shows "Get version X" and the Activity log names the file for this computer (the arm64 package for an Intel build running under Rosetta). Check for Updates (in the app menu on macOS, in Help elsewhere) checks at any time. Nothing downloads or installs by itself; a setting in About turns the launch check off.
- **Desktop app: menus.** File has Open a CSV and Export My Keys; Help has the docs, Report a Problem (a new GitHub issue with the app version and system filled in), Open Log Folder, Sponsor, Work with Me and About. The Edit menu keeps copy and paste.
- **Desktop app: a footer** with the version, "by @gfargo", Sponsor, Work with me and About.
- A Sponsor button on the GitHub repository (`.github/FUNDING.yml`).

## [0.8.5] — 2026-12-07

### Added

- **Desktop app: a warning when the Intel build runs on an Apple silicon Mac.** Under Rosetta the Chrome the app opens runs as Intel too: the sign-in window lags by seconds, and reading the library can time out with "Couldn't read your library". The Activity log now says so when the window opens and names the `-macos-arm64.dmg` to download instead.

### Fixed

- **An expired sign-in passed the sign-in check, so the browser never opened.** The check opened the keys page in a hidden browser and looked at the address after 2 seconds, but the redesigned site sends signed-out visitors to the login page from JavaScript, sometimes later than that. The desktop app then said "Signed in.", and the export failed with "Couldn't read your library" on `auth.humblebundle.com/login`. The check now asks Humble's login service first: no active session means signed out, and the sign-in window opens. Without a confirmed second factor it also watches the page for up to 8 seconds for a late redirect. A `HUMBLE_SESSION_COOKIE` session is still checked by the page only.

## [0.8.4] — 2026-12-06

### Changed

- **Desktop app: the full key split after an export.** After saving (or opening a CSV), the Activity log now says how the keys break down, for example "Saved 12 keys to keys.csv. 6 revealed, 4 unrevealed, 2 expired.", counted the same way as the table's status chips. The scan's own line is now just "Read 12 keys from your library.", since the scan can't tell unrevealed keys from expired ones.

## [0.8.3] — 2026-12-06

### Fixed

- **Desktop app: the export summary counted expired keys as unrevealed.** "Read 12 keys: 6 revealed, 6 unrevealed" disagreed with the status filters (4 unrevealed, 2 expired), because the scan reports only a total and a revealed count. The line now reads "Read 12 keys, 6 of them revealed."; the filters give the exact split.

## [0.8.2] — 2026-12-06

### Fixed

- **Sign-in closed the browser before you could enter your 2FA code.** As soon as Humble set its first session cookie (right after the password), the login wait opened a probe tab on the library every 5 seconds and took the library loading as "signed in". Humble shows the library first and asks for the 2FA code a few seconds later, so the window closed mid-login. The wait now asks Humble's login service (`auth.humblebundle.com/sessions/whoami`) how far the login has got, without opening or navigating any tab: a session with a second factor finishes the login, and a password-only session counts only after the login tab has stayed on a store page for 10 seconds. The repeated library loads in that probe tab are gone too. Closing the browser window now stops the wait with a clear error instead of timing out after 5 minutes.
- **The login window opened on a 404.** `www.humblebundle.com/login` no longer exists. The window now opens Humble's own sign-in link, which starts a login on `auth.humblebundle.com` and returns to the library.

## [0.8.1] — 2026-12-06

### Changed

- **Desktop app: plain-language copy.** The app rewrites the flows' progress lines into plain words (the CLI's own output is unchanged). Errors say what happened and what to do next: no Chrome or Edge, sign-in timed out, Humble's pages changed, or anything else with the path to the run log. Revealing a Choice month is now confirmed in the window *before* any browser opens, naming the month and the number of keys, with **Keep hidden** as the default button. The sign-in hand-off asks for "your 2FA code if Humble asks for one", since accounts can use an authenticator app as well as an emailed code.
- **Desktop app: the website's look.** Barlow and Barlow Condensed (bundled and inlined, so no network is needed) and the site's stone-and-blueprint palette. Headings are now sentence case, and statuses show as pills. A status line beside the buttons shows the running task with an elapsed timer, then how it ended. There are new loading, empty, no-match and done states. The month picker defaults to the month whose keys expire first. Several labels changed: **Check sign-in**, **Your keys**, the **Store** and **Reveal by** columns, and **Download a browser for the app?**. `--self-test` now checks that the packaged page has its fonts.

## [0.8.0] — 2026-12-06

### Added

- **Desktop app (preview): `humble-bundle-keys gui`.** A pywebview window with Sign in, Export my keys (the whole-library scan, saved where you choose and merged with any CSV already there), a results table with the expiring-soon list on top, and Reveal a Choice month behind a confirmation dialog. Install with the new `[gui]` extra. `packaging/humble-bundle-keys.spec` builds a standalone app with PyInstaller, and the new **Desktop app** workflow packages it on version tags and attaches the packages (with a SHA256SUMS file) to the GitHub release: `.dmg`/`.zip` for macOS arm64 and x64, an installer and a portable `.zip` for Windows x64, and `.AppImage`/`.deb`/`.rpm`/`.tar.gz` for Linux x64 and arm64. Each package is installed or run and smoke-tested on its runner. The app has an icon (the website's key glyph). On a computer with neither Chrome nor Edge, the app offers to download Playwright's Chromium itself.

### Changed

- **Your installed Chrome or Edge is used first.** Every browser launch tries Playwright's `chrome` and `msedge` channels before its own Chromium, so `playwright install chromium` is only needed when neither is installed. `HUMBLE_BROWSER=chromium` (or `msedge`, `chrome-beta`, ...) picks one.
- **The scan, claim and export flows moved to `humble_bundle_keys/flows.py`.** They report progress through a callback and ask before changing anything on Humble through a confirm callback; the CLI keeps its `Type 'yes' to proceed` prompt and prints the same output as before.

## [0.7.2] — 2026-12-05

### Fixed

- **`diagnose` paging on the redesigned library.** Each page's saved HTML and screenshot were right, but its `api/*.json` list data could be the previous page's: the snapshot was taken before that page's `filterUserLibrary` response arrived, because the site keeps prefetching in the background and never goes idle. `diagnose` now waits for each page's own list response after clicking **Next**. Library calls made while `/home/keys` redirects to `/home/library` are now tagged `library` instead of `keys`.

## [0.7.1] — 2026-12-05

### Added

- **`diagnose --library-item ID`** saves one item's `/home/library/content/<id>` page (where the **Reveal** button is) into `library-item/`. Takes the id or the full link; a malformed value exits 2 before the browser starts. Read-only: Reveal is never clicked. Its screenshot stays in `raw/`, because the page shows the revealed key on screen; `safe-to-share` gets the redacted HTML only.

### Fixed

- **`diagnose` on Humble's redesigned site.** It loaded `/home/keys` and paged with the old table's selectors, so on the new site it saved one snapshot of whatever `/home/library` showed and stopped. It now notices the redirect, waits for the library to render, pages with the library's **Next** link, tags captured server-action calls (`filterUserLibrary`) as `library`, and records `"site": "library"` or `"keys"` in `manifest.json`.
- **`diagnose` sanitiser and the new library's data.** The library sends keys as `redemptionData.keyFormatted`, plus `externalAccountName` (the store account a key went to), and embeds the same data as an escaped JSON string in the page HTML. Both fields are now redacted in JSON and in text, escaped or not, so keys that don't look like `XXXXX-XXXXX-XXXXX` no longer slip through. A field named `email` is redacted too.

## [0.7.0] — 2026-12-05

### Added

- **`nextjs_choice` module for Humble's Next.js redesign (November 2026).** `/home/library` replaces the old `/home/keys` table and `/api/v1/user/order` now answers 404, so the DOM and API scrapers are both dead on the new site. The new module types the month into the library's "Search by name" box, then repeats that search request with a page size large enough for the whole month: Humble's 5-per-page pagination is not stable (an item can appear on two pages while another never appears). The `filterUserLibrary` response already carries revealed keys. For an unrevealed key that has not expired it opens the item's content page, clicks **Reveal**, and reads the key from the page's React flight payload (`redemptionData.keyFormatted`). Every era's month naming is matched ("May 2025 Humble Choice", "May 2019 Humble Monthly", "October 2017 Monthly"); download-only items are skipped; a warning names any month whose results don't add up to Humble's total. If the repeated request fails it pages through the results instead, after resetting saved Sort & Filter choices (Humble stores them on the account). `--no-reveal` is honoured, and `--max-claims` caps reveal clicks rather than rows.
- **`--browser-claim --membership-only <month>` falls back to the Next.js path** when the old order list is unavailable. The guard that demanded the API scraper now only applies when no month is given.
- **Whole-library scan for the redesigned site (`--scraper library`).** Reads every key in `/home/library` in one request (1,521 entries in about 10 seconds) without revealing anything. `--scraper auto` (the default) uses it once the old API answers 404, so a plain run works on the new site again instead of writing 0 rows.
- **`key_status` CSV column**: `revealed`, `unrevealed`, or `expired` (never revealed and past Humble's reveal deadline, after which the key can no longer be revealed). Appended as the last column; it is recomputed on every write, so an older CSV passed through `--merge` gains it.
- **Expiry warning (`--expiring-within DAYS`, default 30).** After each run, lists unrevealed keys whose reveal deadline falls within the window, soonest first, and counts keys that already expired unrevealed. Reads deadlines in every format the scrapers produce (ISO dates from the new library, "Must be redeemed by January 6th, 2027" from the old site).

### Fixed

- **Login detection on the redesigned site.** The old check required `/home/keys` in the URL, which now redirects to `/home/library`, so every valid session looked signed out ("Timed out waiting for login"). A reader on `/home/library` now counts as signed in; a redirect to `auth.humblebundle.com` counts as signed out.
- **First-time login on the redesigned site.** The login window waited for a `/home/` URL, but the Ory login on `auth.humblebundle.com` can leave the tab on `/login`, so a successful sign-in timed out. It now watches for the session cookie (`ory_session_*` or `_simpleauth_sess`) and confirms the session in a separate tab, so a cookie set before 2FA is finished no longer closes the window early. A timeout now names the page it stopped on.
- **`--merge` across Humble's redesign.** Every link changed (`/downloads?key=...` became `/home/library/content/<id>`), so merging a new run into an older CSV listed every key twice (1,943 rows instead of 1,231 on a real library). Rows are now matched on the key itself (same title), or for unrevealed keys on title + platform + bundle when exactly one older row fits. The new link wins, older details such as OS support are kept, and no key is lost.
- **Bad `--membership-only` months fail at once.** A slug that isn't `<month>-<year>` (`smarch-2025`, `may2025`) is rejected before the browser starts, with exit code 2. It used to be noticed about 25 seconds in, after login and scraping, and the run still exited 0.
- **DOM scraper on the redesigned site.** `/home/keys` now redirects to `/home/library`; the DOM scraper spots the redirect and stops in seconds with a pointer to `--scraper library`, instead of waiting about 20 seconds for selectors that no longer exist.

## [0.6.0] — 2026-05-05

### Fixed

- **`_coupon` keytypes now categorized as `voucher`** instead of falling through to `other`. Entries like `dccomicsfreetrial_november2023choice_coupon` are now pre-skipped correctly. (Closes #11)

### Changed

- **Default `--max-claims` bumped from 25 to 100.** The old default was too conservative for users who've confirmed the tool works. 100 covers most backlogs in one pass (~20-30 min). Pass `--max-claims 200` for larger accounts.

### Added

- **Exhausted key pool detection in `--browser-claim`.** When Humble's key pool for a game is depleted ("no more keys available at this time"), the tool now detects this within ~1s instead of burning the full 30s timeout. Exhausted entries are reported separately in the summary and not counted as generic failures.

## [0.5.0] — 2026-05-05

### Fixed

- **Transient Cloudflare 403s on reveal POSTs are now auto-retried** with exponential backoff (up to 3 attempts, 1s then 2s delays). A single 403 in a large run no longer requires a manual re-run. (Closes #1, #2)
- **Cache hit/miss summary no longer inflates counters.** Internal re-fetches (e.g. the reveal fallback path after cache invalidation) no longer increment user-visible counters. Labels renamed from "hit/miss" to "served from cache/fetched fresh" for clarity. The invariant `served_from_cache + fetched_fresh == orders_walked` now holds. (Closes #3)

### Added

- **Pre-skip for structural keytypes.** Entries categorized as `softwarebundle`, `voucher`, `keyless`, or `freegame` are now skipped before attempting a reveal POST — saves ~1s per entry that would otherwise be a wasted round-trip. The summary shows a "Pre-skipped (vendor/keyless)" count with a per-category breakdown. (Closes #4)
- **Freegame entries surfaced in skip summary.** When freegame entries are pre-skipped, the summary lists each one with its `machine_name` for future investigation. (Closes #5)
- **Copy-pasteable re-run command for Choice items.** When unclaimed Choice entries are detected, the summary prints the exact `humble-bundle-keys --claim-choice --membership-only <slug>` command needed to claim them. Derives the membership slug automatically from the order's product metadata. (Closes #6)
- `skipped_structural` and `skipped_structural_tpks` fields on `ExtractStats` for tracking pre-skipped entries.
- 8 new tests: 4 for retry logic (`test_reveal_retry.py`), 4 for cache counter accuracy (`test_cache_counters.py`).

### Changed

- `OrderCache.get()` accepts a `count_stats` keyword argument (default `True`). Internal callers pass `False` to avoid inflating user-visible counters.

## [0.4.0] — Public release

### Changed
- **Renamed package and CLI from `humble-keys` to `humble-bundle-keys`** for discoverability. Repo: `github.com/gfargo/humble-bundle-keys`. PyPI: `humble-bundle-keys`. Python module: `humble_bundle_keys`. Trademark-respectful framing: clear "not affiliated with Humble Bundle" disclaimer in README.
- README rewritten end-to-end for 0.4.0 reality — covers all three modes (default reveal / `--claim-choice` / `--browser-claim`), the order cache, run logging, the silent-no-key categorization, and what's structurally claimable vs not.
- Pyproject URLs updated to point at the new repo, plus added `Repository` and `Changelog` URLs.

### Added
- `.gitignore` hardened against accidental leaks: `humble-diagnose/`, `orders-cache/`, `runs/`, `.env*`, `*.log`, debug screenshots, anything `MY_*`. Existing ignores kept (storage_state.json, *.csv, etc.) and migrated to the new `~/.humble-bundle-keys/` directory while preserving legacy `~/.humble-keys/` for in-flight users.
- `CONTRIBUTING.md`, `SECURITY.md`, GitHub issue templates.
- `docs/ARCHITECTURE.md` and `docs/WHATS_CLAIMABLE.md`.

## [0.3.5] — Run log files

### Added
- All runs now auto-write a full DEBUG-level log to `~/.humble-bundle-keys/runs/run-<timestamp>.log` with last-20 retention. `--log-file PATH` overrides; `--no-log-file` disables. Console verbosity (`-v`/`-vv`) is decoupled from on-disk capture.
- Summary now prints the log path so it's discoverable without `-v`.

## [0.3.4] — Browser-claim wait fix + skip expired

### Fixed
- **Wait loop no longer breaks early on the "claimed" banner.** That signal fires ~1s after the click, but Humble's backend takes another 5–15s to write the actual key. We now poll the keyfield until either we get a real `XXXXX-XXXXX-XXXXX` string or hit the timeout — no shortcuts.
- **Pre-click detection of `.expired` keyfields.** Subscription-trial entries (IGN Plus, Boot.dev) have `class="js-keyfield keyfield expired"` and a "This key has expired" placeholder. Clicking them does nothing. We now skip them cleanly instead of burning the full timeout per game.
- Default `key_wait_ms` bumped from 20s to 30s for slow Humble responses on top-tier titles.

## [0.3.3] — Browser-claim DOM selectors

### Fixed
- **Modal selectors now match Humble's actual DOM.** Previous versions assumed a `<button>` for "Get Game on Steam" — the real element is a `<div class="js-keyfield keyfield enabled">` styled as a button. The same `.keyfield-value` div holds both the placeholder ("Get game on Steam") and the post-claim key, with parent `.redeemed` class as the discriminator.
- `_extract_key` now strictly requires `KEY_PATTERN` match and explicitly rejects the placeholder strings — fixes the bug where the button label was being saved as a "key" in the CSV.

## [0.3.2] — Click-target tightening

### Fixed
- Replaced `*:has-text('GET GAME ON STEAM')` with role-restricted selectors (`button.button-v2`, `button`, `a.button-v2`, `a`). The wildcard fallback was matching the modal wrapper itself; clicking it hit the backdrop and closed the modal instead of triggering the claim.
- `_extract_key` no longer falls back to "any short text" when no match is found — fixes the bug where empty modals returned the button label as a "key".

## [0.3.1] — Order cache + browser-claim hardening

### Added
- **Per-order JSON cache** at `~/.humble-bundle-keys/orders-cache/<gamekey>.json` with default 6h TTL. Cuts a warm run from ~2 minutes to ~10 seconds. Auto-invalidates after a successful reveal so the next run picks up new keys. CLI: `--no-cache`, `--cache-ttl-h N`, `--clear-cache`.

### Fixed
- `BrowserChoiceClaimer` post-click wait scoped to the just-opened modal instead of the page. Prevents stale `.keyfield-value` elements from already-claimed cards on the same page from short-circuiting the wait.
- Anchor pages in both `ApiScraper` and `ChoiceClaimer` self-heal if they drift off-origin (auth-refresh redirect etc.).
- Dry-run skips no longer counted as failures in the summary.

## [0.3.0] — Browser-driven Choice claim

### Added
- **`--browser-claim`** — drives the actual `/membership/<slug>` membership pages in Chromium. For each Choice/Monthly month with unclaimed games, finds each card on the page, clicks "GET GAME ON STEAM" in the modal, waits for Humble to allocate the key, extracts it. Catches the cases the API path can't see (legacy "pick N of M" months where unselected games never appear in your order JSON).
- **`--membership-only SLUG`** — restrict `--browser-claim` to one membership page. Useful for testing.
- New module `humble_bundle_keys.browser_choice` with `BrowserChoiceClaimer`, `derive_membership_slug`, plus DOM-selector constants derived from a captured diagnose bundle.

## [0.2.7] — Choice typo + categorization

### Fixed
- Choice keytype regex now matches Humble's real-world `_hoice_` typo (e.g. `road96_europe_hoice_steam` is genuinely missing a `c`).

### Added
- `categorize_keytype()` — labels each silent-no-key tpk as one of `choice` / `monthly` / `freegame` / `keyless` / `softwarebundle` / `voucher` / `bundle` / `other` so the run summary tells users at a glance which holdouts are recoverable vs structurally manual.

## [0.2.6] — Silent-no-key diagnostics

### Added
- Run summary now lists each silent-no-key tpk's title + `tpk.machine_name` + `order.machine_name` (first 10 shown, ellipsis for the rest). Makes it possible to refine pattern detection without a full diagnose run.

## [0.2.5] — Auto-headed for reveals + anchor-page healing + silent-no-key signal

### Fixed
- **Anchor page heals when navigation context is lost.** A run that worked otherwise had one entry fail with `Page.evaluate: Execution context was destroyed, most likely because of a navigation`. Both `ApiScraper._get_anchor_page` and `ChoiceClaimer._get_anchor_page` now check the page's URL each call, re-navigate to humblebundle.com if it's drifted off-origin, and fall back to a fresh page if re-navigation fails.

### Changed
- **`humble-bundle-keys` now auto-flips to `--no-headless` when the run will mutate state** (i.e. `--reveal` and/or `--claim-choice`, when not in `--dry-run`). Verified via 0.2.4: `--headless` produces 0 reveals and 167 Cloudflare 403s; `--no-headless` produces 144 reveals and 2 errors. The fix is structural — Cloudflare's bot management rejects state-changing POSTs from headless Chromium even when the SPA itself works fine. Users who really want headless can pass `--no-reveal --dry-run` together.

### Added
- New stat `keys_silent_no_response` — counts reveal calls that returned 2xx but didn't yield a key. The summary surfaces them with a hint that those are likely Humble Choice subscription games that need the two-step `--claim-choice` flow rather than the direct redeemkey path.

## [0.2.4] — Bypass Cloudflare bot detection on POSTs

### Fixed
- **All `/humbler/redeemkey` and `/humbler/choosecontent` POSTs were being 403'd by Cloudflare.** Cloudflare fingerprints incoming HTTP/2 + TLS handshakes and was flagging Playwright's `APIRequestContext` as bot traffic. We now route POSTs through the actual browser via `page.evaluate("fetch(...)")` — Cloudflare sees a real Chrome request from the same origin with normal cookies, lets it through. GETs continue to use `APIRequestContext` since they don't trigger the challenge. Diagnosed from a 0.2.3 run that returned `<!DOCTYPE html>... <html class="no-js ie6 oldie">` (the Cloudflare challenge template) on every reveal attempt.
- New module `humble_bundle_keys._browser_fetch` with a single helper `post_form_in_browser(page, url, body, ...)` shared between `ApiScraper` and `ChoiceClaimer`.
- Both scrapers now lazily open an "anchor page" navigated to humblebundle.com on first POST, and close it when scraping ends.

### Added
- 6 tests in `tests/test_browser_fetch.py` for the JS payload shape, header construction, and 4xx response handling.

## [0.2.3] — Surface reveal errors

### Improved
- Reveal errors are now logged at WARNING level (so `-v` exposes them) and the run summary prints the first 5 errors verbatim. Previously the count was visible but the messages required a re-run.

## [0.2.2] — Reveal headers + stable merge identity

### Fixed
- **`api.py::_reveal` now sends the same headers Humble's frontend uses** for `/humbler/redeemkey` calls: `X-Requested-With: XMLHttpRequest`, `Accept: application/json, text/javascript, */*; q=0.01`, and `Referer: https://www.humblebundle.com/home/keys`. Without `X-Requested-With`, Humble's backend appears to reject the call (acts as a soft anti-CSRF check). Fixes 0.2.1's "0 keys revealed, 167 errors" symptom — we were now making the calls (post-keyindex-fix) but they were being rejected.
- **`exporter.merge_with_existing` now uses a stable identity** (`humble_url` + `game_title` + `platform`) instead of `(game_title, bundle_name, platform)`. Earlier versions extracted `bundle_name` from the wrong API field, leaving it blank in older CSVs; merging an old CSV with a freshly-extracted run was producing duplicate rows when the bundle_name went from "" to (e.g.) "August 2019 Humble Monthly". Existing rows now collapse correctly even when the bundle_name was blank.

### Improved
- 4XX responses from `/humbler/redeemkey` now include up to 200 chars of the response body in the error message — surfaces server-provided rejection reasons in the run summary.

## [0.2.1] — Critical reveal fix

### Fixed
- **`humble_bundle_keys.api.ApiScraper._reveal` now uses the correct field name** for `keyindex` on order tpks. Humble's API uses `keyindex` (one word); we were reading `key_index` (with underscore), which always returned `None`, causing the precondition to silently bail on every single unclaimed tpk. Verified against captured production data: the old code would have called `/humbler/redeemkey` for 0 of 167 unclaimed tpks; the new code will call it for all 167. **This is why prior runs reported "0 keys revealed" despite many unclaimed games.**
- `humble_bundle_keys.choice.ChoiceClaimer.claim_one` had the same bug; also fixed.
- `humble_bundle_keys.api._extract_tpk` now reads `bundle_name` from the actual location (`order.product.machine_name` / `order.product.human_name`) instead of the root level, where those fields don't exist. Falls back to root for tolerance.
- `humble_bundle_keys.choice.looks_like_choice_order` now reads `product.category=="subscriptioncontent"` and `product.machine_name` (the real shape) instead of the root, and explicitly rejects legacy Humble Monthly orders (those use Flow A directly, not the two-step claim).

### Changed
- Broadened the Choice keytype regex to match all observed real-world patterns: `_choice_steam` (no modifier), `_row_choice_steam`, `_naeu_choice_steam` (regional), `_choice_epic_keyless` (multi-word platform). Previously only matched `_row_choice_<word>`.

## [0.2.0] — Humble Choice claim support

### Added
- **`--claim-choice` flag** — drives the two-step `POST /humbler/choosecontent` + `POST /humbler/redeemkey` flow that Humble's frontend uses behind "GET GAME ON STEAM" on `/membership/<month>` pages. Off by default. Includes `--max-claims` (default 25), `--claim-delay-s` (default 3.0), and a `--yes` confirmation skip for non-interactive use. See `docs/CHOICE_CLAIM_SPEC.md` for the discovered API contract.
- New module `humble_bundle_keys.choice` with the `ChoiceClaimer` class plus pure helpers (`is_choice_keytype`, `short_id_for_keytype`, `looks_like_choice_order`, `unclaimed_choice_tpks`, `build_choosecontent_body`, `build_redeemkey_body`, `extract_revealed_key`).
- `humble-bundle-keys diagnose --membership-page <slug>` — captures sanitised diagnostic artifacts of the Choice page interaction, with PII / keys / session tokens redacted. Reuses the existing browser window and supports an Enter-to-stop completion signal in the terminal.
- Diagnose XHR capture broadened to all of `humblebundle.com` (excluding static assets), and now records request method, headers, and body alongside the response. Sensitive headers (Cookie, Set-Cookie, Authorization, CSRF-Prevention-Token, X-CSRF-Token, X-XSRF-Token) are stripped before write.
- `tests/fixtures/choice_claim/` — sanitised live captures of the four wire calls behind one "GET GAME ON STEAM" click, used as test fixtures.
- 17 new tests (8 redaction + 9 Choice-flow) on top of the existing 39.

### Changed
- `ApiScraper` now exposes a `.orders` list of fetched order JSON blobs so the Choice claim phase can reuse them without re-fetching.
- `_run_scraper` returns a 3-tuple `(rows, stats, api_or_none)` so callers can chain into the Choice claim phase.

### Fixed
- `humble-bundle-keys diagnose --membership-page` previously opened a second browser window and could miss a closed-tab event. Now reuses the existing page (one window only) and adds an Enter-to-stop signal as the primary completion path.

## [0.1.0] — initial release

### Added
- Initial release.
- Persisted-session auth: first run opens a real browser for login, subsequent runs are headless.
- `HUMBLE_SESSION_COOKIE` env-var auth as a CI-friendly alternative.
- DOM scraper with multiple selector fallbacks for resilience.
- JSON API scraper using Humble's private `/api/v1/order` endpoints.
- `--scraper {auto,api,dom}` flag — `auto` tries the API first and falls back to DOM if the response shape is unrecognised.
- `humble-bundle-keys diagnose` subcommand: read-only capture run that produces a sanitised `safe-to-share.zip` for debugging selector or API drift, with PII stripped (keys → `REDACTED-KEY`, emails → `REDACTED@example.com`, gamekey URL params → `REDACTED-GAMEKEY`).
- `humble-bundle-keys logout` subcommand: deletes the saved session.
- `--merge` mode preserves keys revealed in previous runs even if a fresh extract misses them.
- Rich CSV output: `game_title, platform, key, bundle_name, bundle_date, redemption_deadline, redeemed_on_humble, os_support, humble_url`.
- 39 unit tests covering parsers, exporter, API parsing, and the diagnose sanitiser.
- CI workflow on Python 3.10/3.11/3.12; release workflow with PyPI trusted publishing.
