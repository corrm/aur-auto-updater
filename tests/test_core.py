"""Unit tests for AUR auto-updater core modules."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import aur as aur_module  # noqa: E402
import build as build_module  # noqa: E402
import run_all as run_all_module  # noqa: E402


class TestTagParsing:
    """Tests for tag version extraction from various tag formats."""

    def test_tag_with_v_prefix(self) -> None:
        """Test that 'v1.2.3' becomes '1.2.3'"""
        raw_tag = "v1.2.3"
        tag = re.sub(r'^[a-zA-Z_-]*v?', '', raw_tag).lstrip('-')
        assert tag == "1.2.3"

    def test_tag_with_desktop_prefix(self) -> None:
        """Test that 'desktop-v1.5.6' becomes '1.5.6' - common for desktop apps"""
        raw_tag = "desktop-v1.5.6"
        tag = re.sub(r'^[a-zA-Z_-]*v?', '', raw_tag).lstrip('-')
        assert tag == "1.5.6"

    def test_tag_with_release_prefix(self) -> None:
        """Test that 'release-2.0' becomes '2.0'"""
        raw_tag = "release-2.0"
        tag = re.sub(r'^[a-zA-Z_-]*v?', '', raw_tag).lstrip('-')
        assert tag == "2.0"

    def test_tag_plain_version(self) -> None:
        """Test that plain version '2024.01.15' stays unchanged"""
        raw_tag = "2024.01.15"
        tag = re.sub(r'^[a-zA-Z_-]*v?', '', raw_tag).lstrip('-')
        assert tag == "2024.01.15"

    def test_tag_with_multiple_prefixes(self) -> None:
        """Test that 'v2.0.0-beta' becomes '2.0.0-beta'"""
        raw_tag = "v2.0.0-beta"
        tag = re.sub(r'^[a-zA-Z_-]*v?', '', raw_tag).lstrip('-')
        assert tag == "2.0.0-beta"

    def test_tag_starts_with_dash(self) -> None:
        """Test edge case where stripping leaves leading dash"""
        raw_tag = "-v1.0.0"
        tag = re.sub(r'^[a-zA-Z_-]*v?', '', raw_tag).lstrip('-')
        assert tag == "1.0.0"


class TestVersionConversion:
    """Tests for converting version strings to valid Arch pkgver."""

    def test_hyphen_replaced_with_dot(self) -> None:
        """Test that hyphens are replaced with dots"""
        version = "17.1-3+13.3"
        pkgver = version.replace("-", ".").replace(":", ".")
        assert pkgver == "17.1.3+13.3"

    def test_colon_replaced_with_dot(self) -> None:
        """Test that colons are replaced with dots"""
        version = "1.0:2.0"
        pkgver = version.replace("-", ".").replace(":", ".")
        assert pkgver == "1.0.2.0"

    def test_version_with_slash_not_handled(self) -> None:
        """Test that forward slashes are NOT replaced (known limitation)"""
        version = "1.0/2.0"
        pkgver = version.replace("-", ".").replace(":", ".")
        assert pkgver == "1.0/2.0"

    def test_version_already_valid(self) -> None:
        """Test that valid version passes through unchanged"""
        version = "1.5.6"
        pkgver = version.replace("-", ".").replace(":", ".")
        assert pkgver == "1.5.6"

    def test_version_with_plus_sign(self) -> None:
        """Test that versions with + (semver) work"""
        version = "1.0.0+beta"
        pkgver = version.replace("-", ".").replace(":", ".")
        assert pkgver == "1.0.0+beta"


class TestAssetRegex:
    """Tests for asset matching with regex patterns."""

    def test_appimage_regex_simple(self) -> None:
        """Test simple .AppImage matching"""
        pattern = r".*\.AppImage$"
        assert re.match(pattern, "app-1.0.0-x86_64.AppImage") is not None
        assert re.match(pattern, "app-1.0.0.deb") is None

    def test_appimage_regex_with_arch(self) -> None:
        """Test AppImage regex with architecture in name"""
        pattern = r".*AppImage$"
        assert re.match(pattern, "superset-1.4.7-x86_64.AppImage") is not None
        assert re.match(pattern, "app-1.0.0-aarch64.AppImage") is not None

    def test_appimage_regex_negative(self) -> None:
        """Test that non-AppImage files don't match"""
        pattern = r".*\.AppImage$"
        assert re.match(pattern, "app-1.0.0.Appimage") is None
        assert re.match(pattern, "app-1.0.0.appimage") is None


class TestTemplateSelection:
    """Tests for template selection logic."""

    def test_select_appimage_template(self) -> None:
        """Test that appimage type selects correct template"""
        sys.path.insert(0, 'scripts')
        from template import select_template
        cfg: dict[str, str] = {"type": "appimage"}
        result = select_template(cfg)
        assert "appimage" in result

    def test_select_debian_template(self) -> None:
        """Test that debian type selects correct template"""
        sys.path.insert(0, 'scripts')
        from template import select_template
        cfg: dict[str, str] = {"type": "debian"}
        result = select_template(cfg)
        assert "debian" in result

    def test_unknown_type_raises(self) -> None:
        """Test that unknown type raises RuntimeError"""
        sys.path.insert(0, 'scripts')
        from template import select_template
        cfg: dict[str, str] = {"type": "unknown"}
        with pytest.raises(RuntimeError):
            select_template(cfg)


class TestDebianVersionParsing:
    """Tests for Debian version extraction from package names."""

    def test_debian_version_pattern(self) -> None:
        """Test parsing version from Debian package filename"""
        filename = "gdb-mingw-w64_17.1-3+13.3_amd64.deb"
        parts = filename.replace('.deb', '').split('_')
        version = parts[1] if len(parts) >= 2 else None
        assert version == "17.1-3+13.3"

    def test_debian_version_pattern_i386(self) -> None:
        """Test parsing version from i386 package"""
        filename = "gdb-mingw-w64_1.0.0_i386.deb"
        parts = filename.replace('.deb', '').split('_')
        version = parts[1] if len(parts) >= 2 else None
        assert version == "1.0.0"

    def test_debian_version_with_plus(self) -> None:
        """Test parsing version with + in it"""
        filename = "gdb-mingw-w64_17.1.3+13.3_amd64.deb"
        parts = filename.replace('.deb', '').split('_')
        version = parts[1] if len(parts) >= 2 else None
        assert version == "17.1.3+13.3"


class TestExtractMethod:
    """Tests for extract_method configuration."""

    def test_extract_method_default(self) -> None:
        """Test that extract_method defaults to 'ar'"""
        debian_config: dict[str, str] = {}
        extract_method = debian_config.get("extract_method", "ar")
        assert extract_method == "ar"

    def test_extract_method_dpkg(self) -> None:
        """Test explicit dpkg method"""
        debian_config: dict[str, str] = {"extract_method": "dpkg"}
        extract_method = debian_config.get("extract_method", "ar")
        assert extract_method == "dpkg"

    def test_extract_method_bsdtar(self) -> None:
        """Test bsdtar method"""
        debian_config: dict[str, str] = {"extract_method": "bsdtar"}
        extract_method = debian_config.get("extract_method", "ar")
        assert extract_method == "bsdtar"

    def test_extract_method_invalid(self) -> None:
        """Test that invalid method passes through"""
        debian_config: dict[str, str] = {"extract_method": "invalid"}
        extract_method = debian_config.get("extract_method", "ar")
        assert extract_method == "invalid"


class TestAppImageConfig:
    """Tests for AppImage configuration extraction."""

    def test_appimage_config_defaults(self) -> None:
        """Test that missing appimage config returns empty defaults"""
        appimage_config: dict[str, str | bool] = {}
        assert appimage_config.get("appimage_name", "") == ""
        assert appimage_config.get("binary_name", "") == ""
        assert appimage_config.get("desktop", False) is False
        assert appimage_config.get("icons", False) is False

    def test_appimage_config_explicit(self) -> None:
        """Test explicit appimage config values"""
        appimage_config: dict[str, str | bool] = {
            "appimage_name": "app-${pkgver}.AppImage",
            "binary_name": "myapp",
            "desktop": True,
            "icons": True
        }
        assert appimage_config.get("appimage_name", "") == "app-${pkgver}.AppImage"
        assert appimage_config.get("binary_name", "") == "myapp"
        assert appimage_config.get("desktop", False) is True
        assert appimage_config.get("icons", False) is True


