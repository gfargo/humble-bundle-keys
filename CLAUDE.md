# humble-bundle-keys

## After a large update: blog post and project page

When a release adds a feature or changes how the tool or the desktop app works
(a new minor version, or any release worth announcing, not a selector fix),
the work isn't done until it's written up:

1. **Write a blog post** on griffen.codes about what shipped. Follow the style
   guide, WordPress post ID 3774 (read it with the WordPress MCP tools).
   Take the facts from `CHANGELOG.md` and the wiki. Save it as a draft; the
   user publishes it.
2. **Update the project page**, https://griffen.codes/projects/humble-bundle-keys/:
   describe the new features, and refresh any screenshots the change made
   out of date. Screenshots must never show a real key or account email: use
   a made-up CSV.
3. **Once the post is published, link it** in the project page's footer
   section "Posts about it".

Ask the user before starting this, at the end of the release, so it isn't
forgotten. Both sites are edited through the WordPress MCP tools.

## Release checklist (for reference)

- Bump the version in `pyproject.toml` and `humble_bundle_keys/__init__.py`,
  turn `## [Unreleased]` in `CHANGELOG.md` into `## [X.Y.Z] — date`, commit
  `release: vX.Y.Z` to main and push the tag `vX.Y.Z`. The tag runs
  `release.yml` (PyPI and the GitHub release) and `desktop.yml` (the 14
  desktop packages plus a SHA256SUMS file).
- Update the wiki (gfargo/humble-bundle-keys.wiki) for user-visible changes.
- Redeploy the website (gfargo/humble-bundle-keys-www) so it reads the new
  version from PyPI.
- Then the blog post and project page above.
