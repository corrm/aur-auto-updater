#!/usr/bin/env python3
"""Build AUR packages from configuration files."""
from __future__ import annotations

import difflib
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import requests  # type: ignore[import-untyped]
import yaml  # type: ignore[import-untyped]
from jinja2 import Template  # type: ignore[import-untyped]

from upstream import fetch
import aur


def select_template(cfg: dict[str, Any]) -> str:
    if cfg["type"] == "appimage":
        return "templates/appimage.PKGBUILD.j2"
    if cfg["type"] == "debian":
        return "templates/debian.PKGBUILD.j2"
    if cfg["type"] == "pypi":
        return "templates/pypi.PKGBUILD.j2"
    if cfg["type"] == "npm":
        return "templates/npm.PKGBUILD.j2"
    if cfg["type"] == "binary":
        return "templates/binary.PKGBUILD.j2"
    raise RuntimeError("Unknown package type")


def default_state(pkgname: str) -> dict[str, Any]:
    return {
        "pkgname": pkgname,
        "last_version": None,
        "last_asset_id": None,
        "last_commit_sha": None,
        "last_updated": None,
        "last_success": False,
        "last_error": None,
        "retry_count": 0
    }


def load_state(path: str, pkgname: str) -> dict[str, Any]:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):
        return default_state(pkgname)
    return json.load(open(path))