class TestYAMLConfig:
    """Tests for YAML configuration handling."""

    def test_conflicts_optional(self) -> None:
        """Test that conflicts field is optional"""
        cfg: dict[str, Any] = {
            "pkgname": "test-pkg",
            "type": "debian",
            "arch": ["x86_64"],
            "pkgdesc": "Test package",
            "upstream": {"provider": "url", "url": "http://example.com"},
            "aur_repo": "test-pkg",
            "maintainer": "Test <test@test.com>"
        }
        assert cfg.get("conflicts") is None

    def test_conflicts_with_values(self) -> None:
        """Test conflicts field with values"""
        cfg: dict[str, list[str]] = {"conflicts": ["pkg-a", "pkg-b"]}
        assert cfg.get("conflicts") == ["pkg-a", "pkg-b"]

    def test_makedepends_optional(self) -> None:
        """Test that makedepends is optional"""
        cfg: dict[str, list[str]] = {"pkgname": "test"}
        assert cfg.get("makedepends") is None

    def test_makedepends_with_values(self) -> None:
        """Test makedepends field"""
        cfg: dict[str, list[str]] = {"makedepends": ["dpkg", "build-essential"]}
        assert cfg.get("makedepends") == ["dpkg", "build-essential"]

    def test_options_optional(self) -> None:
        """Test that options is optional"""
        cfg: dict[str, list[str]] = {}
        assert cfg.get("options") is None

    def test_options_with_values(self) -> None:
        """Test options field"""
        cfg: dict[str, list[str]] = {"options": ["!strip", "!debug"]}
        assert cfg.get("options") == ["!strip", "!debug"]


class TestEdgeCases:
    """Tests for edge cases and error handling."""

    def test_empty_depends_array(self) -> None:
        """Test that empty depends array is handled"""
        cfg: dict[str, list[str]] = {"depends": []}
        depends = cfg.get("depends", [])
        result = " ".join(depends) if depends else ""
        assert result == ""

    def test_none_tag_handling(self) -> None:
        """Test that None tag is handled"""
        tag: str | None = None
        pkgver = tag or "0"
        assert pkgver == "0"

    def test_url_provider_without_debian(self) -> None:
        """Test URL provider for non-Debian URLs"""
        cfg: dict[str, dict[str, str]] = {
            "upstream": {
                "provider": "url",
                "url": "https://example.com/file.tar.gz"
            }
        }
        upstream = cfg["upstream"]
        provider = upstream["provider"]
        assert provider == "url"
        assert "debian.org" not in upstream["url"]
        assert "debian.net" not in upstream["url"]

    def test_debian_url_detection(self) -> None:
        """Test Debian URL detection"""
        url = "http://ftp.debian.org/debian/pool/main/g/gdb-mingw-w64/"
        is_debian = "debian.org" in url or "debian.net" in url
        assert is_debian is True

    def test_non_debian_url_detection(self) -> None:
        """Test non-Debian URL does not trigger debian logic"""
        url = "https://example.com/releases/app.tar.gz"
        is_debian = "debian.org" in url or "debian.net" in url
        assert is_debian is False


class TestAssetRegexInterpolation:
    """Tests for ${arch}, ${pkgver}, ${pkgname} interpolation in asset_regex."""

    def test_interpolate_dict_arch(self) -> None:
        """Test generic dict-based interpolation for arch"""
        interpolate = {"arch": "x86_64", "pkgname": "myapp"}
        asset_regex = ".*-${arch}.AppImage$"
        for key, value in interpolate.items():
            asset_regex = asset_regex.replace(f"${{{key}}}", value)
        assert asset_regex == ".*-x86_64.AppImage$"

    def test_interpolate_dict_multiple(self) -> None:
        """Test generic dict-based interpolation with multiple vars"""
        interpolate = {"arch": "aarch64", "pkgname": "myapp", "pkgver": "2.0.0"}
        asset_regex = "${pkgname}-${pkgver}-${arch}.AppImage$"
        for key, value in interpolate.items():
            asset_regex = asset_regex.replace(f"${{{key}}}", value)
        assert asset_regex == "myapp-2.0.0-aarch64.AppImage$"

    def test_interpolate_dict_pkgname(self) -> None:
        """Test ${pkgname} interpolation"""
        interpolate = {"pkgname": "superset-bin"}
        asset_regex = "${pkgname}-${arch}.AppImage$"
        for key, value in interpolate.items():
            asset_regex = asset_regex.replace(f"${{{key}}}", value)
        assert asset_regex == "superset-bin-${arch}.AppImage$"

    def test_pkgver_from_github_tag(self) -> None:
        """Test extracting pkgver from GitHub tag format"""
        raw_tag = "desktop-v1.5.6"
        tag = re.sub(r'^[a-zA-Z_-]*v?', '', raw_tag).lstrip('-')
        assert tag == "1.5.6"

    def test_pkgver_substitution_in_asset_regex(self) -> None:
        """Test ${pkgver} is substituted with the stripped tag in asset_regex.

        Regression: github_latest() must substitute ${pkgver} with the
        stripped tag (e.g. '0.6.5', not 'v0.6.5') so asset names like
        'Terax_0.6.5_amd64.AppImage' can be matched when tag_name='v0.6.5'.
        """
        raw_tag = "v0.6.5"
        tag = re.sub(r'^[a-zA-Z_-]*v?', '', raw_tag).lstrip('-')
        assert tag == "0.6.5"

        asset_regex = ".*Terax_${pkgver}_${arch}\\.AppImage"

        # Simulate what github_latest does: substitute ${pkgver} with stripped tag
        if "${pkgver}" in asset_regex:
            asset_regex = asset_regex.replace("${pkgver}", tag)
        asset_regex = asset_regex.replace("${arch}", "amd64")

        assert asset_regex == ".*Terax_0.6.5_amd64\\.AppImage"
        assert re.match(asset_regex, "Terax_0.6.5_amd64.AppImage")
    def test_no_interpolation_when_not_present(self) -> None:
        """Test asset_regex unchanged when no placeholders"""
        interpolate = {"arch": "x86_64", "pkgname": "myapp", "pkgver": "1.0.0"}
        asset_regex = ".*AppImage$"
        for key, value in interpolate.items():
            asset_regex = asset_regex.replace(f"${{{key}}}", value)
        assert asset_regex == ".*AppImage$"


class TestGithubReleaseFallback:
    """github_latest() falls back to scanning releases when latest has no asset match.

    Regression: upstream repos (e.g. BedrockOnLinux) publish non-package releases
    (Proton engine builds) that become /releases/latest but carry no AppImage.
    The function must scan recent releases to find the newest one with the asset.
    """

    @pytest.fixture(autouse=True)
    def _upstream(self, monkeypatch: Any) -> Any:
        sys.path.insert(0, 'scripts')
        import upstream
        self.upstream = upstream
        yield upstream

    LATEST_NO_ASSET = {
        "tag_name": "engine-wow64-archs-native14",
        "prerelease": False,
        "draft": False,
        "assets": [
            {"name": "GDK-Proton-xuser-wow64-archs-native14.tar.gz",
             "browser_download_url": "https://example.com/proton.tar.gz",
             "id": 999, "digest": ""},
        ],
    }

    RELEASES_LIST = [
        {
            "tag_name": "engine-wow64-archs-native14",
            "prerelease": False,
            "draft": False,
            "assets": [
                {"name": "GDK-Proton-xuser-wow64-archs-native14.tar.gz",
                 "browser_download_url": "https://example.com/proton.tar.gz",
                 "id": 999, "digest": ""},
            ],
        },
        {
            "tag_name": "nightly",
            "prerelease": True,
            "draft": False,
            "assets": [
                {"name": "BedrockOnLinux-2.1.3-x86_64.AppImage",
                 "browser_download_url": "https://example.com/nightly.AppImage",
                 "id": 100, "digest": ""},
            ],
        },
        {
            "tag_name": "v2.1.3",
            "prerelease": False,
            "draft": False,
            "assets": [
                {"name": "BedrockOnLinux-2.1.3-x86_64.AppImage",
                 "browser_download_url": "https://example.com/BedrockOnLinux-2.1.3-x86_64.AppImage",
                 "id": 42, "digest": "sha256:abc123"},
            ],
        },
    ]

    def _mock_requests(self, monkeypatch: Any) -> list[str]:
        """Mock requests.get to return latest (no asset) then releases list."""
        urls: list[str] = []

        class FakeResponse:
            def __init__(self, payload: Any) -> None:
                self._payload = payload
                self.status_code = 200
                self.headers: dict[str, str] = {}

            def raise_for_status(self) -> None:
                pass

            def json(self) -> Any:
                return self._payload

        def fake_get(url: str, **kwargs: Any) -> FakeResponse:
            urls.append(url)
            if "/releases/latest" in url:
                return FakeResponse(self.LATEST_NO_ASSET)
            return FakeResponse(self.RELEASES_LIST)

        monkeypatch.setattr(self.upstream.requests, 'get', fake_get)
        return urls

    def test_falls_back_to_release_list(self, monkeypatch: Any) -> None:
        self._mock_requests(monkeypatch)
        tag, url, asset_id, sha256 = self.upstream.github_latest(
            "Wyze3306/BedrockOnLinux",
            r"^BedrockOnLinux-${pkgver}-x86_64\.AppImage$",
        )
        assert tag == "2.1.3"
        assert url == "https://example.com/BedrockOnLinux-2.1.3-x86_64.AppImage"
        assert asset_id == 42
        assert sha256 == "abc123"

    def test_skips_prerelease_releases_in_fallback(self, monkeypatch: Any) -> None:
        self._mock_requests(monkeypatch)
        tag, url, _, _ = self.upstream.github_latest(
            "Wyze3306/BedrockOnLinux",
            r"^BedrockOnLinux-${pkgver}-x86_64\.AppImage$",
        )
        assert tag == "2.1.3"

    def test_latest_release_still_preferred_when_match_exists(self, monkeypatch: Any) -> None:
        latest_with_asset = {
            "tag_name": "v3.0.0",
            "prerelease": False,
            "draft": False,
            "assets": [
                {"name": "BedrockOnLinux-3.0.0-x86_64.AppImage",
                 "browser_download_url": "https://example.com/3.0.0.AppImage",
                 "id": 77, "digest": ""},
            ],
        }

        class FakeResponse:
            status_code = 200
            headers: dict[str, str] = {}

            def raise_for_status(self) -> None:
                pass

            def json(self) -> Any:
                return latest_with_asset

        monkeypatch.setattr(self.upstream.requests, 'get',
                            lambda url, **kw: FakeResponse())
        tag, url, asset_id, sha256 = self.upstream.github_latest(
            "Wyze3306/BedrockOnLinux",
            r"^BedrockOnLinux-${pkgver}-x86_64\.AppImage$",
        )
        assert tag == "3.0.0"
        assert asset_id == 77
        assert sha256 is None


