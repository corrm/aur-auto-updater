# AUR Auto-Updater

## Architecture

- **Package types**: `debian` (extract .deb), `appimage` (AppImage), `binary` (extracted tar/zip), `pypi`, `npm`, `actions` (compose reusable build steps)
- **Templates**: `templates/*.PKGBUILD.j2`
- **Actions**: `actions/*.yaml` — reusable, parameterized build steps (GitHub-Actions-style) for `type: actions`
- **Package configs**: `packages/*.yaml`
- **Schema**: `schema/package.schema.json`

## Actions (type: actions)

For source projects with no releases (clone → build → install). A package lists ordered
`steps`; each `uses` an action from `actions/<name>.yaml` and passes `with` params.
`scripts/actions.py` resolves inputs and renders `templates/actions.PKGBUILD.j2`. Paired
with the `git` upstream provider (tracks a branch head → VCS pkgver, sources use `SKIP`
checksums). Example: `packages/3dgenstudio-git.yaml`. Tests: `tests/test_actions.py`.

An action file (`actions/*.yaml`, schema `schema/action.schema.json`) declares:

- `inputs` — each input is either a scalar default (`ref: HEAD`; `null` = required) or an
  explicit spec: `{default, required, choices, type, description}`. `choices` and `type`
  (`string`/`number`/`boolean`/`array`) are enforced at render time.
- `makedepends` / `depends` / `sources` / `noextract` — contributed to the package (deduped, Jinja-templated).
  `source_checksums` aligns with `sources`; omitting it uses `SKIP` (the norm for git sources).
- `pkgver` / `prepare` / `build` / `package` — Jinja-templated bash appended to that PKGBUILD phase.
- `render()` also exposes `download_url` and `checksum` from the upstream fetch, so an
  `archive-source` step can package a release tag tarball with a real SHA256 checksum while
  the git provider keeps using `SKIP`. A `github` upstream with no `asset_regex` tracks the
  latest release tag and yields its generated source archive URL.
- `outputs` — named Jinja strings published as `steps['<id>'].outputs.<name>` for later steps
  to reference in their `with:` values. A step's id defaults to its `uses` name; set `id:` to
  disambiguate. Unknown references are a hard error (StrictUndefined), not a silent empty string.

Each step (GitHub-Actions-inspired) supports:

- `uses:` a reusable action **or** `run:` inline bash (exactly one). A `run:` step appends
  bash to `phase:` (`prepare`/`build`/`package`, default `build`) — no action file needed.
- `name:` — label emitted as a `# comment` above the step's bash in the PKGBUILD.
- `if:` — Jinja expression; the step is skipped when falsy (e.g. `if: "arch[0] == 'x86_64'"`).
  Expressions see `pkgname`, `pkgver`, `arch`, and `steps` (prior outputs).
- `env:` — `KEY: value` map exported before the step's bash (per phase, since phase functions
  are separate shell scopes).
- `id:` / `with:` — as above.

`scripts/validate.py` checks packages against `package.schema.json`, actions against
`action.schema.json`, and dry-runs every `type: actions` package through the engine so
rule violations (bad choice, wrong type, missing/unknown input, unknown action, `if`/`run`
misuse) fail CI.

Outputs are render-time only (values known while generating the PKGBUILD). Build-time shell
outputs (values computed *during* makepkg and passed between phases) are intentionally not
implemented — no action needs them, and it would force a temp-file protocol + auto-sourced
preamble into every phase. Add a `$srcdir/.actions-outputs` sourced-preamble convention if one
ever does.

## Key Commands

```bash
# Run sync locally (ALWAYS use uv run)
uv run python scripts/run_all.py

# Report what sync would publish, without downloading or publishing (PR check)
uv run python scripts/run_all.py --dry-run

# Validate YAML packages (ALWAYS use uv run)
uv run python scripts/validate.py

# Run tests (ALWAYS use uv run)
uv run pytest tests/ -v
```

## Scripts Structure

- `run_all.py` - Main orchestrator (entry point)
- `build.py` - Build packages from YAML config (includes state + template logic)
- `aur.py` - AUR repository operations
- `makepkg_wrapper.py` - Makepkg wrapper
- `upstream.py` - Fetch upstream versions (GitHub, Debian)
- `validate.py` - Validate YAML against schema
- `template.py` - Re-exports from build (backwards compat)

## AUR Packaging Rules

AUR maintainers review the packaging diff between releases, so an upstream version bump
must only change `pkgver` and the checksum lines.

- **Version-symbolic sources**: `source` URLs and filenames use `${pkgver}`, never a
  literal version:
  `source_x86_64=("${url}/releases/download/v${pkgver}/${_appimage_x86_64}")`.
  `render_pkgbuild` rewrites an exact pkgver in fetched URLs/names to `${pkgver}`; a tag
  whose characters differ from Arch pkgver (hyphens normalised to dots) stays concrete
  rather than producing a dead URL.
- **`filename::` only when names differ**: makepkg saves a source under the URL basename.
  A `filename::` prefix is emitted only when the desired source name is not that basename
  (e.g. `superset-${pkgver}-x86_64.AppImage::…/Paradev-x86_64.AppImage`).
- **Per-arch sources for multi-arch packages**: any `type: binary` or `type: appimage`
  package with more than one `arch` resolves one asset per architecture and emits
  `source_$CARCH`/`sha256sums_$CARCH` (never one shared source that installs x86_64 on
  aarch64). Architecture-independent types (debian `_all`, pure-python pypi) keep one source.
- **`install_files` destinations include the filename**: `dest` is a full file path
  (`/usr/share/licenses/${pkgname}/LICENSE`), not a directory. The schema rejects a
  trailing `/`.