def save_state(path: str, state: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    state["last_updated"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    json.dump(state, open(path, "w"), indent=2)


def _process_shell_wrapper(cfg: dict[str, Any]) -> dict[str, str] | None:
    if not cfg:
        return None
    name = cfg.get("name", "")
    entry = cfg.get("entry", "")
    interpreter = cfg.get("interpreter", "bun")
    if not name or not entry:
        return None
    content = f'#!/bin/bash\nexec {interpreter} run {entry} "$@"'
    return {"name": name, "content": content}


def sha256(url: str) -> str:
    """Calculate SHA256 checksum of a downloadable file.

    Args:
        url: URL to download

    Returns:
        Hexadecimal SHA256 checksum string

    Raises:
        requests.RequestException: If download fails
    """
    print(f"  [Checksum] Downloading for SHA256: {url}")
    r = requests.get(url, timeout=120, stream=True)
    r.raise_for_status()

    hasher = hashlib.sha256()
    total_size = int(r.headers.get('content-length', 0))
    downloaded = 0

    for chunk in r.iter_content(chunk_size=8192):
        if chunk:
            hasher.update(chunk)
            downloaded += len(chunk)
            # Show progress for large files
            if total_size > 0 and downloaded % (10 * 1024 * 1024) < 8192:
                percent = (downloaded / total_size) * 100
                print(f"  [Checksum] Progress: {downloaded // (1024*1024)}MB / {total_size // (1024*1024)}MB ({percent:.1f}%)")

    checksum = hasher.hexdigest()
    print(f"  [Checksum] SHA256: {checksum}")
    return checksum


def _asset_filename(url: str) -> str:
    """Name makepkg saves a downloaded source as: the part before ``::``."""
    return unquote(urlparse(url).path.rsplit("/", 1)[-1])


def _symbolize_version(text: str, pkgver: str) -> str:
    """Replace a literal version with ``${pkgver}`` so only pkgver/sums move on a bump.

    Only an exact match is rewritten. A tag whose characters differ from the Arch pkgver
    (e.g. upstream ``v0.10.0-ada.2`` normalised to ``0.10.0.ada.2``) stays concrete
    because substituting pkgver there would point at a nonexistent URL.
    """
    if not pkgver:
        return text
    return text.replace(pkgver, "${pkgver}")


def _symbolize_url(url: str, pkgver: str, pkg_url: str = "") -> str:
    """Version-symbolic URL, reusing the PKGBUILD's ``${url}`` when it is the prefix."""
    sym_url = _symbolize_version(url, pkgver)
    base = pkg_url.rstrip("/")
    if base and sym_url.startswith(base + "/"):
        return "${url}" + sym_url[len(base):]
    return sym_url


def _source_entry(url: str, pkgver: str, name: str | None = None,
                  arch: str | None = None, pkg_url: str = "") -> dict[str, Any]:
    """Build a source entry: version-symbolic URL, and ``filename::`` only when needed.

    makepkg saves a source under the URL's basename, so a ``filename::`` prefix is
    redundant when that basename already is the desired source name.
    """
    sym_url = _symbolize_url(url, pkgver, pkg_url)
    basename = _asset_filename(sym_url)
    url_prefix = sym_url.rsplit("/", 1)[0] + "/" if "/" in sym_url else ""
    if name is None:
        return {"url": sym_url, "url_prefix": url_prefix, "name": basename, "prefix": False}
    sym_name = _symbolize_version(name, pkgver)
    compare_name = sym_name.replace("${arch}", arch or "")
    return {"url": sym_url, "url_prefix": url_prefix, "name": sym_name,
            "prefix": compare_name != basename}


def fetch_arch_sources(cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Resolve the release asset for every architecture the package declares.

    makepkg selects ``source_$CARCH``/``sha256sums_$CARCH`` per build, so a multi-arch
    binary or AppImage needs one download per architecture. A single shared source would
    install (and run) the x86_64 build on aarch64.
    """
    sources: dict[str, dict[str, Any]] = {}
    for arch in cfg["arch"]:
        result = fetch({**cfg, "arch": [arch]})
        tag, url, asset_id, upstream_sha256 = result if len(result) == 4 else (*result, None)
        name = _asset_filename(url)
        if tag and tag in name:
            # Keep the version symbolic in the PKGBUILD so diffs stay readable.
            name = name.replace(tag, "${pkgver}")
        sources[arch] = {
            "url": url,
            "name": name,
            "sha256": upstream_sha256,
            "asset_id": asset_id,
            "tag": tag,
        }

    tags = {s["tag"] for s in sources.values()}
    if len(tags) != 1:
        raise RuntimeError(f"architectures resolved to different releases: {sorted(tags)}")
    return sources


def render_pkgbuild(
    cfg: dict[str, Any],
    pkgver: str,
    pkgrel: int,
    download_url: str,
    checksum: str,
    arch_sources: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Render a package's full PKGBUILD text (pure — no writing, no state, no network).

    Dispatches to the actions engine for ``type: actions``, otherwise renders the
    per-type Jinja template. Kept side-effect free so it can be called both to compare
    against the AUR's live PKGBUILD and to produce the final artifact.
    """
    pkg_url = cfg.get("url", "")
    source_url = _symbolize_url(download_url, pkgver, pkg_url)
    if cfg["type"] == "actions":
        from actions import render as render_actions
        return render_actions(cfg, pkgver, pkgrel, download_url=source_url, checksum=checksum)

    project_root = Path(__file__).parent.parent
    tmpl_path = select_template(cfg)
    if not Path(tmpl_path).is_absolute():
        tmpl_path = project_root / tmpl_path
    tmpl = Template(Path(tmpl_path).read_text())

    debian_config = cfg.get("debian", {})
    appimage_config = cfg.get("appimage", {})
    binary_config = cfg.get("binary", {})
    arch = cfg.get("arch") or ["x86_64"]
    appimage_name = _symbolize_version(
        appimage_config.get("appimage_name", f"{appimage_config.get('binary_name', 'app')}.AppImage"),
        pkgver,
    )
    source_entry = _source_entry(download_url, pkgver, appimage_name, arch[0], pkg_url)
    source_url = source_entry["url"]
    enriched_arch_sources: dict[str, dict[str, Any]] = {}
    for arch_name, src in (arch_sources or {}).items():
        enriched_arch_sources[arch_name] = {
            **src,
            **_source_entry(src["url"], pkgver, src.get("name"), arch_name, pkg_url),
            "sha256": src.get("sha256") or "SKIP",
        }

    cfg_copy = {k: v for k, v in cfg.items() if k not in ("pypi", "npm", "appimage", "debian", "binary", "upstream", "install_files", "systemd_service", "shell_wrapper")}
    for key in ("depends", "makedepends", "options", "conflicts", "provides"):
        cfg_copy.setdefault(key, [])
    return tmpl.render(
        **cfg_copy,
        pkgver=pkgver,
        pkgrel=pkgrel,
        download_url=download_url,
        source_url=source_url,
        source_url_prefix=source_entry["url_prefix"],
        source_prefix=source_entry["prefix"],
        sha256=checksum,
        debian_config=debian_config,
        deb_version=debian_config.get("deb_version", ""),
        extract_method=debian_config.get("extract_method", "ar"),
        appimage_name=appimage_name,
        binary_name=cfg.get("npm", {}).get("binary_name", "") or appimage_config.get("binary_name", "") or binary_config.get("binary_name", ""),
        desktop=appimage_config.get("desktop", False),
        icons=appimage_config.get("icons", False),
        package_manager=(cfg.get("pypi", {}) or {}).get("package_manager", "pip") if cfg.get("type") == "pypi" else (cfg.get("npm", {}) or {}).get("package_manager", "npm"),
        pypi_name=cfg.get("upstream", {}).get("pypi_name", ""),
        npm_name=cfg.get("upstream", {}).get("npm_name", ""),
        _pypi_name=cfg.get("upstream", {}).get("pypi_name", cfg.get("pkgname", "")),
        install_files=cfg.get("install_files", []),
        systemd_service=cfg.get("systemd_service", ""),
        extract=(cfg.get("upstream", {}) or {}).get("extract", "none"),
        arch_sources=enriched_arch_sources,
    )


def _pkgbuild_signature(text: str) -> str:
    """Normalize a PKGBUILD for change detection: drop pkgrel/checksum lines and blanks.

    Two PKGBUILDs with the same signature package the same thing — only pkgrel or the
    source checksum differs, which never on its own warrants a republish.
    """
    skip = ("pkgrel=", "sha256sums", "sha512sums", "b2sums", "md5sums")
    return "\n".join(
        s for s in (line.strip() for line in text.splitlines())
        if s and not s.startswith(skip)
    )


def _print_pkgbuild_diff(pkgname: str, live: str, would: str) -> None:
    """Print what a republish would actually change, as a unified diff.

    Compared on the normalized signature (pkgrel/checksum lines excluded), so an
    unchanged package shows nothing and a real packaging change is reviewable.
    """
    diff = difflib.unified_diff(
        _pkgbuild_signature(live).splitlines(),
        _pkgbuild_signature(would).splitlines(),
        fromfile=f"aur/{pkgname}/PKGBUILD (live)",
        tofile=f"{pkgname} (would publish)",
        lineterm="",
    )
    for line in diff:
        print(f"         {line}")


def _split_version(version: str) -> tuple[str | None, int]:
    """Split an AUR 'pkgver-pkgrel' string into (pkgver, pkgrel int). Defaults pkgrel=1."""
    if not version:
        return None, 1
    if "-" in version:
        ver, rel = version.rsplit("-", 1)
        try:
            return ver, int(rel)
        except ValueError:
            return ver, 1
    return version, 1


def build(pkgfile: str, dry_run: bool = False) -> dict[str, str] | None:
    """Build a package from configuration file.

    Args:
        pkgfile: Path to YAML package configuration file
        dry_run: Report what would be published without downloading sources,
            writing local state, or touching the AUR. Used by PR checks.

    Returns:
        Dictionary with 'pkgname' and 'status'/'error' keys, or None if no update needed

    Raises:
        FileNotFoundError: If config file doesn't exist
        yaml.YAMLError: If config file is invalid YAML
    """
    print(f"\n{'='*60}")
    print(f"[BUILD] Processing: {pkgfile}{' (DRY RUN)' if dry_run else ''}")
    print(f"{'='*60}")

    cfg = yaml.safe_load(Path(pkgfile).read_text())
    pkgname = cfg["pkgname"]

    print(f"[{pkgname}] Package name: {pkgname}")
    print(f"[{pkgname}] Type: {cfg.get('type', 'unknown')}")

    project_root = Path(__file__).parent.parent
    state_path = project_root / "state" / f"{pkgname}.json"
    state = load_state(str(state_path), pkgname)

    # Determine if this is truly a new package
    last_version = state.get("last_version")

    if last_version is not None:
        print(f"[{pkgname}] 📦 Last known version: {last_version}")

    try:
        # A multi-arch binary or AppImage is one release asset per architecture; resolve
        # them all and treat the first (the primary architecture) as the package version.
        arch_sources = (
            fetch_arch_sources(cfg)
            if cfg.get("type") in ("appimage", "binary") and len(cfg.get("arch") or []) > 1
            else None
        )
        if arch_sources:
            primary = arch_sources[cfg["arch"][0]]
            tag, url, asset_id, upstream_sha256 = (
                primary["tag"], primary["url"], primary["asset_id"], primary["sha256"]
            )
        else:
            fetch_result = fetch(cfg)
            # Handle both 3-tuple (old) and 4-tuple (new with sha256)
            if len(fetch_result) == 4:
                tag, url, asset_id, upstream_sha256 = fetch_result
            else:
                tag, url, asset_id = fetch_result
                upstream_sha256 = None

        print(f"[{pkgname}] 🌐 Fetched upstream version: {tag}")
        print(f"[{pkgname}] 🔗 Download URL: {url}")

        # Target pkgver (Arch cannot contain hyphens/colons/slashes/whitespace).
        pkgver = (tag or "0").replace("-", ".").replace(":", ".")

        project_root = Path(__file__).parent.parent
        outdir = project_root / "build" / pkgname

        # Render what we WOULD publish (pkgrel/checksum-agnostic) to get a comparable
        # signature. Cheap — no source download happens for this comparison render.
        compare = render_pkgbuild(cfg, pkgver, 1, url, upstream_sha256 or "SKIP", arch_sources)
        sig = _pkgbuild_signature(compare)

        # Authoritative, clone-free decision from what the AUR actually has (RPC for the
        # version, cgit for the live PKGBUILD — no clone, no local-state dependence):
        #   not published          -> create (pkgrel 1)
        #   published, identical    -> skip (covers unchanged -git/VCS packages)
        #   published, differs:
        #       same pkgver         -> packaging changed: bump pkgrel (republish the fix)
        #       new pkgver          -> upstream update: pkgrel 1
        aur_ver, aur_rel, in_aur, live = None, 1, False, None
        try:
            aur_data = aur.info(pkgname)
            if aur_data:
                in_aur = True
                aur_ver, aur_rel = _split_version(aur_data.get("Version", ""))
                live = aur.remote_pkgbuild(pkgname, rpc_info=aur_data)
        except Exception as e:
            print(f"[{pkgname}] ⚠️  AUR check failed ({e}); treating as needing publish")

        if in_aur and live is not None and _pkgbuild_signature(live) == sig:
            print(f"[{pkgname}] ✅ AUR already up to date at {aur_ver}-{aur_rel} - skipping (no clone)")
            if not dry_run:
                state.update({"last_version": tag, "last_success": True, "last_error": None})
                save_state(state_path, state)
            return None

        is_new_package = not in_aur
        if not in_aur:
            pkgrel = 1
            print(f"[{pkgname}] ✨ NEW PACKAGE - Will be created ({pkgver})")
        elif aur_ver == pkgver:
            pkgrel = aur_rel + 1
            print(f"[{pkgname}] 🩹 Same version {pkgver}, packaging changed → pkgrel {aur_rel} → {pkgrel}")
        else:
            pkgrel = 1
            print(f"[{pkgname}] 🔄 VERSION CHANGE: {aur_ver} → {pkgver}")

        if live is not None:
            print(f"[{pkgname}] 📝 Packaging diff vs AUR:")
            _print_pkgbuild_diff(pkgname, live, compare)

        # Real checksum (download only now that we know we're publishing). Every
        # architecture of a multi-arch package has its own source to checksum.
        if arch_sources is not None:
            for arch, src in arch_sources.items():
                if src["sha256"]:
                    continue
                if dry_run:
                    src["sha256"] = "SKIP"
                else:
                    print(f"[{pkgname}] 📥 Calculating SHA256 checksum ({arch})...")
                    src["sha256"] = sha256(src["url"])
            checksum = arch_sources[cfg["arch"][0]]["sha256"]
            if dry_run:
                print(f"[{pkgname}] 🧪 DRY RUN - not downloading sources, not publishing")
        elif dry_run:
            checksum = upstream_sha256 or "SKIP"
            print(f"[{pkgname}] 🧪 DRY RUN - not downloading sources, not publishing")
        elif upstream_sha256:
            checksum = upstream_sha256
        else:
            print(f"[{pkgname}] 📥 Calculating SHA256 checksum...")
            checksum = sha256(url)

        print(f"[{pkgname}] 🎨 Rendering PKGBUILD (pkgrel={pkgrel})...")
        rendered = render_pkgbuild(cfg, pkgver, pkgrel, url, checksum, arch_sources)

        os.makedirs(outdir, exist_ok=True)
        pkgbuild_path = outdir / "PKGBUILD"
        Path(pkgbuild_path).write_text(rendered)
        print(f"[{pkgname}] ✅ Generated PKGBUILD at: {pkgbuild_path}")

        print(f"[{pkgname}] 📄 PKGBUILD preview (first 10 lines):")
        for line in rendered.split('\n')[:10]:
            print(f"         {line}")

        if dry_run:
            print(f"[{pkgname}] 🧪 DRY RUN - local state left untouched")
        else:
            state.update({
                "last_version": tag,
                "last_asset_id": asset_id,
                "last_success": True,
                "last_error": None,
                "retry_count": 0
            })
            save_state(state_path, state)

        status = "created" if is_new_package else "updated"
        print(f"[{pkgname}] ✅ SUCCESS - Package {status.upper()} (version {tag}-{pkgrel})")
        return {"pkgname": pkgname, "status": status}

    except Exception as e:
        print(f"[{pkgname}] ❌ ERROR: {type(e).__name__}: {e}")
        import traceback
        print(f"[{pkgname}] 📋 Traceback:")
        for line in traceback.format_exc().split('\n'):
            print(f"         {line}")
        state["last_success"] = False
        state["last_error"] = str(e)
        state["retry_count"] += 1

        save_state(state_path, state)

        return {"pkgname": pkgname, "error": str(e)}