class TestGithubRateLimit:
    """github_latest() authenticates via GITHUB_TOKEN and copes with rate limits.

    Regression: unauthenticated calls from shared CI runner IPs exhaust the
    60/hour GitHub API limit and fail mid-sync with 403 (run 37315642785).
    """

    @pytest.fixture(autouse=True)
    def _upstream(self, monkeypatch: Any) -> Any:
        sys.path.insert(0, 'scripts')
        import upstream
        self.upstream = upstream
        monkeypatch.delenv('GITHUB_TOKEN', raising=False)
        monkeypatch.delenv('GH_TOKEN', raising=False)
        self.sleeps: list[float] = []
        monkeypatch.setattr(upstream.time, 'sleep',
                            lambda s: self.sleeps.append(s))
        yield upstream

    ASSET = {
        "tag_name": "v1.0.0",
        "prerelease": False,
        "draft": False,
        "assets": [
            {"name": "app-x86_64.AppImage",
             "browser_download_url": "https://example.com/app.AppImage",
             "id": 7, "digest": ""},
        ],
    }

    @staticmethod
    def _response(status: int, headers: dict[str, str] | None = None,
                  payload: Any = None) -> Any:
        class FakeResponse:
            def __init__(self) -> None:
                self.status_code = status
                self.headers = headers or {}

            def raise_for_status(self) -> None:
                if self.status_code >= 400:
                    raise RuntimeError(f"HTTP {self.status_code}")

            def json(self) -> Any:
                return payload

        return FakeResponse()

    def test_sends_auth_header_when_token_set(self, monkeypatch: Any) -> None:
        monkeypatch.setenv('GITHUB_TOKEN', 'gh-token-123')
        calls: list[dict[str, Any]] = []

        def fake_get(url: str, **kwargs: Any) -> Any:
            calls.append(kwargs)
            return self._response(200, {"X-RateLimit-Remaining": "4999"},
                                  self.ASSET)

        monkeypatch.setattr(self.upstream.requests, 'get', fake_get)
        tag, url, asset_id, _ = self.upstream.github_latest(
            "owner/repo", r"^app-${arch}\.AppImage$", {"arch": "x86_64"})
        assert tag == "1.0.0"
        assert calls[0]["headers"]["Authorization"] == "Bearer gh-token-123"

    def test_no_auth_header_when_no_token(self, monkeypatch: Any) -> None:
        calls: list[dict[str, Any]] = []

        def fake_get(url: str, **kwargs: Any) -> Any:
            calls.append(kwargs)
            return self._response(200, {}, self.ASSET)

        monkeypatch.setattr(self.upstream.requests, 'get', fake_get)
        self.upstream.github_latest(
            "owner/repo", r"^app-${arch}\.AppImage$", {"arch": "x86_64"})
        assert "Authorization" not in calls[0]["headers"]

    def test_retries_when_limit_resets_soon(self, monkeypatch: Any) -> None:
        attempts = {"n": 0}

        def fake_get(url: str, **kwargs: Any) -> Any:
            attempts["n"] += 1
            if attempts["n"] == 1:
                return self._response(403, {"Retry-After": "2",
                                            "X-RateLimit-Remaining": "0"})
            return self._response(200, {}, self.ASSET)

        monkeypatch.setattr(self.upstream.requests, 'get', fake_get)
        tag, _, _, _ = self.upstream.github_latest(
            "owner/repo", r"^app-${arch}\.AppImage$", {"arch": "x86_64"})
        assert tag == "1.0.0"
        assert attempts["n"] == 2
        assert self.sleeps == [2.0]

    def test_fails_fast_when_reset_is_far_away(self, monkeypatch: Any) -> None:
        import time as _time
        calls = {"n": 0}
        reset = str(int(_time.time()) + 3600)

        def fake_get(url: str, **kwargs: Any) -> Any:
            calls["n"] += 1
            return self._response(
                403, {"X-RateLimit-Reset": reset, "X-RateLimit-Remaining": "0"})

        monkeypatch.setattr(self.upstream.requests, 'get', fake_get)
        with pytest.raises(RuntimeError, match="GITHUB_TOKEN") as excinfo:
            self.upstream.github_latest(
                "owner/repo", r"^app-${arch}\.AppImage$", {"arch": "x86_64"})
        assert calls["n"] == 1  # did not wait for the hourly reset
        assert self.sleeps == []
        assert "rate limit exceeded" in str(excinfo.value)

    def test_raises_after_exhausting_retries(self, monkeypatch: Any) -> None:
        calls = {"n": 0}

        def fake_get(url: str, **kwargs: Any) -> Any:
            calls["n"] += 1
            return self._response(403, {"Retry-After": "1",
                                         "X-RateLimit-Remaining": "0"})

        monkeypatch.setattr(self.upstream.requests, 'get', fake_get)
        with pytest.raises(RuntimeError, match="rate limit exceeded"):
            self.upstream.github_latest(
                "owner/repo", r"^app-${arch}\.AppImage$", {"arch": "x86_64"})
        assert calls["n"] == self.upstream._GITHUB_MAX_RETRIES + 1
        assert self.sleeps == [1.0] * self.upstream._GITHUB_MAX_RETRIES


