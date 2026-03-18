#!/usr/bin/env python3
"""
PolyHaven Solaris Pipeline - Example Secure Implementation
Security-validated reference implementation for Houdini 20.0+
"""

import hou
from pxr import Usd, UsdShade, Sdf, Gf
import requests
import hashlib
import os
import re
from pathlib import Path
from typing import Optional, List, Dict, Any
from dataclasses import dataclass
import logging
import tempfile

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("polyhaven_pipeline")


class SecurityError(Exception):
    """Raised when security validation fails"""
    pass


class SecurityValidator:
    """Security validation utilities for file and network operations"""
    
    ALLOWED_HOSTS = {"polyhaven.com", "cdn.polyhaven.com", "dl.polyhaven.org"}
    ALLOWED_EXTENSIONS = {".usd", ".usda", ".usdc", ".hdr", ".exr", ".png", ".jpg", 
                          ".jpeg", ".glb", ".gltf", ".obj", ".mtl", ".tif", ".tiff"}
    MAX_DOWNLOAD_SIZE = int(os.environ.get("POLYHAVEN_MAX_SIZE", 2 * 1024**3))  # 2GB default
    
    @classmethod
    def validate_download_url(cls, url: str) -> bool:
        """
        Validate URL against allowed PolyHaven domains.
        
        Args:
            url: URL to validate
            
        Returns:
            True if valid
            
        Raises:
            SecurityError: If URL is not from allowed domains
        """
        from urllib.parse import urlparse
        
        try:
            parsed = urlparse(url)
        except Exception as e:
            raise SecurityError(f"Invalid URL format: {e}")
        
        # Normalize hostname
        hostname = parsed.netloc.lower()
        if hostname.startswith("www."):
            hostname = hostname[4:]
        
        # Check against allowlist
        if hostname not in cls.ALLOWED_HOSTS:
            raise SecurityError(f"Domain not allowed: {parsed.netloc}")
        
        # Ensure HTTPS for security
        if parsed.scheme != "https":
            raise SecurityError(f"Only HTTPS URLs allowed: {url}")
        
        return True
    
    @classmethod
    def sanitize_path(cls, base_dir: Path, user_path: str) -> Path:
        """
        Prevent path traversal by validating user-provided paths.
        
        Args:
            base_dir: Base directory that paths must stay within
            user_path: User-provided relative path
            
        Returns:
            Resolved Path within base_dir
            
        Raises:
            SecurityError: If path traversal is detected
        """
        # Block null bytes
        if "\x00" in user_path:
            raise SecurityError("Null bytes detected in path")
        
        # Block absolute paths
        if user_path.startswith("/") or user_path.startswith("\\"):
            raise SecurityError("Absolute paths not allowed")
        
        # Block traversal attempts
        if ".." in user_path.split(os.sep):
            raise SecurityError("Path traversal detected (..)")
        
        # Resolve paths
        base = Path(base_dir).resolve()
        target = (base / user_path).resolve()
        
        # Ensure target is within base directory
        try:
            target.relative_to(base)
        except ValueError:
            raise SecurityError(f"Path escapes base directory: {user_path}")
        
        return target
    
    @classmethod
    def verify_checksum(cls, filepath: Path, expected_hash: str, algorithm: str = "sha256") -> bool:
        """
        Verify file integrity using cryptographic hash.
        
        Args:
            filepath: Path to file
            expected_hash: Expected hash value
            algorithm: Hash algorithm (sha256, sha512, md5)
            
        Returns:
            True if checksum matches
        """
        hash_func = hashlib.new(algorithm)
        
        with open(filepath, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                hash_func.update(chunk)
        
        computed_hash = hash_func.hexdigest()
        return computed_hash.lower() == expected_hash.lower()
    
    @classmethod
    def validate_file_type(cls, filepath: Path, allowed_extensions: Optional[List[str]] = None) -> bool:
        """
        Validate file type by extension.
        
        Args:
            filepath: Path to validate
            allowed_extensions: Custom extension list (uses default if None)
            
        Returns:
            True if file type is allowed
            
        Raises:
            SecurityError: If file type is not allowed
        """
        allowed = allowed_extensions or cls.ALLOWED_EXTENSIONS
        ext = filepath.suffix.lower()
        
        # Check for double extensions (e.g., file.png.exe)
        name = filepath.name.lower()
        if name.count(".") > 1:
            # Check if any part is a dangerous extension
            dangerous = {".exe", ".bat", ".sh", ".cmd", ".com", ".scr", ".pif"}
            parts = name.split(".")
            for part in parts[:-1]:  # Exclude actual extension
                if f".{part}" in dangerous:
                    raise SecurityError(f"Suspicious double extension in: {filepath}")
        
        if ext not in allowed:
            raise SecurityError(f"File type not allowed: {ext}")
        
        return True
    
    @staticmethod
    def sanitize_log_input(text: str) -> str:
        """
        Sanitize user input for logging to prevent log injection.
        
        Args:
            text: Input string
            
        Returns:
            Sanitized string with newlines escaped
        """
        # Escape newlines and carriage returns
        return text.replace("\n", "\\n").replace("\r", "\\r").replace("\x00", "")


class PolyHavenAssetManager:
    """Manages PolyHaven asset discovery, download, and import"""
    
    API_BASE = "https://api.polyhaven.com"
    
    def __init__(self, cache_dir: Path, stage: Optional[hou.Stage] = None):
        """
        Initialize asset manager.
        
        Args:
            cache_dir: Directory for cached downloads
            stage: Houdini USD stage (optional for headless mode)
        """
        self.cache_dir = Path(cache_dir).resolve()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.stage = stage
        
        # Configure session with security settings
        self.session = requests.Session()
        self.session.timeout = (10, 30)  # (connect, read)
        
        logger.info(f"AssetManager initialized with cache: {self.cache_dir}")
    
    def fetch_asset_list(self, asset_type: str = "hdris") -> List[Dict[str, Any]]:
        """
        Fetch list of available assets from PolyHaven API.
        
        Args:
            asset_type: Type of assets (hdris, models, textures)
            
        Returns:
            List of asset metadata dictionaries
        """
        url = f"{self.API_BASE}/assets"
        SecurityValidator.validate_download_url(url)
        
        try:
            response = self.session.get(url, params={"type": asset_type})
            response.raise_for_status()
            data = response.json()
            
            # Validate response structure
            if not isinstance(data, dict):
                raise ValueError("Invalid API response format")
            
            return list(data.values())
        
        except requests.RequestException as e:
            logger.error(f"Failed to fetch asset list: {e}")
            raise
    
    def download_asset(self, asset_id: str, resolution: str = "4k", 
                       asset_type: str = "hdris") -> Path:
        """
        Download asset with caching and verification.
        
        Args:
            asset_id: PolyHaven asset ID
            resolution: Resolution (1k, 2k, 4k, 8k)
            asset_type: Type of asset
            
        Returns:
            Path to downloaded file
        """
        # Validate inputs
        if not re.match(r"^[\w\-]+$", asset_id):
            raise SecurityError(f"Invalid asset ID format: {asset_id}")
        
        valid_resolutions = ["1k", "2k", "4k", "8k", "16k"]
        if resolution not in valid_resolutions:
            raise ValueError(f"Invalid resolution: {resolution}")
        
        # Get download URL from API
        url = f"{self.API_BASE}/files/{asset_id}"
        SecurityValidator.validate_download_url(url)
        
        try:
            response = self.session.get(url)
            response.raise_for_status()
            file_data = response.json()
            
            # Extract download URL for specified resolution
            # This is a simplified version - actual implementation would parse the nested structure
            download_url = file_data.get("files", {}).get("hdri", {}).get(resolution, {}).get("hdr", {}).get("url")
            
            if not download_url:
                raise ValueError(f"Resolution {resolution} not available for {asset_id}")
            
            SecurityValidator.validate_download_url(download_url)
            
            # Determine file path
            filename = f"{asset_id}_{resolution}.hdr"
            cache_path = SecurityValidator.sanitize_path(self.cache_dir, filename)
            
            # Check cache
            if cache_path.exists():
                logger.info(f"Using cached file: {cache_path}")
                return cache_path
            
            # Download with streaming and size limits
            logger.info(f"Downloading: {download_url}")
            
            with self.session.get(download_url, stream=True) as r:
                r.raise_for_status()
                
                # Check content length
                content_length = r.headers.get("content-length")
                if content_length:
                    size = int(content_length)
                    if size > SecurityValidator.MAX_DOWNLOAD_SIZE:
                        raise SecurityError(f"File too large: {size} bytes")
                
                # Stream download with size tracking
                downloaded = 0
                with open(cache_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=8192):
                        if chunk:
                            downloaded += len(chunk)
                            if downloaded > SecurityValidator.MAX_DOWNLOAD_SIZE:
                                cache_path.unlink()
                                raise SecurityError("Download exceeded maximum size")
                            f.write(chunk)
            
            # Validate file type
            SecurityValidator.validate_file_type(cache_path)
            
            logger.info(f"Downloaded to: {cache_path}")
            return cache_path
        
        except requests.RequestException as e:
            logger.error(f"Download failed: {e}")
            raise
    
    def setup_dome_light(self, hdri_path: Path, prim_path: str = "/lights/dome") -> Usd.Prim:
        """
        Create a DomeLight with HDRI in the USD stage.
        
        Args:
            hdri_path: Path to HDRI file
            prim_path: USD prim path for the light
            
        Returns:
            Created DomeLight prim
        """
        if not self.stage:
            raise RuntimeError("No stage available - initialize with hou.stage()")
        
        # Validate file exists and is allowed type
        hdri_path = Path(hdri_path).resolve()
        SecurityValidator.validate_file_type(hdri_path, [".hdr", ".exr"])
        
        # Create dome light prim
        dome_light = UsdLux.DomeLight.Define(self.stage, prim_path)
        
        # Set texture file
        dome_light.CreateTextureFileAttr().Set(str(hdri_path))
        
        # Set default exposure
        dome_light.CreateExposureAttr().Set(0.0)
        
        logger.info(f"Created DomeLight at {prim_path} with {hdri_path}")
        return dome_light.GetPrim()


class SolarisStageBuilder:
    """Builds and configures USD stages in Houdini Solaris"""
    
    def __init__(self, stage: hou.Stage):
        """
        Initialize stage builder.
        
        Args:
            stage: Houdini USD stage
        """
        self.stage = stage
    
    def create_scope(self, name: str, parent_path: str = "/") -> Usd.Prim:
        """
        Create an organizational scope primitive.
        
        Args:
            name: Scope name
            parent_path: Parent prim path
            
        Returns:
            Created scope prim
        """
        scope_path = f"{parent_path.rstrip('/')}/{name}"
        scope = UsdGeom.Scope.Define(self.stage, scope_path)
        
        logger.info(f"Created scope: {scope_path}")
        return scope.GetPrim()
    
    def setup_standard_hierarchy(self) -> Dict[str, Usd.Prim]:
        """
        Create standard pipeline hierarchy:
        /assets, /lights, /cameras, /render
        
        Returns:
            Dictionary of created prims
        """
        scopes = {}
        
        for name in ["assets", "lights", "cameras", "render"]:
            scopes[name] = self.create_scope(name)
        
        return scopes
    
    def save_stage(self, filepath: Path) -> None:
        """
        Export USD stage to file with proper layer composition.
        
        Args:
            filepath: Output file path
        """
        filepath = Path(filepath)
        SecurityValidator.validate_file_type(filepath, [".usd", ".usda", ".usdc"])
        
        # Ensure parent directory exists
        filepath.parent.mkdir(parents=True, exist_ok=True)
        
        # Export stage
        self.stage.GetRootLayer().Export(str(filepath))
        
        logger.info(f"Stage saved to: {filepath}")


# =============================================================================
# EXAMPLE USAGE
# =============================================================================

if __name__ == "__main__":
    """
    Example: Batch process 5 HDRI assets
    """
    import tempfile
    
    # Setup
    cache_dir = Path(tempfile.gettempdir()) / "polyhaven_cache"
    
    # Initialize (headless mode - no Houdini stage)
    manager = PolyHavenAssetManager(cache_dir)
    
    try:
        # Fetch available HDRIs
        hdris = manager.fetch_asset_list("hdris")
        print(f"Found {len(hdris)} HDRIs")
        
        # Download first 5
        for hdri in hdris[:5]:
            asset_id = hdri.get("id")
            if asset_id:
                print(f"Downloading {asset_id}...")
                try:
                    path = manager.download_asset(asset_id, resolution="2k")
                    print(f"  -> {path}")
                except Exception as e:
                    print(f"  ERROR: {e}")
    
    except Exception as e:
        logger.error(f"Batch processing failed: {e}")
