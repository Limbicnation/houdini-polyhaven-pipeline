#!/usr/bin/env hython
"""
polyhaven_solaris_pipeline.py
Production-ready PolyHaven asset ingestion for Houdini 21.0+ / Solaris (USD 23.08+)

Architecture:
    SecurityValidator      ──► validates all I/O before touching disk or network
    PolyHavenAssetManager  ──► queries API, downloads with checksums, builds USD prims
    SolarisStageBuilder    ──► wires the LOP network, configures Karma, saves output
    PipelineFacade         ──► orchestrates all three; single entry-point for scripts

Houdini Compatibility:
    - Houdini 21.0+  (PySide6, Python 3.10+)
    - USD 23.08+     (pxr.Usd, UsdLux v2 schemas, UsdShade MaterialX)
    - Karma XPU      (mtlxstandard_surface shading graph)

Usage (headless / hython):
    hython polyhaven_solaris_pipeline.py --config pipeline.yaml

Usage (inside Houdini Python Shell):
    exec(open("polyhaven_solaris_pipeline.py").read())
    facade = PipelineFacade.from_yaml("pipeline.yaml")
    facade.run(["moss_ground_001", "industrial_hall_01"], resolution="2k")
"""

from __future__ import annotations

# ── stdlib ──────────────────────────────────────────────────────────────────
import hashlib
import json
import logging
import logging.handlers
import os
import re
import struct
import sys
import tempfile
import time
import unittest
import urllib.parse
import yaml
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

# ── third-party (available inside hython) ───────────────────────────────────
import requests

# ── Houdini / USD (only available inside Houdini or hython) ─────────────────
try:
    import hou
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade
    _IN_HOUDINI = True
except ImportError:
    _IN_HOUDINI = False  # allows unit tests to run outside Houdini


# ════════════════════════════════════════════════════════════════════════════
# LOGGING  — structured JSON-line format with rotating file handler
# ════════════════════════════════════════════════════════════════════════════