class TestArchMapping:
    """Tests for arch_map configuration that maps Arch arch names to GitHub asset names."""

    def test_arch_map_x86_64_to_amd64(self) -> None:
        """Test mapping x86_64 to amd64 for GitHub assets"""
        arch_map = {"x86_64": "amd64", "aarch64": "arm64"}
        arch = "x86_64"
        mapped = arch_map.get(arch, arch)
        assert mapped == "amd64"

    def test_arch_map_aarch64_to_arm64(self) -> None:
        """Test mapping aarch64 to arm64 for GitHub assets"""
        arch_map = {"x86_64": "amd64", "aarch64": "arm64"}
        arch = "aarch64"
        mapped = arch_map.get(arch, arch)
        assert mapped == "arm64"

    def test_arch_map_no_mapping_uses_default(self) -> None:
        """Test that when no arch_map provided, default arch value is used"""
        arch_map: dict[str, str] = {}
        arch = "x86_64"
        mapped = arch_map.get(arch, arch)
        assert mapped == "x86_64"

    def test_arch_map_partial_mapping(self) -> None:
        """Test partial arch_map - some mapped, some not"""
        arch_map = {"x86_64": "amd64"}
        # x86_64 should map to amd64
        assert arch_map.get("x86_64", "x86_64") == "amd64"
        # aarch64 should fall back to default
        assert arch_map.get("aarch64", "aarch64") == "aarch64"

    def test_arch_map_with_interpolation(self) -> None:
        """Test arch_map used in interpolation dict for GitHub asset matching"""
        arch_map = {"x86_64": "amd64", "aarch64": "arm64"}
        arch = "x86_64"
        interpolate: dict[str, str] = {}

        if arch_map and arch in arch_map:
            interpolate["arch"] = arch_map[arch]
        else:
            interpolate["arch"] = arch

        assert interpolate["arch"] == "amd64"

    def test_agent_deck_asset_regex_with_arch_map(self) -> None:
        """Test agent-deck style asset regex with arch mapping"""
        # agent-deck uses: ".*-linux-${arch}\.tar\.gz"
        # With arch_map: x86_64 -> amd64
        arch_map = {"x86_64": "amd64", "aarch64": "arm64"}
        arch = "x86_64"

        # Using simple string to avoid regex escaping confusion in test
        asset_regex = ".*-linux-${arch}.tar.gz"
        if arch_map and arch in arch_map:
            arch_value = arch_map[arch]
        else:
            arch_value = arch

        asset_regex = asset_regex.replace(f"${{arch}}", arch_value)

        assert asset_regex == ".*-linux-amd64.tar.gz"
        assert "amd64" in asset_regex

    def test_binary_type_in_schema(self) -> None:
        """Test that 'binary' is a valid package type"""
        valid_types = ["appimage", "debian", "pypi", "npm", "binary"]
        assert "binary" in valid_types

    def test_extract_tar_from_upstream(self) -> None:
        """Test extract: tar from upstream config"""
        upstream = {"provider": "github", "repo": "user/repo", "extract": "tar"}
        extract = upstream.get("extract", "none")
        assert extract == "tar"

    def test_extract_zip_from_upstream(self) -> None:
        """Test extract: zip from upstream config"""
        upstream = {"provider": "github", "repo": "user/repo", "extract": "zip"}
        extract = upstream.get("extract", "none")
        assert extract == "zip"

    def test_extract_none_default(self) -> None:
        """Test extract defaults to 'none' when not specified"""
        upstream = {"provider": "github", "repo": "user/repo"}
        extract = upstream.get("extract", "none")
        assert extract == "none"


class TestDefaultArchMapping:
    """Tests for automatic default arch mapping in upstream.py"""

    def test_default_arch_map_x86_64_to_amd64(self) -> None:
        """Test default mapping: x86_64 -> amd64"""
        from upstream import DEFAULT_ARCH_MAP
        assert DEFAULT_ARCH_MAP["x86_64"] == "amd64"

    def test_default_arch_map_aarch64_to_arm64(self) -> None:
        """Test default mapping: aarch64 -> arm64"""
        from upstream import DEFAULT_ARCH_MAP
        assert DEFAULT_ARCH_MAP["aarch64"] == "arm64"

    def test_arch_values_to_try_order(self) -> None:
        """Test that original arch is tried first, then mapped as fallback"""
        DEFAULT_ARCH_MAP = {"x86_64": "amd64", "aarch64": "arm64"}
        original_arch = "x86_64"

        # Build list: original first, then mapped if different
        arch_values_to_try = [original_arch]
        if original_arch in DEFAULT_ARCH_MAP:
            mapped = DEFAULT_ARCH_MAP[original_arch]
            if mapped != original_arch:
                arch_values_to_try.append(mapped)

        # Should try x86_64 first, then amd64
        assert arch_values_to_try == ["x86_64", "amd64"]

    def test_non_mapped_arch_single_value(self) -> None:
        """Test that if arch not in map, only one value is tried"""
        DEFAULT_ARCH_MAP = {"x86_64": "amd64", "aarch64": "arm64"}
        original_arch = "i686"

        # Not in map, so only original is tried
        arch_values_to_try = [original_arch]
        if original_arch in DEFAULT_ARCH_MAP:
            mapped = DEFAULT_ARCH_MAP[original_arch]
            if mapped != original_arch:
                arch_values_to_try.append(mapped)

        assert arch_values_to_try == ["i686"]


class TestInstallFiles:
    """Tests for install_files configuration."""

    def test_install_files_schema(self) -> None:
        """Test that install_files is defined in schema"""
        import json
        with open('schema/package.schema.json', 'r') as f:
            schema = json.load(f)
        assert 'install_files' in schema['properties']

    def test_install_files_structure(self) -> None:
        """Test install_files array structure"""
        install_files = [
            {"source": "LICENSE", "dest": "/usr/share/licenses/${pkgname}", "mode": "644"},
            {"source": "README.md", "dest": "/usr/share/doc/${pkgname}", "mode": "644"}
        ]
        for f in install_files:
            assert 'source' in f
            assert 'dest' in f
            assert 'mode' in f

    def test_install_files_mode_validation(self) -> None:
        """Test that mode must be 644 or 755"""
        valid_modes = ["644", "755"]
        for mode in valid_modes:
            assert mode in valid_modes

    def test_install_files_pkgname_interpolation(self) -> None:
        """Test that ${pkgname} is replaced correctly in dest path"""
        pkgname = "my-package"
        install_files = [
            {"source": "LICENSE", "dest": "/usr/share/licenses/${pkgname}", "mode": "644"}
        ]
        # Simulate what template does
        for f in install_files:
            dest = f["dest"].replace("${pkgname}", pkgname)
            assert dest == "/usr/share/licenses/my-package"

    def test_install_files_multiple_files(self) -> None:
        """Test multiple files in install_files array"""
        install_files = [
            {"source": "LICENSE", "dest": "/usr/share/licenses/${pkgname}", "mode": "644"},
            {"source": "README.md", "dest": "/usr/share/doc/${pkgname}", "mode": "644"},
            {"source": "CHANGELOG.md", "dest": "/usr/share/doc/${pkgname}", "mode": "644"},
            {"source": "mybin", "dest": "/usr/bin", "mode": "755"}
        ]
        assert len(install_files) == 4
        assert install_files[3]["mode"] == "755"  # executable

    def test_install_files_generates_install_commands(self) -> None:
        """Test that install_files generates correct install commands"""
        install_files = [
            {"source": "LICENSE", "dest": "/usr/share/licenses/${pkgname}", "mode": "644"}
        ]
        pkgname = "test-pkg"
        # Simulate what template does - replaces ${pkgname} in dest
        for f in install_files:
            dest = f["dest"].replace("${pkgname}", pkgname)
            # Check that variable was replaced
            assert dest == "/usr/share/licenses/test-pkg"
            # Check mode is correct
            assert f["mode"] == "644"

    def test_install_files_no_license_file_in_schema(self) -> None:
        """Test that old license_file property is removed"""
        import json
        with open('schema/package.schema.json', 'r') as f:
            schema = json.load(f)
        assert 'license_file' not in schema['properties']

    def test_install_files_in_debian_template(self) -> None:
        """Test that debian template supports install_files"""
        from jinja2 import Template
        template = Template(open('templates/debian.PKGBUILD.j2').read())
        rendered = template.render(
            pkgname="test-pkg", pkgver="1.0", pkgrel="1",
            pkgdesc="Test", arch=["x86_64"], url="https://test.com",
            license=["MIT"], depends=[], makedepends=[], options=[],
            conflicts=[], provides=[], download_url="https://test.deb",
            source_url="https://test.deb",
            sha256="abc123", extract_method="ar",
            install_files=[{"source": "LICENSE", "dest": "/usr/share/licenses/test-pkg/LICENSE", "mode": "644"}]
        )
        assert 'install -Dm644 "LICENSE" "${pkgdir}/usr/share/licenses/test-pkg/LICENSE"' in rendered

    def test_install_files_in_appimage_template(self) -> None:
        """Test that appimage template supports install_files"""
        from jinja2 import Template
        template = Template(open('templates/appimage.PKGBUILD.j2').read())
        rendered = template.render(
            pkgname="test-pkg", pkgver="1.0", pkgrel="1",
            pkgdesc="Test", arch=["x86_64"], url="https://test.com",
            license=["MIT"], depends=[], makedepends=[], options=[],
            conflicts=[], download_url="https://test.AppImage",
            source_url="https://test.AppImage", source_url_prefix="https://test/",
            source_prefix=False,
            sha256="abc123", appimage_name="test.AppImage",
            binary_name="test", desktop=False, icons=False,
            install_files=[{"source": "LICENSE", "dest": "/usr/share/licenses/test-pkg/LICENSE", "mode": "644"}]
        )
        assert 'install -Dm644 "${srcdir}/LICENSE" "${pkgdir}/usr/share/licenses/test-pkg/LICENSE"' in rendered

    def test_install_files_in_binary_template_with_extract(self) -> None:
        """Test that binary template with extract != none supports install_files"""
        from jinja2 import Template
        template = Template(open('templates/binary.PKGBUILD.j2').read())
        rendered = template.render(
            pkgname="test-pkg", pkgver="1.0", pkgrel="1",
            pkgdesc="Test", arch=["x86_64"], url="https://test.com",
            license=["MIT"], depends=[], makedepends=[], options=[],
            conflicts=[], provides=[], download_url="https://test.tar.gz",
            source_url="https://test.tar.gz",
            sha256="abc123", extract="tar", binary_name="test",
            install_files=[{"source": "LICENSE", "dest": "/usr/share/licenses/test-pkg/LICENSE", "mode": "644"}]
        )
        assert 'install -Dm644 "LICENSE" "${pkgdir}/usr/share/licenses/test-pkg/LICENSE"' in rendered

    def test_install_files_in_binary_template_no_extract(self) -> None:
        """Test that binary template with extract=none does NOT include install_files"""
        from jinja2 import Template
        template = Template(open('templates/binary.PKGBUILD.j2').read())
        rendered = template.render(
            pkgname="test-pkg", pkgver="1.0", pkgrel="1",
            pkgdesc="Test", arch=["x86_64"], url="https://test.com",
            license=["MIT"], depends=[], makedepends=[], options=[],
            conflicts=[], provides=[], download_url="https://test.tar.gz",
            source_url="https://test.tar.gz",
            sha256="abc123", extract="none", binary_name="test",
            install_files=[{"source": "LICENSE", "dest": "/usr/share/licenses/test-pkg/LICENSE", "mode": "644"}]
        )
        assert 'install -Dm644 "LICENSE"' not in rendered