- **No manual tar extraction**: makepkg extracts tar sources automatically, so
  `type: binary` with `extract: tar` emits no `prepare()`/`tar -xf`; only `extract: zip`
  keeps an `unzip` prepare.

## Workflows

- `aur-autosync`: the only publishing path. Runs every 6 hours, on manual dispatch, or on a push
  to `main` that touches `packages/*.yaml` — builds and publishes to AUR. The push trigger is
  branch-restricted to `main` and pull requests never run this workflow, so an unreviewed branch
  can never publish under our name (the deploy key only ever exists on these runs).
- `pr-dry-run`: read-only pull-request check. Runs `scripts/run_all.py --dry-run
  --changed-since origin/<base>`: reads the upstream version, the AUR RPC and the live PKGBUILD,
  prints the packaging diff, and reports what merging would publish — nothing is downloaded and
  nothing is published. The scope is the `packages/*.yaml` the PR touched, or every package when
  the render engine (`scripts/`, `templates/`, `actions/`, `schema/`) changed.
- `validate-packages`: Validates YAML configs against schema
- `Run Tests`: Runs unit tests on `scripts/` and `tests/` changes

## Critical Gotchas

1. **ALWAYS use `uv run`** for all Python commands - the project uses uv for dependency management
2. **makepkg as non-root**: Uses `builder` user to avoid makepkg refusing to run as root
3. **Tag parsing**: Regex `^[a-zA-Z_-]*v?` strips prefixes like `desktop-v`, `release-`, `v`
4. **Version format**: Replace `-` and `:` with `.` for valid Arch pkgver
5. **noextract order**: Must define `_appimage` variable BEFORE `noextract` line in template
6. **extract_method**: Supports `ar` (default), `dpkg`, `bsdtar` - adds dpkg to makedepends automatically if used
7. **Default arch mapping**: Some releases use `amd64`/`arm64`, Arch uses `x86_64`/`aarch64`. The system tries original arch first, then falls back to mapped if no asset matches. GitHub provider gets SHA256 from API - no download needed!
8. **Update detection (no needless clone)**: `build()` decides whether to publish via two gates — (1) local `state/*.json` match, then (2) the AUR RPC API (`aur.current_version()`, `https://aur.archlinux.org/rpc/v5/info`), which is authoritative and clone-free. A package already at the target pkgver is skipped even if its state file is missing/stale, so the AUR repo is only cloned when there's a real update. The build's decision (created vs updated) is threaded into `publish()` as `is_new`, so the publish step no longer re-derives existence over SSH.
   Comparing *packaging* (not just the version) needs the live PKGBUILD, which `aur.remote_pkgbuild()` reads from cgit. cgit serves a cached copy that can lag the AUR git repo behind a publish (measured at 13+ minutes), and a stale copy is indistinguishable from a real packaging change — so the text is verified against the RPC metadata (`Version` + `Depends`) and re-read from `https://aur.archlinux.org/<pkg>.git` (anonymous HTTPS, depth-1 clone) when they disagree. `--dry-run` honours the same check, otherwise the PR report over-reports.
9. **Transient AUR failures (maintenance/outage)**: All network-bound git ops (`ls-remote`/`clone`/`pull`/`push`) retry transient errors up to 3× with backoff via `aur._git_run_with_retry` (deterministic errors like `permission denied`/`not found` fail fast). `publish()` reuses the build step's RPC-authoritative created/updated decision (`is_new`) instead of re-deriving existence over SSH, and `exists()` raises `AurUnavailableError` on unreachable/AUR-down instead of guessing "new package".
10. **Multi-arch sources**: with more than one `arch`, a `type: binary` or `type: appimage` package resolves the release asset for *each* architecture (`fetch_arch_sources`) and the template emits `source_$CARCH`/`sha256sums_$CARCH` plus, for AppImages, a `case "${CARCH}"` that selects `_appimage`. A single shared source would install — and run — the x86_64 build on aarch64. In this mode `appimage_name` is ignored (the filename comes from the matched asset, with `${pkgver}` re-symbolised), `arch_map` still applies, and an architecture whose asset is missing fails the package instead of publishing the wrong binary. The first `arch` entry supplies the package version; all architectures must resolve to the same release.

## Package YAML Structure

```yaml
pkgname: pkg-name
type: debian | appimage | binary
arch: [x86_64]
pkgdesc: Description
url: https://...
depends: []
makedepends: []
options: []
conflicts: []
upstream:
  provider: github | url
  repo: owner/repo  # for github
  url: http://...   # for url
  asset_regex: ".*AppImage$"  # for github
  extract: tar | zip | none  # for binary type - extracts compressed downloads

# For debian type:
debian:
  extract_method: ar | dpkg | bsdtar

# For appimage type:
appimage:
  appimage_name: "${pkgver}.AppImage"  # ignored when arch lists several (per-asset names win)
  binary_name: myapp
  desktop: true
  icons: true

# For binary type (extracted tar/zip):
binary:
  binary_name: myapp
```

## Testing

Tests are in `tests/test_core.py` - run with:
```bash
uv run pytest tests/ -v
```

## Dependencies

- Python packages via `uv`: pytest, pyyaml, requests, jsonschema, jinja2
- Arch packages: git, base-devel, openssh

## Lessons Learned (Common Issues)

1. **Empty arrays in templates**: Always wrap `makedepends`, `options`, etc. in `{% if ... %}` to avoid emitting empty arrays
2. **Extra blank lines**: Use Jinja2 whitespace control (`{%-` and `-%}`) to trim unnecessary newlines
3. **Arch mapping fallback**: When GitHub asset uses different naming than Arch (e.g., amd64 vs x86_64), the system tries mapped value first, then falls back to original arch value if no asset matches
4. **noextract syntax**: Use `noextract=("${_appimage}")` with quotes, not `noextract=()` which is incorrect