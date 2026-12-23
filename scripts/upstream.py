#!/usr/bin/env python3
"""Fetch upstream version information for packages."""
from __future__ import annotations

import os
import re
import subprocess
import time
from typing import Any

import requests  # type: ignore[import-untyped]

# Default arch mapping: Arch names -> GitHub asset names
DEFAULT_ARCH_MAP = {
    "x86_64": "amd64",
    "aarch64": "arm64",
}


# GitHub API access: unauthenticated calls are limited to 60/hour per IP,
# which shared CI runner IPs exhaust quickly. GITHUB_TOKEN (provided by
# GitHub Actions) raises the limit to 5,000/hour.
_GITHUB_MAX_RETRIES = 3
_GITHUB_MAX_RETRY_WAIT = 60.0  # never wait longer than this for a limit reset


def _github_headers() -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _rate_limit_wait_seconds(response: Any) -> float | None:
    """Seconds until the GitHub rate limit resets, if the response says so."""
    reset = response.headers.get("X-RateLimit-Reset")
    if reset:
        try:
            return max(0.0, float(reset) - time.time())
        except ValueError:
            pass
    retry_after = response.headers.get("Retry-After")
    if retry_after:
        try:
            return max(0.0, float(retry_after))
        except ValueError:
            pass
    return None


def _github_get(url: str, timeout: float = 30) -> Any:
    """GET a GitHub API URL with auth headers and short rate-limit retry.

    Retries only when the response says the limit resets within
    _GITHUB_MAX_RETRY_WAIT seconds (secondary/abuse limits). A full hourly
    primary-limit reset fails fast with an actionable message.
    """
    headers = _github_headers()
    for attempt in range(_GITHUB_MAX_RETRIES + 1):
        r = requests.get(url, headers=headers, timeout=timeout)
        if r.status_code not in (403, 429):
            r.raise_for_status()
            return r
        if attempt < _GITHUB_MAX_RETRIES:
            wait = _rate_limit_wait_seconds(r)
            if wait is not None and wait <= _GITHUB_MAX_RETRY_WAIT:
                print(f"  [GitHub] ⏳ Rate limited; retrying in {wait:.0f}s")
                time.sleep(wait)
                continue
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        hint = "" if token else (
            " — set GITHUB_TOKEN (GitHub Actions provides it) to raise the "
            "unauthenticated 60/hour limit to 5000/hour"
        )
        raise RuntimeError(f"GitHub API rate limit exceeded for {url}{hint}")


def _match_asset_in_release(
    release: dict[str, Any],
    asset_regex: str,
    arch_values_to_try: list[str | None],
) -> tuple[str | None, str, int | None, str | None] | None:
    """Try to match an asset in a single release. Returns match tuple or None."""
    raw_tag = release["tag_name"]
    tag = re.sub(r'^[a-zA-Z_-]*v?', '', raw_tag).lstrip('-')

    for arch_value in arch_values_to_try:
        asset_regex_try = asset_regex
        if "${pkgver}" in asset_regex_try:
            asset_regex_try = asset_regex_try.replace("${pkgver}", tag)
        if arch_value:
            placeholder = "${arch}"
            if placeholder in asset_regex_try:
                asset_regex_try = asset_regex_try.replace(placeholder, arch_value)
            print(f"  [GitHub] 🔄 Trying arch: {asset_regex_try}")

        for a in release["assets"]:
            if re.match(asset_regex_try, a["name"]):
                sha256 = None
                digest = a.get("digest", "")
                if digest.startswith("sha256:"):
                    sha256 = digest[7:]
                print(f"  [GitHub] ✅ Matching asset: {a['name']}")
                return tag, a["browser_download_url"], a["id"], sha256

    return None


def github_release_source(repo: str) -> tuple[str, str, None, None]:
    """Latest GitHub release's source archive, for packages built from a tag tarball.

    Used when the upstream config has no ``asset_regex``: the release tag is the
    version and the generated tag archive is the source. GitHub does not report a
    digest for generated archives, so build() downloads and hashes it on publish.
    """
    print(f"  [GitHub] 📡 Fetching latest release tag from: {repo}")
    data = _github_get(f"https://api.github.com/repos/{repo}/releases/latest").json()
    raw_tag = data["tag_name"]
    tag = re.sub(r'^[a-zA-Z_-]*v?', '', raw_tag).lstrip('-')
    url = f"https://github.com/{repo}/archive/refs/tags/{raw_tag}.tar.gz"
    print(f"  [GitHub] 🏷️  Found tag: {raw_tag}")
    print(f"  [GitHub] 🔗 Source archive: {url}")
    return tag, url, None, None