class TestUrlProviderWithHeaders:
    """Tests for URL provider with method and response_header options."""

    def test_url_provider_method_default(self) -> None:
        """Test that URL provider defaults to GET method"""
        import json
        with open('schema/package.schema.json', 'r') as f:
            schema = json.load(f)
        method_schema = schema['properties']['upstream']['properties']['method']
        assert method_schema['default'] == 'GET'
        assert 'GET' in method_schema['enum']
        assert 'HEAD' in method_schema['enum']

    def test_url_provider_response_header_exists(self) -> None:
        """Test that response_header field exists in schema"""
        import json
        with open('schema/package.schema.json', 'r') as f:
            schema = json.load(f)
        assert 'response_header' in schema['properties']['upstream']['properties']

    def test_url_provider_version_pattern_exists(self) -> None:
        """Test that version_pattern field exists in schema"""
        import json
        with open('schema/package.schema.json', 'r') as f:
            schema = json.load(f)
        assert 'version_pattern' in schema['properties']['upstream']['properties']

    def test_version_pattern_extraction(self) -> None:
        """Test version extraction from URL using version_pattern"""
        import re
        url = "https://releases.warp.dev/stable/v0.2026.04.15.08.45.stable_04/warp-terminal-0.2026.04.15.08.45.stable_04-1-x86_64.pkg.tar.zst"
        version_pattern = r'/v([^/]+)/'
        version_match = re.search(version_pattern, url)
        assert version_match is not None
        assert version_match.group(1) == "0.2026.04.15.08.45.stable_04"

    def test_version_pattern_extraction_simple(self) -> None:
        """Test simple version extraction"""
        import re
        url = "https://example.com/releases/v1.2.3/file.tar.gz"
        version_pattern = r'/v([^/]+)/'
        version_match = re.search(version_pattern, url)
        assert version_match is not None
        assert version_match.group(1) == "1.2.3"


class TestBinaryTemplateNoPrepare:
    """Tests for binary template extraction (makepkg extracts tar itself)."""

    def test_binary_template_no_prepare_when_extract_none(self) -> None:
        """Test that prepare() function is omitted when extract=none"""
        from jinja2 import Template
        template = Template(open('templates/binary.PKGBUILD.j2').read())
        rendered = template.render(
            pkgname="test-pkg", pkgver="1.0", pkgrel="1",
            pkgdesc="Test", arch=["x86_64"], url="https://test.com",
            license=["MIT"], depends=[], makedepends=[], options=[],
            conflicts=[], provides=[], download_url="https://test.tar.gz",
            source_url="https://test.tar.gz",
            sha256="abc123", extract="none", binary_name="test",
            install_files=[]
        )
        assert 'prepare()' not in rendered

    def test_binary_template_no_prepare_when_extract_tar(self) -> None:
        """makepkg extracts tar sources automatically; no manual tar -xf."""
        from jinja2 import Template
        template = Template(open('templates/binary.PKGBUILD.j2').read())
        rendered = template.render(
            pkgname="test-pkg", pkgver="1.0", pkgrel="1",
            pkgdesc="Test", arch=["x86_64"], url="https://test.com",
            license=["MIT"], depends=[], makedepends=[], options=[],
            conflicts=[], provides=[], download_url="https://test.tar.gz",
            source_url="https://test.tar.gz",
            sha256="abc123", extract="tar", binary_name="test",
            install_files=[]
        )
        assert 'prepare()' not in rendered
        assert 'tar -xf' not in rendered

    def test_binary_template_has_prepare_when_extract_zip(self) -> None:
        """Test that prepare() function is included when extract=zip"""
        from jinja2 import Template
        template = Template(open('templates/binary.PKGBUILD.j2').read())
        rendered = template.render(
            pkgname="test-pkg", pkgver="1.0", pkgrel="1",
            pkgdesc="Test", arch=["x86_64"], url="https://test.com",
            license=["MIT"], depends=[], makedepends=[], options=[],
            conflicts=[], provides=[], download_url="https://test.zip",
            source_url="https://test.zip",
            sha256="abc123", extract="zip", binary_name="test",
            install_files=[]
        )
        assert 'prepare()' in rendered
        assert 'unzip -q' in rendered



class TestAurTransientRetry:
    """aur.py retries transient AUR/network git failures but not deterministic ones."""

    @pytest.fixture(autouse=True)
    def _aur(self, monkeypatch: Any) -> Any:
        sys.path.insert(0, 'scripts')
        import aur
        monkeypatch.setattr(aur.time, 'sleep', lambda _s: None)
        self.aur = aur
        yield aur

    def _stub_run(self, monkeypatch: Any, outcomes: list[tuple[int, str]]) -> list[list[str]]:
        """Replace subprocess.run; each outcome is (returncode, stderr); last repeats."""
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], cwd: str | None = None, capture_output: bool = False,
                     text: bool = False, timeout: float | None = None) -> Any:
            calls.append(list(cmd))
            item = outcomes.pop(0) if len(outcomes) > 1 else outcomes[0]
            if isinstance(item, Exception):
                raise item
            returncode, stderr = item
            stdout = "A  PKGBUILD\n" if cmd[:2] == ["git", "status"] else ""
            return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)

        monkeypatch.setattr(self.aur.subprocess, 'run', fake_run)
        return calls

    def _stub_repo(self, monkeypatch: Any, tmp_path: Any) -> str:
        repo = tmp_path / "repo"
        repo.mkdir()
        monkeypatch.chdir(tmp_path)
        return str(repo)

    MAINTENANCE = ("The AUR is down due to maintenance. We will be back soon.\n"
                   "fatal: Could not read from remote repository.")
    PUSH_ARGS = ["git", "push", "origin", "master"]

    def test_push_retries_transient_and_succeeds(self, monkeypatch: Any, tmp_path: Any) -> None:
        monkeypatch.setattr(self.aur.subprocess, 'check_call', lambda cmd, cwd=None: 0)
        calls = self._stub_run(monkeypatch, [(0, ""), (0, ""), (128, self.MAINTENANCE), (0, "")])
        self.aur.commit_and_push(self._stub_repo(monkeypatch, tmp_path), "msg")
        assert calls.count(self.PUSH_ARGS) == 2

    def test_push_raises_after_exhausting_transient_retries(self, monkeypatch: Any, tmp_path: Any) -> None:
        monkeypatch.setattr(self.aur.subprocess, 'check_call', lambda cmd, cwd=None: 0)
        calls = self._stub_run(monkeypatch, [(0, ""), (0, ""), (128, self.MAINTENANCE)])
        with pytest.raises(subprocess.CalledProcessError):
            self.aur.commit_and_push(self._stub_repo(monkeypatch, tmp_path), "msg")
        assert calls.count(self.PUSH_ARGS) == 3

    def test_push_retries_timeouts(self, monkeypatch: Any, tmp_path: Any) -> None:
        monkeypatch.setattr(self.aur.subprocess, 'check_call', lambda cmd, cwd=None: 0)
        outcomes: list[Any] = [(0, ""), (0, ""), subprocess.TimeoutExpired(["git"], 60)]
        calls = self._stub_run(monkeypatch, outcomes)
        with pytest.raises(subprocess.CalledProcessError):
            self.aur.commit_and_push(self._stub_repo(monkeypatch, tmp_path), "msg")
        assert calls.count(self.PUSH_ARGS) == 3

    def test_push_does_not_retry_non_fast_forward(self, monkeypatch: Any, tmp_path: Any) -> None:
        monkeypatch.setattr(self.aur.subprocess, 'check_call', lambda cmd, cwd=None: 0)
        calls = self._stub_run(monkeypatch, [(0, ""), (0, ""),
                                             (128, "! [rejected] master -> master (non-fast-forward)")])
        with pytest.raises(subprocess.CalledProcessError):
            self.aur.commit_and_push(self._stub_repo(monkeypatch, tmp_path), "msg")
        assert calls.count(self.PUSH_ARGS) == 1