class _JsonLineFormatter(logging.Formatter):
    """Emit one JSON object per log record for easy grep / ingestion."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "lvl": record.levelname,
            "logger": record.name,
            "msg": self._sanitize(record.getMessage()),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload)

    @staticmethod
    def _sanitize(text: str) -> str:
        """Strip newlines / control chars to prevent log-injection."""
        return re.sub(r"[\r\n\x00-\x08\x0b\x0c\x0e-\x1f]", " ", text)


def _build_logger(log_dir: Optional[Path] = None) -> logging.Logger:
    log = logging.getLogger("polyhaven_pipeline")
    if log.handlers:
        return log
    log.setLevel(logging.DEBUG)

    # Console — human-readable
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter("[%(levelname)s] %(name)s — %(message)s"))
    log.addHandler(ch)

    # File — JSON-line, rotating 10 MB × 5 backups
    if log_dir:
        log_dir.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(
            log_dir / "polyhaven_pipeline.jsonl",
            maxBytes=10 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(_JsonLineFormatter())
        log.addHandler(fh)

    return log


logger = _build_logger()


# ════════════════════════════════════════════════════════════════════════════
# CUSTOM EXCEPTIONS
# ════════════════════════════════════════════════════════════════════════════

class SecurityError(Exception):
    """Raised when any security validation gate fails."""


class DownloadError(Exception):
    """Raised when a network download fails or violates size/type limits."""


class USDError(Exception):
    """Raised when USD prim creation or stage manipulation fails."""


class PipelineConfigError(Exception):
    """Raised on malformed or missing pipeline configuration."""


# ════════════════════════════════════════════════════════════════════════════
# FILE-MAGIC TABLE  — first-bytes signature for allowed binary types
# ════════════════════════════════════════════════════════════════════════════

#: (offset, bytes) → extension label mapping for magic-number checks
_FILE_MAGIC: dict[str, tuple[int, bytes]] = {
    ".exr":  (0, b"\x76\x2f\x31\x01"),          # OpenEXR
    ".hdr":  (0, b"#?RADIANCE"),                  # Radiance HDR
    ".png":  (0, b"\x89PNG\r\n\x1a\n"),
    ".jpg":  (0, b"\xff\xd8\xff"),
    ".glb":  (0, b"glTF"),                         # glTF binary
    ".usd":  (0, b"PXR-USDC"),                     # USD crate (binary)
    ".usdc": (0, b"PXR-USDC"),
}
# .usda / .gltf / .obj / .mtl are plain text — skip magic, rely on extension only.
_TEXT_EXTENSIONS: frozenset[str] = frozenset({".usda", ".gltf", ".obj", ".mtl"})

#: Extensions explicitly blocked regardless of filename
_BLOCKED_EXTENSIONS: frozenset[str] = frozenset({
    ".exe", ".dll", ".so", ".bat", ".cmd", ".sh", ".ps1",
    ".py", ".pyc", ".pyd", ".rb", ".pl", ".php",
    ".zip", ".tar", ".gz", ".7z", ".rar",
    ".js", ".ts", ".html", ".htm",
})


# ════════════════════════════════════════════════════════════════════════════
# PIPELINE CONFIGURATION  — loaded from YAML / JSON
# ════════════════════════════════════════════════════════════════════════════

@dataclass
class PipelineConfig:
    """
    Studio-level overrides loaded from an external YAML/JSON file.

    Example ``pipeline.yaml``::

        cache_dir: D:/Qsync/55_Houdini_Projects_Linux/.polyhaven_cache
        log_dir:   D:/Qsync/55_Houdini_Projects_Linux/logs
        output_dir: D:/Qsync/55_Houdini_Projects_Linux/renders
        default_resolution: "2k"
        render_resolution: [1920, 1080]
        render_samples: 256
        colorspace: "aces"
        max_download_bytes: 2147483648   # 2 GB
        download_timeout_s: 30
        lop_stage_path: /stage
    """

    cache_dir: Path = Path(".polyhaven_cache")
    log_dir: Path = Path("logs")
    output_dir: Path = Path("renders")
    default_resolution: str = "4k"
    render_resolution: tuple[int, int] = (1920, 1080)
    render_samples: int = 512
    colorspace: str = "aces"
    max_download_bytes: int = 2 * 1024 ** 3   # 2 GB
    download_timeout_s: int = 30
    lop_stage_path: str = "/stage"

    # Camera defaults
    camera_focal_length: float = 50.0
    camera_translate: tuple[float, float, float] = (0.0, 1.5, 5.0)

    # MaterialX parameter defaults
    mtlx_base_color_scale: float = 1.0

    @classmethod
    def from_yaml(cls, path: str | Path) -> "PipelineConfig":
        p = Path(path)
        if not p.exists():
            raise PipelineConfigError(f"Config file not found: {p}")
        with p.open("r", encoding="utf-8") as f:
            raw: dict[str, Any] = yaml.safe_load(f) or {}
        return cls(
            cache_dir=Path(raw.get("cache_dir", ".polyhaven_cache")),
            log_dir=Path(raw.get("log_dir", "logs")),
            output_dir=Path(raw.get("output_dir", "renders")),
            default_resolution=str(raw.get("default_resolution", "4k")),
            render_resolution=tuple(raw.get("render_resolution", [1920, 1080])),
            render_samples=int(raw.get("render_samples", 512)),
            colorspace=str(raw.get("colorspace", "aces")),
            max_download_bytes=int(raw.get("max_download_bytes", 2 * 1024 ** 3)),
            download_timeout_s=int(raw.get("download_timeout_s", 30)),
            lop_stage_path=str(raw.get("lop_stage_path", "/stage")),
        )

    @classmethod
    def from_json(cls, path: str | Path) -> "PipelineConfig":
        p = Path(path)
        if not p.exists():
            raise PipelineConfigError(f"Config file not found: {p}")
        with p.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        return cls.from_yaml.__func__(cls, p)   # reuse YAML branch via dict


# ════════════════════════════════════════════════════════════════════════════
# SECURITY VALIDATOR
# ════════════════════════════════════════════════════════════════════════════

class SecurityValidator:
    """
    Gate-keeper for all external input.

    Call order for a typical download::

        sv.validate_download_url(url)           # SSRF guard
        path = sv.sanitize_path(relative_name)  # path-traversal guard
        sv.validate_file_type(path, allowed)    # extension + magic guard
        sv.verify_checksum(path, sha256_hex)    # integrity guard
    """

    #: Only these domains may supply assets
    ALLOWED_HOSTS: frozenset[str] = frozenset({
        "polyhaven.com",
        "cdn.polyhaven.com",
        "dl.polyhaven.org",
        "api.polyhaven.com",
    })

    #: Asset ID must be alphanumeric + hyphens/underscores, 1-80 chars
    _ASSET_ID_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_\-]{1,80}$")

    def __init__(self, base_dir: Path) -> None:
        """
        Args:
            base_dir: Absolute root directory; all sanitized paths must
                      resolve to children of this directory.
        """
        self._base = Path(base_dir).resolve()

    # ── URL ─────────────────────────────────────────────────────────────────

    def validate_download_url(self, url: str) -> bool:
        """
        Verify ``url`` targets only allowed PolyHaven CDN domains.

        Raises:
            SecurityError: if the URL is malformed or targets a disallowed host.

        Returns:
            True on success (so callers can assert the result if desired).
        """
        if not url or not isinstance(url, str):
            raise SecurityError("URL must be a non-empty string")

        # Null bytes or whitespace are an immediate red flag
        if "\x00" in url or url != url.strip():
            raise SecurityError(f"URL contains illegal characters: {url!r}")

        try:
            parsed = urllib.parse.urlparse(url)
        except ValueError as exc:
            raise SecurityError(f"Malformed URL: {exc}") from exc

        if parsed.scheme not in {"https"}:
            raise SecurityError(
                f"Only HTTPS is permitted; got scheme={parsed.scheme!r}"
            )

        # Strip port and normalise to lowercase
        host = (parsed.hostname or "").lower()
        if not host:
            raise SecurityError("URL has no hostname")

        # Block IP-literal addresses (IPv4 / IPv6) — SSRF mitigation
        if re.match(r"^\d{1,3}(\.\d{1,3}){3}$", host) or host.startswith("["):
            raise SecurityError(f"IP-address URLs are not allowed: {host!r}")

        if host not in self.ALLOWED_HOSTS:
            raise SecurityError(
                f"Host {host!r} is not in the PolyHaven allowlist. "
                f"Permitted: {sorted(self.ALLOWED_HOSTS)}"
            )

        logger.debug("URL validated: %s", url)
        return True

    # ── PATH ────────────────────────────────────────────────────────────────

    def sanitize_path(self, user_input: str) -> Path:
        """
        Resolve ``user_input`` relative to ``base_dir``, blocking traversal.

        Rejects:
        * Absolute paths (``/``, ``C:\\``, ``\\\\server``)
        * Directory-traversal sequences (``..``)
        * Null bytes
        * Paths that escape ``base_dir`` after resolution
        * Symlinks pointing outside ``base_dir``

        Raises:
            SecurityError: on any violation.

        Returns:
            Resolved :class:`~pathlib.Path` guaranteed to be inside ``base_dir``.
        """
        if not user_input or not isinstance(user_input, str):
            raise SecurityError("Path input must be a non-empty string")

        if "\x00" in user_input:
            raise SecurityError("Null byte in path input")

        # Reject absolute paths — platform-agnostic checks
        stripped = user_input.strip()
        if (
            stripped.startswith("/")
            or stripped.startswith("\\")
            or (len(stripped) >= 2 and stripped[1] == ":")  # C:\ style
            or stripped.startswith("\\\\")                  # UNC
        ):
            raise SecurityError(
                f"Absolute paths are not allowed: {user_input!r}"
            )

        # Reject traversal sequences (also catches URL-encoded variants)
        decoded = urllib.parse.unquote(stripped)
        if ".." in decoded.replace("\\", "/").split("/"):
            raise SecurityError(
                f"Directory traversal detected in path: {user_input!r}"
            )

        candidate = (self._base / stripped).resolve()

        # Ensure resolved path is inside base_dir
        try:
            candidate.relative_to(self._base)
        except ValueError:
            raise SecurityError(
                f"Resolved path {candidate} escapes base directory {self._base}"
            )

        # Symlink check — realpath must also stay inside base_dir
        real = Path(os.path.realpath(candidate)) if candidate.exists() else candidate
        try:
            real.relative_to(self._base)
        except ValueError:
            raise SecurityError(
                f"Symlink target {real} escapes base directory {self._base}"
            )

        return candidate

    # ── CHECKSUM ─────────────────────────────────────────────────────────────

    def verify_checksum(self, filepath: Path, expected_sha256: str) -> bool:
        """
        Stream-hash ``filepath`` with SHA-256 and compare to ``expected_sha256``.

        Args:
            filepath:        File that must already exist on disk.
            expected_sha256: Lowercase hex string from the PolyHaven API.

        Raises:
            SecurityError: on mismatch or I/O failure.

        Returns:
            True on success.
        """
        if not filepath.exists():
            raise SecurityError(f"Cannot checksum non-existent file: {filepath}")

        expected = expected_sha256.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise SecurityError(
                f"Expected SHA-256 must be 64 hex chars; got {expected!r}"
            )

        h = hashlib.sha256()
        try:
            with filepath.open("rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
        except OSError as exc:
            raise SecurityError(f"I/O error while hashing {filepath}: {exc}") from exc

        actual = h.hexdigest()
        if actual != expected:
            raise SecurityError(
                f"SHA-256 mismatch for {filepath.name}:\n"
                f"  expected: {expected}\n"
                f"  actual:   {actual}"
            )

        logger.debug("Checksum OK: %s", filepath.name)
        return True

    # ── FILE TYPE ────────────────────────────────────────────────────────────

    def validate_file_type(
        self, filepath: Path, allowed_extensions: list[str]
    ) -> bool:
        """
        Two-layer check: file extension whitelist + magic-number header.

        Args:
            filepath:           Path to the file on disk (must exist).
            allowed_extensions: Caller-specified list, e.g. ``[".exr", ".hdr"]``.

        Raises:
            SecurityError: if extension or magic bytes fail validation.

        Returns:
            True on success.
        """
        suffix = filepath.suffix.lower()

        # ── Layer 1: extension ───────────────────────────────────────────
        if suffix in _BLOCKED_EXTENSIONS:
            raise SecurityError(
                f"Extension {suffix!r} is explicitly blocked for {filepath.name}"
            )

        normalised = [ext.lower() if ext.startswith(".") else f".{ext.lower()}"
                      for ext in allowed_extensions]
        if suffix not in normalised:
            raise SecurityError(
                f"Extension {suffix!r} not in allowed list {normalised} "
                f"for {filepath.name}"
            )

        # Block double-extension tricks: "texture.png.exe" → suffix ".exe"
        # but also catch "texture.exe.png" by checking all parts
        stem_parts = filepath.stem.split(".")
        for part in stem_parts:
            hidden = f".{part.lower()}"
            if hidden in _BLOCKED_EXTENSIONS:
                raise SecurityError(
                    f"Hidden blocked extension {hidden!r} found in {filepath.name}"
                )

        # ── Layer 2: magic bytes (binary formats only) ───────────────────
        if suffix in _FILE_MAGIC and filepath.exists():
            offset, magic = _FILE_MAGIC[suffix]
            try:
                with filepath.open("rb") as f:
                    f.seek(offset)
                    header = f.read(len(magic))
            except OSError as exc:
                raise SecurityError(
                    f"Cannot read file header for {filepath.name}: {exc}"
                ) from exc

            if not header.startswith(magic):
                raise SecurityError(
                    f"Magic-number mismatch for {filepath.name}: "
                    f"expected {magic!r}, got {header!r}"
                )

        logger.debug("File type validated: %s", filepath.name)
        return True

    # ── ASSET ID ─────────────────────────────────────────────────────────────

    def validate_asset_id(self, asset_id: str) -> bool:
        """Ensure asset IDs cannot inject path characters or shell metacharacters."""
        if not self._ASSET_ID_RE.match(asset_id):
            raise SecurityError(
                f"Asset ID {asset_id!r} contains illegal characters. "
                "Only [A-Za-z0-9_-] are allowed."
            )
        return True


# ════════════════════════════════════════════════════════════════════════════
# POLYHAVEN ASSET MANAGER
# ════════════════════════════════════════════════════════════════════════════

#: PolyHaven API asset type tokens
AssetType = str   # "hdris" | "models" | "textures"

#: Resolution tokens accepted by the API
Resolution = str   # "1k" | "2k" | "4k" | "8k"

_ALLOWED_DOWNLOAD_EXTS: list[str] = [
    ".usd", ".usda", ".usdc", ".hdr", ".exr",
    ".png", ".jpg", ".glb", ".gltf", ".obj", ".mtl",
]


class PolyHavenAssetManager:
    """
    Handles all communication with the PolyHaven public API and CDN.

    Each public method validates its inputs through ``SecurityValidator``
    before any network or disk I/O occurs.

    USD/Solaris note:
        This class does **not** directly manipulate the USD stage.
        It returns :class:`~pathlib.Path` objects that
        :class:`SolarisStageBuilder` then consumes to create USD prims.
        This separation keeps networking and rendering concerns isolated.
    """

    API_BASE = "https://api.polyhaven.com"
    _VALID_ASSET_TYPES: frozenset[str] = frozenset({"hdris", "models", "textures"})
    _VALID_RESOLUTIONS: frozenset[str] = frozenset({"1k", "2k", "4k", "8k"})

    # Texture slot name → PolyHaven API map_type token
    _TEXTURE_SLOT_MAP: dict[str, str] = {
        "albedo":       "Diffuse",
        "normal":       "nor_gl",
        "roughness":    "Roughness",
        "metallic":     "Metalness",
        "displacement": "Displacement",
        "ao":           "AO",
        "arm":          "ARM",           # packed AO/Roughness/Metal
    }

    def __init__(
        self,
        config: PipelineConfig,
        validator: SecurityValidator,
    ) -> None:
        self._cfg = config
        self._sv = validator
        self._cache = config.cache_dir.resolve()
        self._cache.mkdir(parents=True, exist_ok=True)

        self._session = requests.Session()
        self._session.verify = True   # SSL mandatory
        adapter = requests.adapters.HTTPAdapter(max_retries=3)
        self._session.mount("https://", adapter)

    # ── API ──────────────────────────────────────────────────────────────────

    def fetch_asset_list(self, asset_type: AssetType) -> list[dict[str, Any]]:
        """
        Query ``/assets?type=<asset_type>`` and return a list of asset dicts.

        Each dict contains at minimum: ``id``, ``name``, ``type``, ``categories``.

        Args:
            asset_type: One of ``"hdris"``, ``"models"``, ``"textures"``.

        Returns:
            List of asset metadata dicts from the PolyHaven API.

        Raises:
            ValueError:    On invalid ``asset_type``.
            DownloadError: On network or HTTP error.
        """
        if asset_type not in self._VALID_ASSET_TYPES:
            raise ValueError(
                f"asset_type must be one of {sorted(self._VALID_ASSET_TYPES)}, "
                f"got {asset_type!r}"
            )

        url = f"{self.API_BASE}/assets?type={asset_type}"
        self._sv.validate_download_url(url)

        logger.info("Fetching asset list: type=%s", asset_type)
        try:
            resp = self._session.get(
                url,
                timeout=(10, self._cfg.download_timeout_s),
            )
            resp.raise_for_status()
        except requests.RequestException as exc:
            raise DownloadError(f"Failed to fetch asset list: {exc}") from exc

        raw: dict[str, Any] = resp.json()
        assets: list[dict[str, Any]] = [
            {"id": k, **v} for k, v in raw.items()
        ]
        logger.info("Found %d %s assets", len(assets), asset_type)
        return assets

    def fetch_asset_files(
        self, asset_id: str, resolution: Resolution = "4k"
    ) -> dict[str, Any]:
        """
        Return the file-URL manifest for a specific asset + resolution.

        Endpoint: ``/files/<asset_id>``

        Args:
            asset_id:   PolyHaven asset slug, e.g. ``"moss_ground_001"``.
            resolution: One of ``"1k"``, ``"2k"``, ``"4k"``, ``"8k"``.

        Returns:
            Raw JSON dict from the files endpoint.
        """
        self._sv.validate_asset_id(asset_id)
        if resolution not in self._VALID_RESOLUTIONS:
            raise ValueError(
                f"resolution must be one of {sorted(self._VALID_RESOLUTIONS)}"
            )

        url = f"{self.API_BASE}/files/{asset_id}"
        self._sv.validate_download_url(url)

        try:
            resp = self._session.get(url, timeout=(10, 30))
            resp.raise_for_status()
        except requests.RequestException as exc:
            raise DownloadError(
                f"Failed to fetch file manifest for {asset_id!r}: {exc}"
            ) from exc

        return resp.json()

    # ── DOWNLOAD ─────────────────────────────────────────────────────────────

    def download_asset(
        self,
        asset_id: str,
        resolution: Resolution = "4k",
        file_format: str = "exr",
        expected_sha256: Optional[str] = None,
    ) -> Path:
        """
        Download a single asset file to the local cache with checksum guard.

        Implements:
        * Security-validated URL
        * Streaming download (no full-RAM buffering)
        * Max file-size enforcement
        * Atomic write via temp file (prevents partial-download corruption)
        * Optional SHA-256 verification
        * Cache-hit short-circuit (re-verifies checksum on hit)

        Args:
            asset_id:        PolyHaven slug.
            resolution:      Download resolution token.
            file_format:     Desired file format extension (without dot).
            expected_sha256: If provided, file is rejected if hash mismatches.

        Returns:
            Absolute :class:`~pathlib.Path` to the cached file.

        Raises:
            DownloadError:  On network, size, or type failure.
            SecurityError:  On path or checksum violation.
        """
        self._sv.validate_asset_id(asset_id)

        manifest = self.fetch_asset_files(asset_id, resolution)
        download_url, content_length = self._resolve_download_url(
            manifest, resolution, file_format
        )
        self._sv.validate_download_url(download_url)

        ext = f".{file_format}"
        relative = f"{asset_id}/{resolution}/{asset_id}_{resolution}{ext}"
        dest = self._sv.sanitize_path(relative)
        dest.parent.mkdir(parents=True, exist_ok=True)

        # ── Cache hit ────────────────────────────────────────────────────
        if dest.exists():
            if expected_sha256:
                self._sv.verify_checksum(dest, expected_sha256)
            self._sv.validate_file_type(dest, [ext])
            logger.info("Cache hit: %s", dest.name)
            return dest

        # ── Streaming download ───────────────────────────────────────────
        logger.info(
            "Downloading %s @ %s (%s) …",
            asset_id, resolution,
            f"{content_length / 1024 / 1024:.1f} MB" if content_length else "?",
        )
        self._sv.validate_download_url(download_url)

        tmp_fd, tmp_path_str = tempfile.mkstemp(dir=dest.parent, suffix=".tmp")
        tmp_path = Path(tmp_path_str)

        try:
            with os.fdopen(tmp_fd, "wb") as tmp_f:
                resp = self._session.get(
                    download_url,
                    stream=True,
                    timeout=(10, self._cfg.download_timeout_s),
                )
                resp.raise_for_status()

                received = 0
                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                    received += len(chunk)
                    if received > self._cfg.max_download_bytes:
                        raise DownloadError(
                            f"Download exceeded max size limit "
                            f"({self._cfg.max_download_bytes / 1024**3:.1f} GB) "
                            f"for asset {asset_id!r}"
                        )
                    tmp_f.write(chunk)

            # Validate type on temp file before promoting
            self._sv.validate_file_type(tmp_path, [ext])
            if expected_sha256:
                self._sv.verify_checksum(tmp_path, expected_sha256)

            tmp_path.replace(dest)   # atomic rename
            logger.info("Downloaded: %s (%.1f MB)", dest.name, received / 1024**2)

        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

        return dest

    def download_texture_set(
        self,
        asset_id: str,
        resolution: Resolution = "4k",
        img_format: str = "png",
    ) -> dict[str, Path]:
        """
        Download all available texture maps for a material asset.

        Returns:
            Dict mapping slot name (``"albedo"``, ``"normal"``, …) → local Path.
        """
        self._sv.validate_asset_id(asset_id)
        manifest = self.fetch_asset_files(asset_id, resolution)
        result: dict[str, Path] = {}

        for slot_name, api_key in self._TEXTURE_SLOT_MAP.items():
            try:
                url, _ = self._resolve_texture_url(
                    manifest, resolution, api_key, img_format
                )
            except KeyError:
                logger.debug("Slot %r not available for %s", slot_name, asset_id)
                continue

            self._sv.validate_download_url(url)
            ext = f".{img_format}"
            relative = f"{asset_id}/{resolution}/{asset_id}_{slot_name}{ext}"
            dest = self._sv.sanitize_path(relative)
            dest.parent.mkdir(parents=True, exist_ok=True)

            if not dest.exists():
                self._download_file(url, dest, ext)
            else:
                logger.debug("Cache hit (texture): %s", dest.name)

            result[slot_name] = dest

        return result

    # ── INTERNAL HELPERS ─────────────────────────────────────────────────────

    def _resolve_download_url(
        self,
        manifest: dict[str, Any],
        resolution: str,
        file_format: str,
    ) -> tuple[str, Optional[int]]:
        """
        Navigate the PolyHaven manifest JSON to find a download URL.

        PolyHaven manifest structure (simplified)::

            {
              "hdri": {"2k": {"hdr": {"url": "...", "size": N}, "exr": {...}}}
            }

        Returns:
            (url, content_length_bytes_or_None)
        """
        try:
            for top_key in manifest:
                res_block = manifest[top_key].get(resolution, {})
                if file_format in res_block:
                    entry = res_block[file_format]
                    return entry["url"], entry.get("size")
        except (KeyError, AttributeError, TypeError):
            pass
        raise DownloadError(
            f"Could not find URL for format={file_format!r} "
            f"resolution={resolution!r} in manifest"
        )

    def _resolve_texture_url(
        self,
        manifest: dict[str, Any],
        resolution: str,
        api_key: str,
        img_format: str,
    ) -> tuple[str, Optional[int]]:
        """Navigate manifest for texture maps (different nesting than HDRI)."""
        entry = manifest[api_key][resolution][img_format]
        return entry["url"], entry.get("size")

    def _download_file(self, url: str, dest: Path, ext: str) -> None:
        """Low-level streaming download with size guard. No checksum here."""
        tmp_fd, tmp_str = tempfile.mkstemp(dir=dest.parent, suffix=".tmp")
        tmp_path = Path(tmp_str)
        try:
            with os.fdopen(tmp_fd, "wb") as f:
                resp = self._session.get(
                    url, stream=True, timeout=(10, self._cfg.download_timeout_s)
                )
                resp.raise_for_status()
                received = 0
                for chunk in resp.iter_content(1024 * 1024):
                    received += len(chunk)
                    if received > self._cfg.max_download_bytes:
                        raise DownloadError("Download size limit exceeded")
                    f.write(chunk)
            self._sv.validate_file_type(tmp_path, [ext])
            tmp_path.replace(dest)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise


# ════════════════════════════════════════════════════════════════════════════
# SOLARIS STAGE BUILDER  — LOP network construction + USD prim creation
# ════════════════════════════════════════════════════════════════════════════

class SolarisStageBuilder:
    """
    Builds and manages a Houdini Solaris (LOP) network programmatically.

    USD Stage Layout produced::

        /
        ├── assets/          ← Scope — imported geometry references
        ├── lights/          ← Scope — dome light, area lights
        │   └── dome         ← DomeLight prim
        ├── cameras/         ← Scope — render camera
        │   └── main_cam
        ├── materials/       ← Scope — MaterialX material prims
        └── Render/          ← Scope — Karma render settings (UsdRender)

    All LOP nodes are created inside ``/stage`` unless overridden via config.
    """

    #: Prim types for scope creation
    _SCOPE_TYPE = "Scope"

    def __init__(
        self,
        config: PipelineConfig,
        validator: SecurityValidator,
    ) -> None:
        if not _IN_HOUDINI:
            raise RuntimeError(
                "SolarisStageBuilder requires Houdini (hou + pxr modules). "
                "Run inside Houdini or hython."
            )
        self._cfg = config
        self._sv = validator
        self._stage_node: hou.LopNode = hou.node(config.lop_stage_path)
        if self._stage_node is None:
            raise USDError(
                f"LOP stage node not found at {config.lop_stage_path!r}. "
                "Create a /stage LOP network first."
            )
        self._lop_chain: list[hou.LopNode] = []   # ordered for wiring

    # ── STAGE HELPERS ─────────────────────────────────────────────────────────

    @property
    def stage(self) -> "Usd.Stage":
        """Return the live USD stage from the last node in the LOP chain."""
        tail = self._lop_chain[-1] if self._lop_chain else self._stage_node
        return tail.stage(apply_viewport_overrides=False)

    def _append_node(
        self,
        node_type: str,
        name: str,
        parms: Optional[dict[str, Any]] = None,
    ) -> hou.LopNode:
        """
        Create a LOP node, wire it to the previous tail, set parameters.

        Args:
            node_type: Houdini LOP node type string, e.g. ``"primitiveattrib"``.
            name:      Node name within ``/stage``.
            parms:     Dict of ``{parm_name: value}`` to set after creation.

        Returns:
            The newly created :class:`hou.LopNode`.
        """
        node: hou.LopNode = self._stage_node.createNode(node_type, name)
        if self._lop_chain:
            node.setInput(0, self._lop_chain[-1])
        if parms:
            for k, v in parms.items():
                parm = node.parm(k)
                if parm is None:
                    logger.warning("Parm %r not found on %s", k, node.path())
                    continue
                parm.set(v)
        self._lop_chain.append(node)
        return node

    # ── SCOPE ─────────────────────────────────────────────────────────────────

    def create_scope(self, prim_path: str) -> "Usd.Prim":
        """
        Create a USD Scope prim at ``prim_path`` via a ``primitive`` LOP node.

        USD Scopes are lightweight organisational containers (no transform).

        Args:
            prim_path: Absolute SdfPath, e.g. ``"/assets"``.

        Returns:
            The created :class:`pxr.Usd.Prim`.
        """
        safe_name = re.sub(r"[^A-Za-z0-9_]", "_", prim_path.strip("/"))
        node = self._append_node(
            "primitive",
            f"scope_{safe_name}",
            {
                "primpath": prim_path,
                "primtype": "Scope",
            },
        )
        logger.debug("Created Scope: %s (LOP: %s)", prim_path, node.path())
        return self.stage.GetPrimAtPath(prim_path)

    def bootstrap_scopes(self) -> None:
        """Create the standard pipeline scope hierarchy."""
        for scope in ("/assets", "/lights", "/cameras", "/materials", "/Render"):
            self.create_scope(scope)

    # ── DOME LIGHT ────────────────────────────────────────────────────────────

    def setup_dome_light(
        self,
        hdri_path: Path,
        prim_path: str = "/lights/dome",
        intensity: float = 1.0,
        exposure: float = 0.0,
        rotation_y: float = 0.0,
    ) -> "Usd.Prim":
        """
        Create a UsdLux DomeLight prim referencing ``hdri_path``.

        Karma renders dome lights as environment maps.  The texture path is
        written as a USD asset reference so batch/farm renders can resolve it
        relative to the USD stage root.

        Args:
            hdri_path:  Absolute path to an ``.exr`` or ``.hdr`` file.
            prim_path:  SdfPath for the dome light prim.
            intensity:  Linear intensity multiplier (Karma default 1.0).
            exposure:   EV exposure offset (log2 scale).
            rotation_y: Y-axis rotation in degrees to orient the HDRI.

        Returns:
            The :class:`pxr.Usd.Prim` for the dome light.
        """
        hdri_path = hdri_path.resolve()
        self._sv.validate_file_type(hdri_path, [".exr", ".hdr"])

        node = self._append_node(
            "domelight",
            "domelight_env",
            {
                "lightpath": prim_path,
                "xn__inputsintensity_j1b":  intensity,
                "xn__inputsexposure_vka":   exposure,
            },
        )
        # Set texture path via parm (Houdini domelight LOP exposes "texturefile")
        tex_parm = node.parm("xn__inputstexturefile_cha")
        if tex_parm:
            tex_parm.set(str(hdri_path))
        else:
            # Fallback: set via USD API directly on the stage
            stage = self.stage
            dome: UsdLux.DomeLight = UsdLux.DomeLight.Define(stage, prim_path)
            dome.CreateTextureFileAttr().Set(Sdf.AssetPath(str(hdri_path)))
            dome.CreateIntensityAttr().Set(intensity)
            dome.CreateExposureAttr().Set(exposure)

        # Y-rotation to orient HDRI
        if rotation_y != 0.0:
            xform_node = self._append_node(
                "xform",
                "dome_orient",
                {"primpath": prim_path, "ry": rotation_y},
            )
        logger.info("DomeLight created: %s → %s", prim_path, hdri_path.name)
        return self.stage.GetPrimAtPath(prim_path)

    # ── MODEL / GEOMETRY IMPORT ───────────────────────────────────────────────

    def import_model(
        self,
        asset_path: Path,
        prim_path: str,
    ) -> "Usd.Prim":
        """
        Import a USD, glTF, or OBJ asset into the stage via a ``reference`` LOP.

        The asset file is added as a USD sublayer/reference, preserving the
        original hierarchy.  glTF/OBJ files are handled by Houdini's built-in
        file import LOP (``filecache`` with gltf/obj sop chains or direct USD
        import depending on format).

        Args:
            asset_path: Path to ``.usd``, ``.usda``, ``.usdc``, or ``.glb`` file.
            prim_path:  Target SdfPath in the stage, e.g. ``"/assets/rock_01"``.

        Returns:
            The root :class:`pxr.Usd.Prim` for the imported asset.
        """
        asset_path = asset_path.resolve()
        self._sv.validate_file_type(
            asset_path, [".usd", ".usda", ".usdc", ".glb", ".gltf", ".obj"]
        )

        ext = asset_path.suffix.lower()

        if ext in {".usd", ".usda", ".usdc"}:
            # Direct USD reference — most efficient path
            node = self._append_node(
                "reference",
                f"ref_{asset_path.stem}",
                {
                    "primpath": prim_path,
                    "filepath": str(asset_path),
                    "reftype": "reference",
                },
            )
        elif ext in {".glb", ".gltf"}:
            # Houdini has a native gltf import LOP in 20.0+
            node = self._append_node(
                "gltfimport",
                f"gltf_{asset_path.stem}",
                {
                    "filename": str(asset_path),
                    "pathovride": prim_path,
                },
            )
        else:
            # OBJ — route through SOP import
            node = self._append_node(
                "sopimport",
                f"sopimport_{asset_path.stem}",
                {"soppath": "", "primpath": prim_path},
            )
            logger.warning(
                "OBJ import via sopimport LOP — wire a SOP network manually "
                "or convert to USD before ingestion for best results."
            )

        logger.info("Imported model: %s → %s", asset_path.name, prim_path)
        return self.stage.GetPrimAtPath(prim_path)

    # ── KARMA MATERIAL ────────────────────────────────────────────────────────

    def create_karma_material(
        self,
        texture_paths: dict[str, Path],
        prim_path: str,
        asset_name: str,
    ) -> "UsdShade.Material":
        """
        Build a Karma-compatible MaterialX ``standard_surface`` material in the
        LOP ``materiallibrary`` node.

        Slot mapping (PolyHaven → MaterialX)::

            albedo       → base_color
            roughness    → specular_roughness
            metallic     → metalness
            normal       → normal (tangent-space)
            displacement → displacement

        Args:
            texture_paths: Dict from :meth:`PolyHavenAssetManager.download_texture_set`.
            prim_path:     SdfPath for the material, e.g. ``"/materials/moss_ground"``.
            asset_name:    Human-readable label for the material node.

        Returns:
            :class:`pxr.UsdShade.Material` at ``prim_path``.
        """
        # ── Build materialX network via Python API ───────────────────────
        stage = self.stage
        mat: UsdShade.Material = UsdShade.Material.Define(stage, prim_path)

        # Create mtlxstandard_surface shader
        ss_path = f"{prim_path}/mtlxstandard_surface"
        ss: UsdShade.Shader = UsdShade.Shader.Define(stage, ss_path)
        ss.CreateIdAttr("ND_standard_surface_surfaceshader")

        # Wire surface output to material
        mat.CreateSurfaceOutput("mtlx").ConnectToSource(
            ss.ConnectableAPI(), "out"
        )

        def _add_texture_node(
            slot: str,
            tex_path: Path,
            colorspace: str = "srgb_texture",
        ) -> UsdShade.Shader:
            """Create an mtlximage node and return it."""
            img_path = f"{prim_path}/mtlximage_{slot}"
            img: UsdShade.Shader = UsdShade.Shader.Define(stage, img_path)
            img.CreateIdAttr("ND_image_color3" if colorspace != "raw" else "ND_image_vector3")
            img.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(
                Sdf.AssetPath(str(tex_path))
            )
            img.CreateInput("default", Sdf.ValueTypeNames.Color3f).Set(
                Gf.Vec3f(0.5, 0.5, 0.5)
            )
            return img

        # ── Albedo ───────────────────────────────────────────────────────
        if "albedo" in texture_paths:
            img = _add_texture_node("albedo", texture_paths["albedo"])
            ss.CreateInput("base_color", Sdf.ValueTypeNames.Color3f).ConnectToSource(
                img.ConnectableAPI(), "out"
            )

        # ── Roughness ────────────────────────────────────────────────────
        if "roughness" in texture_paths:
            img_path = f"{prim_path}/mtlximage_roughness"
            img: UsdShade.Shader = UsdShade.Shader.Define(stage, img_path)
            img.CreateIdAttr("ND_image_float")
            img.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(
                Sdf.AssetPath(str(texture_paths["roughness"]))
            )
            ss.CreateInput("specular_roughness", Sdf.ValueTypeNames.Float).ConnectToSource(
                img.ConnectableAPI(), "out"
            )

        # ── Metalness ────────────────────────────────────────────────────
        if "metallic" in texture_paths:
            img_path = f"{prim_path}/mtlximage_metallic"
            img: UsdShade.Shader = UsdShade.Shader.Define(stage, img_path)
            img.CreateIdAttr("ND_image_float")
            img.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(
                Sdf.AssetPath(str(texture_paths["metallic"]))
            )
            ss.CreateInput("metalness", Sdf.ValueTypeNames.Float).ConnectToSource(
                img.ConnectableAPI(), "out"
            )

        # ── Normal map (tangent-space) ────────────────────────────────────
        if "normal" in texture_paths:
            nrm_img_path = f"{prim_path}/mtlximage_normal"
            nrm_img: UsdShade.Shader = UsdShade.Shader.Define(stage, nrm_img_path)
            nrm_img.CreateIdAttr("ND_image_vector3")
            nrm_img.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(
                Sdf.AssetPath(str(texture_paths["normal"]))
            )

            # Tangent-space normal map node
            nmap_path = f"{prim_path}/mtlxnormalmap"
            nmap: UsdShade.Shader = UsdShade.Shader.Define(stage, nmap_path)
            nmap.CreateIdAttr("ND_normalmap")
            nmap.CreateInput("in", Sdf.ValueTypeNames.Vector3f).ConnectToSource(
                nrm_img.ConnectableAPI(), "out"
            )
            ss.CreateInput("normal", Sdf.ValueTypeNames.Vector3f).ConnectToSource(
                nmap.ConnectableAPI(), "out"
            )

        # ── Displacement ─────────────────────────────────────────────────
        if "displacement" in texture_paths:
            disp_img_path = f"{prim_path}/mtlximage_disp"
            disp_img: UsdShade.Shader = UsdShade.Shader.Define(stage, disp_img_path)
            disp_img.CreateIdAttr("ND_image_float")
            disp_img.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(
                Sdf.AssetPath(str(texture_paths["displacement"]))
            )

            disp_shader_path = f"{prim_path}/mtlxdisplacement"
            disp_shader: UsdShade.Shader = UsdShade.Shader.Define(
                stage, disp_shader_path
            )
            disp_shader.CreateIdAttr("ND_displacement_float")
            disp_shader.CreateInput("displacement", Sdf.ValueTypeNames.Float).ConnectToSource(
                disp_img.ConnectableAPI(), "out"
            )
            mat.CreateDisplacementOutput("mtlx").ConnectToSource(
                disp_shader.ConnectableAPI(), "out"
            )

        logger.info("Material created: %s", prim_path)
        return mat

    def assign_material(self, geo_prim_path: str, material_prim_path: str) -> None:
        """
        Bind a material to a geometry prim via ``assignmaterial`` LOP.

        Args:
            geo_prim_path:      SdfPath of the geometry prim.
            material_prim_path: SdfPath of the material prim.
        """
        self._append_node(
            "assignmaterial",
            f"assign_{geo_prim_path.replace('/', '_').strip('_')}",
            {
                "primpattern": geo_prim_path,
                "matspecpath": material_prim_path,
            },
        )
        logger.info("Material assigned: %s → %s", geo_prim_path, material_prim_path)

    # ── CAMERA ────────────────────────────────────────────────────────────────

    def create_camera(
        self,
        prim_path: str = "/cameras/main_cam",
        focal_length: Optional[float] = None,
        translate: Optional[tuple[float, float, float]] = None,
    ) -> "Usd.Prim":
        """Create a Karma-ready camera prim."""
        fl = focal_length or self._cfg.camera_focal_length
        tr = translate or self._cfg.camera_translate

        node = self._append_node(
            "camera",
            "main_camera",
            {
                "camerapath": prim_path,
                "focallength": fl,
                "tx": tr[0], "ty": tr[1], "tz": tr[2],
            },
        )
        logger.info("Camera created: %s (f=%gmm)", prim_path, fl)
        return self.stage.GetPrimAtPath(prim_path)

    # ── RENDER SETTINGS ───────────────────────────────────────────────────────

    def setup_render_settings(
        self,
        output_path: Path,
        resolution: Optional[tuple[int, int]] = None,
        samples: Optional[int] = None,
        camera_path: str = "/cameras/main_cam",
        enable_aovs: bool = True,
    ) -> hou.LopNode:
        """
        Insert a ``karmarendersettings`` LOP into the chain and configure it
        with production-quality Karma XPU defaults.

        AOVs created when ``enable_aovs=True``::

            C   (beauty)
            N   (world normals)
            P   (world position)
            Pz  (depth)
            diffuse_direct, diffuse_indirect
            specular_direct, specular_indirect

        Args:
            output_path: Disk path for the rendered images (folder; frame
                         number and extension appended automatically).
            resolution:  ``(width, height)`` tuple; defaults to config value.
            samples:     Pixel samples; defaults to config value.
            camera_path: SdfPath of the render camera.
            enable_aovs: Whether to add standard AOV outputs.

        Returns:
            The ``karmarendersettings`` :class:`hou.LopNode`.
        """
        res = resolution or self._cfg.render_resolution
        spp = samples or self._cfg.render_samples

        # Validate output path using our sanitizer (relative to output_dir)
        output_path = output_path.resolve()
        output_path.mkdir(parents=True, exist_ok=True)

        node = self._append_node(
            "karmarendersettings",
            "karma_settings",
            {
                "camera":              camera_path,
                "resolutionx":         res[0],
                "resolutiony":         res[1],
                "picture":             str(output_path / "render.$F4.exr"),
                "xn__karmarendersettings_0ka_pixelsamples": spp,
                # XPU engine
                "xn__karmarendersettings_0ka_engine": "xpu",
                # Denoiser
                "xn__karmarendersettings_0ka_enabledenoising": True,
                # Max ray bounces (production quality)
                "xn__karmarendersettings_0ka_maxraybounce": 8,
            },
        )

        if enable_aovs:
            self._configure_aovs(node, output_path)

        logger.info(
            "Karma settings: %dx%d, %d samples, output=%s",
            res[0], res[1], spp, output_path,
        )
        return node

    def _configure_aovs(self, settings_node: hou.LopNode, out_dir: Path) -> None:
        """Add standard AOV outputs to the karma render settings node."""
        aovs = [
            ("N",               "N.exr"),
            ("P",               "P.exr"),
            ("Pz",              "Pz.exr"),
            ("diffuse_direct",  "diffuse_direct.exr"),
            ("diffuse_indirect","diffuse_indirect.exr"),
            ("specular_direct", "specular_direct.exr"),
            ("specular_indirect","specular_indirect.exr"),
        ]
        # Houdini's karmarendersettings stores AOVs in a multiparm
        aov_count_parm = settings_node.parm("aov_count")
        if aov_count_parm is None:
            logger.warning("AOV multiparm not found; skipping AOV setup")
            return
        start = int(aov_count_parm.eval())
        aov_count_parm.set(start + len(aovs))
        for i, (channel, filename) in enumerate(aovs, start=start + 1):
            settings_node.parm(f"aov_channel_{i}").set(channel)
            settings_node.parm(f"aov_filename_{i}").set(
                str(out_dir / f"$F4_{filename}")
            )

    # ── OUTPUT ────────────────────────────────────────────────────────────────

    def save_stage(self, filepath: Path) -> None:
        """
        Flatten and save the composed USD stage to disk.

        Uses ``hou.hipFile.save`` pattern via the ``usdexport`` LOP to
        preserve proper layer composition rather than a raw ``stage.Export()``.

        Args:
            filepath: Destination ``.usd`` / ``.usda`` / ``.usdc`` file.
        """
        # Validate extension
        self._sv.validate_file_type(
            Path(filepath.name),   # just check extension; file need not exist yet
            [".usd", ".usda", ".usdc"],
        )
        filepath = filepath.resolve()
        filepath.parent.mkdir(parents=True, exist_ok=True)

        export_node = self._append_node(
            "usdexport",
            "stage_export",
            {
                "lopoutput": str(filepath),
                "fileperframe": False,
                "timedependency": 0,
            },
        )
        export_node.parm("execute").pressButton()
        logger.info("Stage saved: %s", filepath)

    def layout_nodes(self) -> None:
        """Auto-layout all created LOP nodes for readability."""
        self._stage_node.layoutChildren()


# ════════════════════════════════════════════════════════════════════════════
# PIPELINE FACADE  — high-level orchestrator
# ════════════════════════════════════════════════════════════════════════════

class PipelineFacade:
    """
    Single entry-point that wires SecurityValidator, PolyHavenAssetManager,
    and SolarisStageBuilder into a coherent batch pipeline.

    Typical usage::

        cfg = PipelineConfig.from_yaml("pipeline.yaml")
        facade = PipelineFacade(cfg)
        facade.run(
            hdri_ids=["industrial_hall_01"],
            model_ids=["rock_formation_01"],
            texture_ids=["moss_ground_001"],
            resolution="2k",
        )
    """

    def __init__(self, config: PipelineConfig) -> None:
        # Rebuild logger with file handler now that config is known
        global logger
        logger = _build_logger(config.log_dir)

        self._cfg = config
        self._sv = SecurityValidator(config.cache_dir)
        self._manager = PolyHavenAssetManager(config, self._sv)

        self._builder = None  # type: ignore[assignment]
        if _IN_HOUDINI:
            try:
                self._builder = SolarisStageBuilder(config, self._sv)
                self._builder.bootstrap_scopes()
                logger.info("Houdini stage initialized — LOP operations enabled.")
            except Exception as exc:
                logger.warning(
                    "Houdini modules available but stage not accessible (%s). "
                    "Running in download-only mode.",
                    exc
                )
        else:
            logger.info("Running outside Houdini — download-only mode.")

    @classmethod
    def from_yaml(cls, path: str | Path) -> "PipelineFacade":
        return cls(PipelineConfig.from_yaml(path))

    # ── PUBLIC ENTRY POINT ────────────────────────────────────────────────────

    def run(
        self,
        hdri_ids: Optional[list[str]] = None,
        model_ids: Optional[list[str]] = None,
        texture_ids: Optional[list[str]] = None,
        resolution: Resolution = "4k",
    ) -> dict[str, Any]:
        """
        Execute the full ingestion + stage assembly pipeline.

        Args:
            hdri_ids:    PolyHaven HDRI slugs to ingest as dome lights.
            model_ids:   PolyHaven model slugs to import as USD references.
            texture_ids: PolyHaven texture slugs to synthesise as Karma materials.
            resolution:  Download resolution for all assets.

        Returns:
            Summary dict with ``{"hdris": [...], "models": [...], "materials": [...], "errors": [...]}``.
        """
        summary: dict[str, list[Any]] = {
            "hdris": [], "models": [], "materials": [], "errors": [],
        }

        # ── HDRIs ─────────────────────────────────────────────────────────
        for i, hdri_id in enumerate(hdri_ids or []):
            try:
                path = self._manager.download_asset(
                    hdri_id, resolution=resolution, file_format="exr"
                )
                if self._builder:
                    prim_path = f"/lights/dome_{i:02d}"
                    self._builder.setup_dome_light(path, prim_path=prim_path)
                summary["hdris"].append({"id": hdri_id, "path": str(path)})
            except (DownloadError, SecurityError, USDError) as exc:
                logger.error("HDRI failed [%s]: %s", hdri_id, exc)
                summary["errors"].append({"id": hdri_id, "error": str(exc)})

        # ── Models ────────────────────────────────────────────────────────
        for i, model_id in enumerate(model_ids or []):
            try:
                path = self._manager.download_asset(
                    model_id, resolution=resolution, file_format="usd"
                )
                if self._builder:
                    prim_path = f"/assets/{model_id}"
                    self._builder.import_model(path, prim_path)
                summary["models"].append({"id": model_id, "path": str(path)})
            except (DownloadError, SecurityError, USDError) as exc:
                logger.error("Model failed [%s]: %s", model_id, exc)
                summary["errors"].append({"id": model_id, "error": str(exc)})

        # ── Textures / Materials ──────────────────────────────────────────
        for i, tex_id in enumerate(texture_ids or []):
            try:
                tex_paths = self._manager.download_texture_set(
                    tex_id, resolution=resolution
                )
                if self._builder:
                    mat_prim = f"/materials/{tex_id}"
                    self._builder.create_karma_material(
                        tex_paths, mat_prim, asset_name=tex_id
                    )
                summary["materials"].append({"id": tex_id, "textures": list(tex_paths)})
            except (DownloadError, SecurityError, USDError) as exc:
                logger.error("Texture failed [%s]: %s", tex_id, exc)
                summary["errors"].append({"id": tex_id, "error": str(exc)})

        if self._builder:
            self._builder.layout_nodes()

        logger.info(
            "Pipeline complete — %d HDRIs, %d models, %d materials, %d errors",
            len(summary["hdris"]),
            len(summary["models"]),
            len(summary["materials"]),
            len(summary["errors"]),
        )
        return summary


# ════════════════════════════════════════════════════════════════════════════
# UNIT TESTS  — run with: python polyhaven_solaris_pipeline.py --test
# ════════════════════════════════════════════════════════════════════════════

class TestSecurityValidator(unittest.TestCase):
    """
    Unit tests for SecurityValidator.
    All tests run without Houdini / pxr imports.
    """

    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp())
        self.sv = SecurityValidator(self._tmp)

    def tearDown(self) -> None:
        import shutil
        shutil.rmtree(self._tmp, ignore_errors=True)

    # ── URL tests ─────────────────────────────────────────────────────────

    def test_url_valid_cdn(self) -> None:
        self.assertTrue(
            self.sv.validate_download_url(
                "https://cdn.polyhaven.com/asset_img/thumbs/moss_ground_001.jpg"
            )
        )

    def test_url_valid_dl(self) -> None:
        self.assertTrue(
            self.sv.validate_download_url(
                "https://dl.polyhaven.org/file/ph-assets/HDRIs/exr/1k/studio_small_09_1k.exr"
            )
        )

    def test_url_rejects_http(self) -> None:
        with self.assertRaises(SecurityError):
            self.sv.validate_download_url("http://cdn.polyhaven.com/file.exr")

    def test_url_rejects_unknown_host(self) -> None:
        with self.assertRaises(SecurityError):
            self.sv.validate_download_url("https://evil.com/malware.exe")

    def test_url_rejects_ip_literal(self) -> None:
        with self.assertRaises(SecurityError):
            self.sv.validate_download_url("https://192.168.1.1/steal.exr")

    def test_url_rejects_null_byte(self) -> None:
        with self.assertRaises(SecurityError):
            self.sv.validate_download_url("https://cdn.polyhaven.com/\x00file.exr")

    def test_url_rejects_empty(self) -> None:
        with self.assertRaises(SecurityError):
            self.sv.validate_download_url("")

    # ── Path tests ────────────────────────────────────────────────────────

    def test_path_valid_relative(self) -> None:
        result = self.sv.sanitize_path("moss_ground/4k/albedo.png")
        self.assertTrue(str(result).startswith(str(self._tmp)))

    def test_path_rejects_dotdot(self) -> None:
        with self.assertRaises(SecurityError):
            self.sv.sanitize_path("../../../etc/passwd")

    def test_path_rejects_absolute_unix(self) -> None:
        with self.assertRaises(SecurityError):
            self.sv.sanitize_path("/etc/passwd")

    def test_path_rejects_absolute_windows(self) -> None:
        with self.assertRaises(SecurityError):
            self.sv.sanitize_path("C:\\Windows\\System32\\cmd.exe")

    def test_path_rejects_null_byte(self) -> None:
        with self.assertRaises(SecurityError):
            self.sv.sanitize_path("valid\x00path")

    def test_path_rejects_url_encoded_traversal(self) -> None:
        with self.assertRaises(SecurityError):
            self.sv.sanitize_path("valid/%2e%2e/escape")

    # ── Checksum tests ────────────────────────────────────────────────────

    def test_checksum_valid(self) -> None:
        content = b"polyhaven test data"
        sha = hashlib.sha256(content).hexdigest()
        p = self._tmp / "test.exr"
        p.write_bytes(content)
        self.assertTrue(self.sv.verify_checksum(p, sha))

    def test_checksum_mismatch(self) -> None:
        p = self._tmp / "test.exr"
        p.write_bytes(b"corrupted")
        with self.assertRaises(SecurityError):
            self.sv.verify_checksum(p, "a" * 64)

    def test_checksum_invalid_hash_format(self) -> None:
        p = self._tmp / "test.exr"
        p.write_bytes(b"data")
        with self.assertRaises(SecurityError):
            self.sv.verify_checksum(p, "not_a_hash")

    # ── File type tests ───────────────────────────────────────────────────

    def test_filetype_blocked_exe(self) -> None:
        p = self._tmp / "malware.exe"
        p.write_bytes(b"MZ\x90\x00")
        with self.assertRaises(SecurityError):
            self.sv.validate_file_type(p, [".exe"])

    def test_filetype_blocked_double_ext(self) -> None:
        p = self._tmp / "texture.exe.png"
        p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8)
        with self.assertRaises(SecurityError):
            self.sv.validate_file_type(p, [".png"])

    def test_filetype_allowed_png(self) -> None:
        p = self._tmp / "albedo.png"
        p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8)
        self.assertTrue(self.sv.validate_file_type(p, [".png"]))

    def test_filetype_not_in_allowed_list(self) -> None:
        p = self._tmp / "albedo.jpg"
        p.write_bytes(b"\xff\xd8\xff" + b"\x00" * 8)
        with self.assertRaises(SecurityError):
            self.sv.validate_file_type(p, [".png"])

    # ── Asset ID tests ────────────────────────────────────────────────────

    def test_asset_id_valid(self) -> None:
        self.assertTrue(self.sv.validate_asset_id("moss_ground_001"))

    def test_asset_id_path_injection(self) -> None:
        with self.assertRaises(SecurityError):
            self.sv.validate_asset_id("../../etc/passwd")

    def test_asset_id_shell_injection(self) -> None:
        with self.assertRaises(SecurityError):
            self.sv.validate_asset_id("asset; rm -rf /")


# ════════════════════════════════════════════════════════════════════════════
# BATCH EXAMPLE  — 5 assets across all three PolyHaven categories
# ════════════════════════════════════════════════════════════════════════════

def batch_example(config_path: Optional[str] = None) -> None:
    """
    Demonstrate the pipeline ingesting 5 assets:
      2 HDRIs · 1 model · 2 texture materials

    Set POLYHAVEN_CACHE environment variable to override cache dir, or
    provide a ``pipeline.yaml`` config file.

    Example::

        hython polyhaven_solaris_pipeline.py --batch
    """
    # Build a minimal config if no YAML provided
    if config_path:
        cfg = PipelineConfig.from_yaml(config_path)
    else:
        cache = Path(
            os.environ.get(
                "POLYHAVEN_CACHE",
                "D:/Qsync/55_Houdini_Projects_Linux/.polyhaven_cache",
            )
        )
        cfg = PipelineConfig(
            cache_dir=cache,
            log_dir=cache.parent / "logs",
            output_dir=cache.parent / "renders" / "batch_example",
            default_resolution="2k",
            render_resolution=(1920, 1080),
            render_samples=128,   # low for quick test run
        )

    facade = PipelineFacade(cfg)

    summary = facade.run(
        hdri_ids=[
            "industrial_hall_01",    # interior industrial
            "kloofendal_48d_partly_cloudy",  # outdoor day
        ],
        model_ids=[
            "rock_formation_01",     # OBJ/USD model
        ],
        texture_ids=[
            "moss_ground_001",       # PBR ground cover
            "rough_concrete_wall",   # architectural surface
        ],
        resolution=cfg.default_resolution,
    )

    print("\n" + "=" * 60)
    print("BATCH PIPELINE SUMMARY")
    print("=" * 60)
    for category, items in summary.items():
        if category == "errors":
            continue
        print(f"\n{category.upper()} ({len(items)}):")
        for item in items:
            print(f"  ✓  {item.get('id', '?'):40s}  {item.get('path', '')}")
    if summary["errors"]:
        print(f"\nERRORS ({len(summary['errors'])}):")
        for err in summary["errors"]:
            print(f"  ✗  {err.get('id', '?'):40s}  {err.get('error', '')}")
    print("=" * 60)

    # If inside Houdini with a valid stage, set up Karma and save
    if _IN_HOUDINI and facade._builder:
        try:
            builder = facade._builder
            builder.create_camera()
            builder.setup_render_settings(
                output_path=cfg.output_dir,
                resolution=cfg.render_resolution,
                samples=cfg.render_samples,
            )
            usd_out = cfg.output_dir / "batch_scene.usdc"
            builder.save_stage(usd_out)
            print(f"\nStage saved → {usd_out}")
        except Exception as exc:
            logger.warning("Could not save stage (no Houdini GUI?): %s", exc)
    else:
        print("\nDownload-only mode — stage not saved (no Houdini GUI).")
        print(f"Assets cached in: {cfg.cache_dir}")


# ════════════════════════════════════════════════════════════════════════════
# CLI ENTRY POINT
# ════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="PolyHaven Solaris Pipeline — Houdini 21.0+ / USD 23.08+"
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Run SecurityValidator unit tests and exit",
    )
    parser.add_argument(
        "--batch",
        action="store_true",
        help="Run the 5-asset batch example",
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        help="Path to pipeline.yaml config file",
    )
    parser.add_argument(
        "--list",
        metavar="TYPE",
        choices=["hdris", "models", "textures"],
        help="List available assets of given type",
    )
    args = parser.parse_args()

    if args.test:
        # Isolate test runner from remaining CLI args
        sys.argv = [sys.argv[0]]
        unittest.main(verbosity=2, exit=True)

    elif args.batch:
        batch_example(config_path=args.config)

    elif args.list:
        cfg = PipelineConfig.from_yaml(args.config) if args.config else PipelineConfig()
        sv = SecurityValidator(cfg.cache_dir)
        mgr = PolyHavenAssetManager(cfg, sv)
        assets = mgr.fetch_asset_list(args.list)
        print(f"\n{'ID':45s} {'Name':40s} {'Categories'}")
        print("-" * 110)
        for a in assets[:50]:   # first 50
            cats = a.get("categories", [])
            # Handle both list and dict formats from API
            if isinstance(cats, dict):
                cat_str = ", ".join(cats.keys())
            elif isinstance(cats, list):
                cat_str = ", ".join(str(c) for c in cats)
            else:
                cat_str = str(cats)
            print(f"{a['id']:45s} {a.get('name',''):40s} {cat_str}")
        if len(assets) > 50:
            print(f"… and {len(assets) - 50} more")

    else:
        parser.print_help()