def github_latest(repo: str, asset_regex: str, interpolate: dict[str, str] | None = None, arch_map: dict[str, str] | None = None) -> tuple[str | None, str, int | None, str | None]:
    """Fetch latest release info from GitHub.

    If the latest release contains no matching asset (e.g. upstream publishes
    non-package releases like Proton builds alongside versioned releases),
    falls back to scanning recent releases for the newest one that does.

    Args:
        repo: GitHub repository in format 'owner/repo'
        asset_regex: Regex pattern to match asset name (may include ${var} placeholders)
        interpolate: Optional dict of {var_name: value} for interpolation (e.g., {arch: x86_64})
        arch_map: Optional custom arch mapping dict (overrides DEFAULT_ARCH_MAP if provided)

    Returns:
        Tuple of (tag_name or None, download_url, asset_id or None, sha256 or None)

    Raises:
        RuntimeError: If no matching asset is found
    """
    # Use custom arch_map if provided, otherwise fall back to DEFAULT_ARCH_MAP
    effective_arch_map = arch_map if arch_map is not None else DEFAULT_ARCH_MAP

    # Build list of arch values to try: original first, then mapped fallback
    arch_values_to_try: list[str | None] = []
    if interpolate and "arch" in interpolate:
        original_arch = interpolate["arch"]
        arch_values_to_try.append(original_arch)
        if original_arch in effective_arch_map:
            mapped = effective_arch_map[original_arch]
            if mapped != original_arch:
                arch_values_to_try.append(mapped)

    if not arch_values_to_try:
        arch_values_to_try = [None]

    # Try /releases/latest first
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    print(f"  [GitHub] 📡 Fetching latest release from: {repo}")
    data = _github_get(url).json()

    print(f"  [GitHub] 🏷️  Found tag: {data['tag_name']}")
    result = _match_asset_in_release(data, asset_regex, arch_values_to_try)
    if result is not None:
        return result

    # Fallback: scan recent releases for the newest one carrying the asset
    print(f"  [GitHub] 🔍 No match in latest release, scanning recent releases...")
    list_url = f"https://api.github.com/repos/{repo}/releases?per_page=10"
    releases = _github_get(list_url).json()

    for release in releases:
        if release.get("prerelease") or release.get("draft"):
            continue
        result = _match_asset_in_release(release, asset_regex, arch_values_to_try)
        if result is not None:
            print(f"  [GitHub] 📦 Found in release: {release['tag_name']}")
            return result

    raise RuntimeError(f"No matching asset found (pattern: {asset_regex})")


def pypi_latest(package_name: str) -> tuple[str | None, str, None]:
    """Fetch latest version and download URL from PyPI.

    Args:
        package_name: PyPI package name

    Returns:
        Tuple of (version, download_url, None)

    Raises:
        RuntimeError: If package not found or fetch fails
    """
    print(f"  [PyPI] 📡 Fetching package info: {package_name}")
    url = f"https://pypi.org/pypi/{package_name}/json"
    r = requests.get(url, timeout=30)
    r.raise_for_status()

    data = r.json()
    info = data["info"]
    version = info["version"]

    print(f"  [PyPI] 🏷️  Found version: {version}")

    if info.get("urls"):
        download_url = info["urls"][0]["filename"]
        wheel_url = f"https://files.pythonhosted.org/packages/{download_url}"
    else:
        pypi_name = package_name.lower().replace("_", "-")
        wheel_url = f"https://files.pythonhosted.org/packages/source/{pypi_name[0]}/{pypi_name}/{pypi_name}-{version}.tar.gz"

    print(f"  [PyPI] ✅ Download URL: {wheel_url}")
    return version, wheel_url, None