class TestAurExistsOutageAwareness:
    """exists() must never guess 'not found' when the AUR is unreachable."""

    @pytest.fixture(autouse=True)
    def _aur(self, monkeypatch: Any) -> Any:
        sys.path.insert(0, 'scripts')
        import aur
        monkeypatch.setattr(aur.time, 'sleep', lambda _s: None)
        self.aur = aur
        yield aur

    def _stub_ls_remote(self, monkeypatch: Any, outcomes: list[tuple[int, str]]) -> list[list[str]]:
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], cwd: str | None = None, capture_output: bool = False,
                     text: bool = False, timeout: float | None = None) -> subprocess.CompletedProcess:
            calls.append(list(cmd))
            item = outcomes.pop(0) if len(outcomes) > 1 else outcomes[0]
            returncode, stderr = item
            return subprocess.CompletedProcess(cmd, returncode, "", stderr)

        monkeypatch.setattr(self.aur.subprocess, 'run', fake_run)
        return calls

    MAINTENANCE = ("The AUR is down due to maintenance. We will be back soon.\n"
                   "fatal: Could not read from remote repository.")

    def test_exists_true_when_ls_remote_succeeds(self, monkeypatch: Any) -> None:
        self._stub_ls_remote(monkeypatch, [(0, "")])
        assert self.aur.exists("foo") is True

    def test_exists_false_when_repo_not_found(self, monkeypatch: Any) -> None:
        self._stub_ls_remote(monkeypatch,
                             [(128, "ERROR: aur.git ssh://aur@aur.archlinux.org/foo.git: not found")])
        assert self.aur.exists("foo") is False

    def test_exists_raises_on_maintenance_after_retries(self, monkeypatch: Any) -> None:
        calls = self._stub_ls_remote(monkeypatch, [(128, self.MAINTENANCE)])
        with pytest.raises(self.aur.AurUnavailableError):
            self.aur.exists("foo")
        ls_remote_calls = [c for c in calls if "ls-remote" in c]
        assert len(ls_remote_calls) == 3

    def test_exists_raises_on_auth_failure_without_retry(self, monkeypatch: Any) -> None:
        calls = self._stub_ls_remote(monkeypatch,
                                     [(128, "aur@aur.archlinux.org: Permission denied (publickey).")])
        with pytest.raises(self.aur.AurUnavailableError):
            self.aur.exists("foo")
        ls_remote_calls = [c for c in calls if "ls-remote" in c]
        assert len(ls_remote_calls) == 1


class TestTransientErrorClassification:
    """_is_transient_git_error separates retryable outages from deterministic errors."""

    @pytest.fixture(autouse=True)
    def _aur(self) -> Any:
        sys.path.insert(0, 'scripts')
        import aur
        self.aur = aur
        yield aur

    def test_maintenance_banner_is_transient(self) -> None:
        assert self.aur._is_transient_git_error("The AUR is down due to maintenance.") is True

    def test_could_not_read_remote_is_transient(self) -> None:
        assert self.aur._is_transient_git_error("fatal: Could not read from remote repository.") is True

    def test_permission_denied_is_definitive(self) -> None:
        assert self.aur._is_transient_git_error("Permission denied (publickey).") is False

    def test_repo_not_found_is_definitive(self) -> None:
        assert self.aur._is_transient_git_error(
            "ERROR: aur.git ssh://aur@aur.archlinux.org/x.git: not found") is False

    def test_non_fast_forward_is_definitive(self) -> None:
        assert self.aur._is_transient_git_error("! [rejected] (non-fast-forward)") is False


class TestPublishUsesBuildDecision:
    """publish() trusts the build step's RPC-authoritative new/existing answer."""

    @pytest.fixture(autouse=True)
    def _aur(self, monkeypatch: Any) -> Any:
        sys.path.insert(0, 'scripts')
        import aur
        self.aur = aur
        yield aur

    def _stage(self, monkeypatch: Any, tmp_path: Any) -> list[str]:
        monkeypatch.chdir(tmp_path)
        pkgbuild = tmp_path / "build" / "pkg" / "PKGBUILD"
        pkgbuild.parent.mkdir(parents=True)
        pkgbuild.write_text("# PKGBUILD\n")

        def no_ssh_check(pkgname: str) -> bool:
            raise AssertionError("SSH existence check must be skipped when is_new is given")

        def fake_clone(repo: str, dest: str | None = None) -> str:
            target = dest or f"aur-repos/{repo}"
            os.makedirs(target, exist_ok=True)
            return target

        monkeypatch.setattr(self.aur, 'clone', fake_clone)
        monkeypatch.setattr(self.aur, 'pull', lambda repo_path: None)
        messages: list[str] = []
        monkeypatch.setattr(self.aur, 'exists', no_ssh_check)
        monkeypatch.setattr(self.aur, 'generate_srcinfo', lambda repo_path: None)
        monkeypatch.setattr(self.aur, 'commit_and_push',
                            lambda repo_path, msg: messages.append(msg))
        return messages

    def test_existing_package_skips_ssh_check_and_uses_update_message(self, monkeypatch: Any,
                                                                       tmp_path: Any) -> None:
        messages = self._stage(monkeypatch, tmp_path)
        result = self.aur.publish("pkg", is_new=False)
        assert result["status"] == "published"
        assert messages == ["upstream update: pkg"]

    def test_new_package_skips_ssh_check_and_uses_initial_message(self, monkeypatch: Any,
                                                                  tmp_path: Any) -> None:
        messages = self._stage(monkeypatch, tmp_path)
        result = self.aur.publish("pkg", is_new=True)
        assert result["status"] == "published"
        assert messages == ["initial package upload: pkg"]

    def test_publish_all_threads_build_status_into_publish(self, monkeypatch: Any,
                                                           tmp_path: Any) -> None:
        monkeypatch.chdir(tmp_path)
        calls: list[tuple[str, bool | None]] = []
        monkeypatch.setattr(
            self.aur, 'publish',
            lambda pkgname, build_dir="build", is_new=None:
                calls.append((pkgname, is_new)) or {"pkgname": pkgname, "status": "published"})
        report = self.aur.publish_all([{"pkgname": "a", "status": "created"},
                                       {"pkgname": "b", "status": "updated"},
                                       {"pkgname": "c"}])
        assert calls == [("a", True), ("b", False), ("c", None)]
        assert len(report["published"]) == 3


class TestDryRun:
    """A dry run must be read-only: no source download, no state write, no publish.

    This is the guarantee that lets pull requests run the sync without any chance
    of reaching the AUR.
    """

    def test_build_dry_run_skips_download_and_state(self, monkeypatch: Any) -> None:
        monkeypatch.chdir(Path(__file__).resolve().parent.parent)
        monkeypatch.setattr(build_module, "fetch",
                            lambda cfg: ("v1.0.0", "https://example.com/x.AppImage", None, None))
        monkeypatch.setattr(build_module.aur, "info", lambda pkgname: {"Version": "1.0.0-1"})
        monkeypatch.setattr(build_module.aur, "remote_pkgbuild",
                            lambda pkgname: "pkgname=z\npkgver=1.0.0\npkgrel=1\n")

        def _boom(*args: Any, **kwargs: Any) -> None:
            raise AssertionError("a dry run must not download sources or persist state")

        monkeypatch.setattr(build_module, "sha256", _boom)
        monkeypatch.setattr(build_module, "save_state", _boom)

        # The live PKGBUILD differs from what we would render, so a republish is due;
        # the dry run must still stop short of the download and the state write.
        result = build_module.build("packages/buzz-appimage.yaml", dry_run=True)
        assert result == {"pkgname": "buzz-appimage", "status": "updated"}

    def test_run_all_dry_run_never_publishes(self, monkeypatch: Any, tmp_path: Any) -> None:
        (tmp_path / "packages").mkdir()
        (tmp_path / "packages" / "demo.yaml").write_text("pkgname: demo\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(run_all_module, "build",
                            lambda pkgfile, dry_run=False: {"pkgname": "demo", "status": "updated"})

        def _boom(*args: Any, **kwargs: Any) -> None:
            raise AssertionError("a dry run must never publish to AUR")

        monkeypatch.setattr(run_all_module, "publish_all", _boom)
        monkeypatch.setattr(sys, "argv", ["run_all.py", "--dry-run"])

        assert run_all_module.main() == 0
        report = json.loads((tmp_path / "report.json").read_text())
        assert report["summary"]["dry_run"] is True
        assert report["summary"]["published"] == 0
        assert report["updated"] == [{"pkgname": "demo", "status": "updated"}]

    def test_select_packages_scopes_to_touched_configs(self) -> None:
        all_pkgs = ["packages/a.yaml", "packages/b.yaml", "packages/c.yaml"]
        assert run_all_module.select_packages(["packages/b.yaml"], all_pkgs) == ["packages/b.yaml"]
        # A render-engine change can alter every package's PKGBUILD.
        assert run_all_module.select_packages(["templates/appimage.PKGBUILD.j2"], all_pkgs) == all_pkgs
        # A removed config has nothing left to check.
        assert run_all_module.select_packages(["packages/gone.yaml"], all_pkgs) == []

    def test_dry_run_is_scoped_and_still_never_publishes(self, monkeypatch: Any,
                                                        tmp_path: Any) -> None:
        (tmp_path / "packages").mkdir()
        for name in ("a", "b"):
            (tmp_path / "packages" / f"{name}.yaml").write_text(f"pkgname: {name}\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(run_all_module, "changed_files_since",
                            lambda ref: ["packages/b.yaml"])
        processed: list[str] = []

        def _record(pkgfile: str, dry_run: bool = False) -> dict[str, str]:
            processed.append(pkgfile)
            return {"pkgname": "b", "status": "updated"}

        def _boom(*args: Any, **kwargs: Any) -> None:
            raise AssertionError("a scoped dry run must never publish to AUR")

        monkeypatch.setattr(run_all_module, "build", _record)
        monkeypatch.setattr(run_all_module, "publish_all", _boom)
        monkeypatch.setattr(sys, "argv",
                            ["run_all.py", "--dry-run", "--changed-since", "origin/main"])

        assert run_all_module.main() == 0
        assert processed == ["packages/b.yaml"]


class TestCgitStaleness:
    """cgit lags the AUR git repo behind a publish; the RPC is authoritative.

    A lagging cgit copy used to be indistinguishable from a real packaging change, so
    the package got a pkgrel bump and a republish for content that was already live.
    """

    RPC = {"Version": "1.0.0-2", "Depends": ["faac", "gstreamer"]}
    CURRENT = 'pkgname=demo\npkgver=1.0.0\npkgrel=2\ndepends=("faac" "gstreamer")\n'
    LAGGING = 'pkgname=demo\npkgver=1.0.0\npkgrel=1\ndepends=("faac")\n'

    def test_current_pkgbuild_is_accepted(self) -> None:
        assert aur_module._pkgbuild_matches_rpc(self.CURRENT, self.RPC) is True

    def test_lagging_pkgrel_is_detected(self) -> None:
        assert aur_module._pkgbuild_matches_rpc(self.LAGGING, self.RPC) is False

    def test_lagging_depends_is_detected(self) -> None:
        text = self.CURRENT.replace('"gstreamer"', '"fuse2"')
        assert aur_module._pkgbuild_matches_rpc(text, self.RPC) is False

    def test_depends_order_is_not_staleness(self) -> None:
        text = 'pkgname=demo\npkgver=1.0.0\npkgrel=2\ndepends=("gstreamer" "faac")\n'
        assert aur_module._pkgbuild_matches_rpc(text, self.RPC) is True

    def test_remote_pkgbuild_reads_git_when_cgit_lags(self, monkeypatch: Any) -> None:
        read_from_git: list[str] = []
        monkeypatch.setattr(aur_module, "_cgit_pkgbuild", lambda pkgname: self.LAGGING)
        monkeypatch.setattr(aur_module, "_git_pkgbuild",
                            lambda pkgname: read_from_git.append(pkgname) or self.CURRENT)

        assert aur_module.remote_pkgbuild("demo", rpc_info=self.RPC) == self.CURRENT
        assert read_from_git == ["demo"]

    def test_remote_pkgbuild_does_not_clone_when_cgit_is_current(self, monkeypatch: Any) -> None:
        monkeypatch.setattr(aur_module, "_cgit_pkgbuild", lambda pkgname: self.CURRENT)
        monkeypatch.setattr(aur_module, "_git_pkgbuild",
                            lambda pkgname: pytest.fail("must not read git when cgit is current"))

        assert aur_module.remote_pkgbuild("demo", rpc_info=self.RPC) == self.CURRENT

    def test_git_pkgbuild_reads_the_clone_and_cleans_up(self, monkeypatch: Any) -> None:
        seen: list[str] = []

        def fake_git(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
            dest = cmd[-1]
            seen.append(dest)
            Path(dest, "PKGBUILD").write_text(self.CURRENT)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        monkeypatch.setattr(aur_module, "_git_run_with_retry", fake_git)

        assert aur_module._git_pkgbuild("demo") == self.CURRENT
        assert seen and not Path(seen[0]).exists()

    def test_git_pkgbuild_returns_none_when_the_clone_fails(self, monkeypatch: Any) -> None:
        monkeypatch.setattr(
            aur_module, "_git_run_with_retry",
            lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 128, "", "boom"))

        assert aur_module._git_pkgbuild("demo") is None

    def test_lagging_cgit_no_longer_forces_a_pkgrel_bump(self, monkeypatch: Any) -> None:
        """The real symptom: cgit serving a pre-publish revision of a live package."""
        repo = Path(__file__).resolve().parent.parent
        monkeypatch.chdir(repo)
        url = "https://example.com/Buzz_0.5.30_amd64.AppImage"
        cfg = yaml.safe_load((repo / "packages" / "buzz-appimage.yaml").read_text())

        # fetch() hands back an already-stripped tag plus the asset's sha256, so no
        # download happens on the way to the decision under test.
        monkeypatch.setattr(build_module, "fetch", lambda c: ("0.5.30", url, None, "0" * 64))
        monkeypatch.setattr(build_module.aur, "info", lambda pkgname: {"Version": "0.5.30-2"})
        monkeypatch.setattr(
            build_module.aur, "_cgit_pkgbuild",
            lambda pkgname: 'pkgname=buzz-appimage\npkgver=0.5.30\npkgrel=1\ndepends=("faac")\n')
        # ...while the git read returns what is actually published (pkgrel 2, gstreamer).
        published = build_module.render_pkgbuild(cfg, "0.5.30", 2, url, "SKIP")
        monkeypatch.setattr(build_module.aur, "_git_pkgbuild", lambda pkgname: published)

        # Up to date -> nothing to publish, instead of a bogus pkgrel bump to 3.
        assert build_module.build("packages/buzz-appimage.yaml") is None