def npm_latest(package_name: str) -> tuple[str | None, str, None]:
    """Fetch latest version and download URL from npm.

    Args:
        package_name: npm package name

    Returns:
        Tuple of (version, download_url, None)

    Raises:
        RuntimeError: If package not found or fetch fails
    """
    print(f"  [npm] 📡 Fetching package info: {package_name}")
    url = f"https://registry.npmjs.org/{package_name}/latest"
    r = requests.get(url, timeout=30)
    r.raise_for_status()

    data = r.json()
    version = data["version"]

    print(f"  [npm] 🏷️  Found version: {version}")

    tarball_url = data["dist"]["tarball"]
    print(f"  [npm] ✅ Download URL: {tarball_url}")
    return version, tarball_url, None


def git_head(url: str, ref: str = "HEAD") -> tuple[str, str, None, str]:
    """Resolve a git ref to a VCS pkgver for change detection — works with ANY git host.

    Uses `git ls-remote` (no clone), so GitHub, GitLab, Codeberg, Bitbucket, and
    self-hosted remotes all work. The committed .SRCINFO carries `r<short_sha>` (which
    changes whenever upstream advances, triggering a rebuild); the PKGBUILD's pkgver()
    computes the authoritative `r<count>.<sha>` at build time on the user's machine.

    Args:
        url: Git remote URL (e.g. https://github.com/owner/repo.git)
        ref: Branch, tag, or commit to track (default: HEAD)

    Returns:
        Tuple of (pkgver, git_source_url, None, 'SKIP')
    """
    print(f"  [git] 📡 ls-remote {url} {ref}")
    result = subprocess.run(
        ["git", "ls-remote", url, ref],
        capture_output=True, text=True, timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git ls-remote failed for {url} ({ref}): {result.stderr.strip()}")
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError(f"git ls-remote found no ref '{ref}' at {url}")
    sha = lines[0].split()[0]
    # ponytail: ls-remote can't give commit count/date cheaply, so the static pkgver is
    # r<short_sha> (not monotonic). pkgver() in the PKGBUILD is authoritative at build time.
    pkgver = f"r{sha[:7]}"
    print(f"  [git] 🏷️  pkgver: {pkgver}")
    return pkgver, url, None, "SKIP"


def debian_latest(base_url: str, pkg_pattern: str) -> str | None:
    """Fetch latest Debian package version from package listing page.

    Args:
        base_url: Base URL of the Debian package pool directory
        pkg_pattern: Pattern to match package files (e.g., 'gdb-mingw-w64')

    Returns:
        Latest version string in format 'upstream_version-debian_revision'

    Raises:
        RuntimeError: If version cannot be extracted from page
    """
    print(f"  [Debian] 📡 Fetching package list from: {base_url}")
    r = requests.get(base_url, timeout=30)
    r.raise_for_status()

    # Parse HTML to find .deb files and extract versions
    # Pattern matches: pkgname_version_arch.deb
    deb_pattern = re.compile(rf'({re.escape(pkg_pattern)})_([0-9][^"_\s]+(?:\+[0-9][^"_\s]+)?)_.*\.deb')

    versions = []
    for match in deb_pattern.finditer(r.text):
        version = match.group(2)
        versions.append(version)
        print(f"  [Debian] 🔍 Found version: {version}")

    if not versions:
        # Fallback: try simpler pattern for version extraction from links
        link_pattern = re.compile(rf'href="({re.escape(pkg_pattern)}_[^"]+\.deb)"')
        for match in link_pattern.finditer(r.text):
            filename = match.group(1)
            # Extract version from filename: pkgname_version_arch.deb
            parts = filename.replace('.deb', '').split('_')
            if len(parts) >= 2:
                version = parts[1]
                versions.append(version)
                print(f"  [Debian] 🔍 Found version (fallback): {version}")

    if not versions:
        raise RuntimeError(f"No Debian package versions found at {base_url}")

    # Return the last (typically newest) version
    latest = versions[-1]
    print(f"  [Debian] ✅ Latest version: {latest}")
    return latest





def fetch(cfg: dict[str, Any]) -> tuple[str | None, str, int | None]:
    """Fetch upstream version and download URL based on configuration.

    Args:
        cfg: Package configuration dictionary

    Returns:
        Tuple of (version_tag or None, download_url, asset_id or None)

    Raises:
        RuntimeError: If provider is unsupported or fetch fails
    """
    upstream = cfg["upstream"]
    provider = upstream["provider"]

    print(f"\n[Upstream] 🌍 Fetching from provider: {provider}")

    if provider == "github":
        asset_regex = upstream.get("asset_regex")
        if not asset_regex:
            return github_release_source(upstream["repo"])
        # Build interpolation dict from cfg
        interpolate: dict[str, str] = {}
        arch = cfg.get("arch", ["any"])
        interpolate["arch"] = arch[0] if isinstance(arch, list) else arch
        interpolate["pkgname"] = cfg.get("pkgname", "")
        # Get custom arch_map if provided
        arch_map = upstream.get("arch_map")
        return github_latest(upstream["repo"], asset_regex, interpolate, arch_map)

    if provider == "pypi":
        pypi_name = upstream.get("pypi_name", cfg["pkgname"])
        return pypi_latest(pypi_name)

    if provider == "npm":
        npm_name = upstream.get("npm_name", cfg["pkgname"])
        return npm_latest(npm_name)

    if provider == "git":
        url = upstream.get("url")
        if not url:
            repo = upstream.get("repo")
            if not repo:
                raise RuntimeError("git provider requires 'url' (any git host) or 'repo' (owner/repo → GitHub)")
            url = f"https://github.com/{repo}.git"
        return git_head(url, upstream.get("branch", "HEAD"))

    if provider == "url":
        base_url = upstream["url"]
        method = upstream.get("method", "GET").upper()
        response_header = upstream.get("response_header")
        
        # Support arch interpolation in URL (e.g., ${arch})
        arch = cfg.get("arch", ["any"])
        arch_value = arch[0] if isinstance(arch, list) else arch
        
        # Apply arch_map if provided
        arch_map = upstream.get("arch_map", {})
        if arch_value in arch_map:
            arch_value = arch_map[arch_value]
        
        base_url = base_url.replace("${arch}", arch_value)

        # Check if this is a Debian package URL
        if "debian.org" in base_url or "debian.net" in base_url:
            # Extract package pattern from URL or config
            pkg_pattern = upstream.get("pkg_pattern", "gdb-mingw-w64")
            version = debian_latest(base_url, pkg_pattern)

            # Construct the actual .deb download URL
            # Find the actual .deb file URL from the listing page
            print(f"  [Debian] 🔗 Locating .deb file for version {version}...")
            r = requests.get(base_url, timeout=30)
            r.raise_for_status()

            deb_pattern = re.compile(rf'href="({re.escape(pkg_pattern)}_{re.escape(version)}_[^"]+\.deb)"')
            match = deb_pattern.search(r.text)
            if match:
                deb_file = match.group(1)
                # Ensure base_url ends with /
                if not base_url.endswith('/'):
                    base_url += '/'
                download_url = base_url + deb_file
                print(f"  [Debian] ✅ Download URL: {download_url}")
                return version, download_url, None

            raise RuntimeError(f"Could not find .deb file for version {version}")

        # For URL-based mode with optional header extraction
        # When response_header is specified, always use GET to get proper redirect headers
        if response_header:
            print(f"  [URL] 📡 Fetching with GET (to extract {response_header} header)")
            r = requests.get(base_url, allow_redirects=False, timeout=30)
        else:
            print(f"  [URL] 📡 Fetching with method: {method}")
            if method == "HEAD":
                r = requests.head(base_url, allow_redirects=True, timeout=30)
            else:
                r = requests.get(base_url, allow_redirects=True, timeout=30, stream=True)
        r.raise_for_status()

        # Extract URL from response header if specified
        if response_header:
            download_url = r.headers.get(response_header)
            if not download_url:
                raise RuntimeError(f"Response header '{response_header}' not found in response")
            print(f"  [URL] 🔗 Extracted from {response_header}: {download_url}")
        else:
            download_url = r.url if hasattr(r, 'url') else base_url
            print(f"  [URL] ℹ️  Using direct URL: {download_url}")

        # Extract version from URL if version_pattern is specified
        version = None
        if "version_pattern" in upstream:
            version_match = re.search(upstream["version_pattern"], download_url)
            if version_match:
                version = version_match.group(1)
                print(f"  [URL] 🏷️  Found version: {version}")

        return version, download_url, None

    raise RuntimeError(f"Unsupported provider: {provider}")