class TestMultiArchAppImage:
    """A multi-arch AppImage needs one source per architecture.

    makepkg picks source_$CARCH/sha256sums_$CARCH at build time, so a single shared
    source silently ships (and runs) the x86_64 binary on aarch64.
    """

    CFG: dict[str, Any] = {
        "pkgname": "demo-bin",
        "aur_repo": "demo-bin",
        "type": "appimage",
        "arch": ["x86_64", "aarch64"],
        "pkgdesc": "demo",
        "url": "https://example.com",
        "license": ["MIT"],
        "appimage": {
            "appimage_name": "Demo-${pkgver}-${arch}.AppImage",
            "binary_name": "demo",
            "desktop": True,
            "icons": True,
        },
        "upstream": {
            "provider": "github",
            "repo": "owner/demo",
            "asset_regex": r"^Demo-${pkgver}-${arch}\.AppImage$",
        },
    }

    SOURCES: dict[str, dict[str, Any]] = {
        "x86_64": {
            "name": "Demo-${pkgver}-x86_64.AppImage",
            "url": "https://example.com/v1.0/Demo-1.0-x86_64.AppImage",
            "sha256": "a" * 64,
        },
        "aarch64": {
            "name": "Demo-${pkgver}-aarch64.AppImage",
            "url": "https://example.com/v1.0/Demo-1.0-aarch64.AppImage",
            "sha256": "b" * 64,
        },
    }

    def render(self, sources: dict[str, dict[str, Any]] | None = None) -> str:
        return build_module.render_pkgbuild(
            self.CFG, "1.0", 1, "https://example.com/ignored.AppImage", "ignored", sources,
        )

    def test_each_architecture_gets_its_own_source(self) -> None:
        pkgbuild = self.render(self.SOURCES)
        assert ('source_x86_64=("${url}/v${pkgver}/${_appimage_x86_64}")') in pkgbuild
        assert ('source_aarch64=("${url}/v${pkgver}/${_appimage_aarch64}")') in pkgbuild
        # The URL basename is the source name, so no filename:: prefix is needed.
        assert "::" not in pkgbuild
        # No single shared source/sum pair may survive.
        assert not re.search(r"^(source|sha256sums)=", pkgbuild, re.MULTILINE)

    def test_each_architecture_gets_its_own_checksum(self) -> None:
        pkgbuild = self.render(self.SOURCES)
        assert f"sha256sums_x86_64=('{'a' * 64}')" in pkgbuild
        assert f"sha256sums_aarch64=('{'b' * 64}')" in pkgbuild

    def test_appimage_is_resolved_for_the_architecture_being_built(self) -> None:
        pkgbuild = self.render(self.SOURCES)
        assert 'x86_64) _appimage="${_appimage_x86_64}" ;;' in pkgbuild
        assert 'aarch64) _appimage="${_appimage_aarch64}" ;;' in pkgbuild
        assert 'noextract=("${_appimage}")' in pkgbuild

    def test_single_arch_render_is_unchanged(self) -> None:
        pkgbuild = self.render(None)
        assert '_appimage="Demo-${pkgver}-${arch}.AppImage"' in pkgbuild
        assert 'sha256sums=(\'ignored\')' in pkgbuild
        assert "source_x86_64" not in pkgbuild

    def test_checksums_alone_are_not_a_packaging_change(self) -> None:
        """A stale checksum must not force a pkgrel bump on a multi-arch package."""
        older = dict(self.SOURCES)
        older["aarch64"] = {**self.SOURCES["aarch64"], "sha256": "c" * 64}
        assert (build_module._pkgbuild_signature(self.render(self.SOURCES))
                == build_module._pkgbuild_signature(self.render(older)))

    def test_sources_are_named_after_the_asset_with_symbolic_version(
        self, monkeypatch: Any,
    ) -> None:
        seen: list[str] = []

        def fake_fetch(cfg: dict[str, Any]) -> tuple[str, str, int, str]:
            arch = cfg["arch"][0]
            seen.append(arch)
            return ("1.0", f"https://example.com/v1.0/Demo-1.0-{arch}.AppImage", 7, arch)

        monkeypatch.setattr(build_module, "fetch", fake_fetch)
        sources = build_module.fetch_arch_sources(self.CFG)

        assert seen == ["x86_64", "aarch64"]
        assert sources["aarch64"]["name"] == "Demo-${pkgver}-aarch64.AppImage"
        assert sources["x86_64"]["sha256"] == "x86_64"
        assert sources["x86_64"]["tag"] == "1.0"

    def test_architectures_on_different_releases_are_rejected(
        self, monkeypatch: Any,
    ) -> None:
        tags = iter(["1.0", "1.1"])
        monkeypatch.setattr(
            build_module, "fetch",
            lambda cfg: (next(tags), "https://example.com/x.AppImage", None, None))

        with pytest.raises(RuntimeError, match="different releases"):
            build_module.fetch_arch_sources(self.CFG)

    def test_irori_bin_publishes_both_architectures(self, monkeypatch: Any) -> None:
        """End to end: the config reaches render() with a source for each architecture."""
        repo = Path(__file__).resolve().parent.parent
        monkeypatch.chdir(repo)
        cfg = yaml.safe_load((repo / "packages" / "irori-bin.yaml").read_text())
        assert cfg["arch"] == ["x86_64", "aarch64"]

        def fake_fetch(cfg: dict[str, Any]) -> tuple[str, str, int, str]:
            arch = cfg["arch"][0]
            return ("1.4.1", f"https://github.com/irori-app/irori/releases/download/v1.4.1/"
                            f"Irori-1.4.1-{arch}.AppImage", 1, arch * 8)

        monkeypatch.setattr(build_module, "fetch", fake_fetch)
        monkeypatch.setattr(build_module.aur, "info", lambda pkgname: None)

        assert build_module.build("packages/irori-bin.yaml", dry_run=True) == {
            "pkgname": "irori-bin", "status": "created"}

        pkgbuild = (repo / "build" / "irori-bin" / "PKGBUILD").read_text()
        assert "arch=(x86_64 aarch64)" in pkgbuild
        assert ('source_aarch64=("https://github.com/irori-app/irori/releases/'
                'download/v${pkgver}/${_appimage_aarch64}")') in pkgbuild
        assert f"sha256sums_aarch64=('{'aarch64' * 8}')" in pkgbuild


class TestMultiArchBinary:
    """A multi-arch tarball package needs a source per architecture too."""

    CFG: dict[str, Any] = {
        "pkgname": "demo-bin",
        "aur_repo": "demo-bin",
        "type": "binary",
        "arch": ["x86_64", "aarch64"],
        "pkgdesc": "demo",
        "url": "https://example.com",
        "license": ["MIT"],
        "binary": {"binary_name": "demo"},
        "upstream": {"provider": "github", "repo": "owner/demo",
                     "asset_regex": r"^demo-${pkgver}-linux-${arch}\.tar\.gz$",
                     "extract": "tar"},
    }

    SOURCES: dict[str, dict[str, Any]] = {
        "x86_64": {
            "name": "demo-${pkgver}-linux-amd64.tar.gz",
            "url": "https://example.com/v1.0/demo-1.0-linux-amd64.tar.gz",
            "sha256": "a" * 64,
        },
        "aarch64": {
            "name": "demo-${pkgver}-linux-arm64.tar.gz",
            "url": "https://example.com/v1.0/demo-1.0-linux-arm64.tar.gz",
            "sha256": "b" * 64,
        },
    }

    def test_each_architecture_gets_its_own_source_and_sum(self) -> None:
        pkgbuild = build_module.render_pkgbuild(
            self.CFG, "1.0", 1, "https://example.com/ignored.tar.gz", "ignored", self.SOURCES)
        assert ('source_x86_64=("${url}/v${pkgver}/'
                "demo-${pkgver}-linux-amd64.tar.gz\")") in pkgbuild
        assert ('source_aarch64=("${url}/v${pkgver}/'
                "demo-${pkgver}-linux-arm64.tar.gz\")") in pkgbuild
        assert f"sha256sums_x86_64=('{'a' * 64}')" in pkgbuild
        assert f"sha256sums_aarch64=('{'b' * 64}')" in pkgbuild
        assert not re.search(r"^(source|sha256sums)=", pkgbuild, re.MULTILINE)
        assert "::" not in pkgbuild

    def test_tar_source_needs_no_prepare(self) -> None:
        pkgbuild = build_module.render_pkgbuild(
            self.CFG, "1.0", 1, "https://example.com/ignored.tar.gz", "ignored", self.SOURCES)
        assert "prepare()" not in pkgbuild
        assert "tar -xf" not in pkgbuild

    def test_single_arch_binary_source_is_symbolic(self) -> None:
        cfg = {**self.CFG, "arch": ["x86_64"]}
        pkgbuild = build_module.render_pkgbuild(
            cfg, "1.0", 1,
            "https://example.com/v1.0/demo-1.0-linux-amd64.tar.gz", "a" * 64)
        assert ('source=("${url}/v${pkgver}/'
                "demo-${pkgver}-linux-amd64.tar.gz\")") in pkgbuild
        assert "::" not in pkgbuild
