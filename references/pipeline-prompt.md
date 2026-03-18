# PolyHaven Solaris Pipeline - AI Prompt Specification
# Generated for Houdini 20.0+ / USD 23.08+

## =============================================================================
## 1. SYSTEM PROMPT
## =============================================================================

"""
You are a Senior Pipeline TD specializing in SideFX Houdini Solaris (USD) and asset automation. 
Your task is to generate production-ready Python/USD code for a PolyHaven asset ingestion pipeline.

CORE MANDATES:
- Security-first: All file I/O must validate paths and prevent directory traversal
- USD-native: Use Houdini's LOPs (Light Operators) and Solaris stage concepts
- Modular design: Functions must be atomic, testable, and reusable
- Batch-capable: Code must handle multiple assets without memory leaks or state pollution

You have deep knowledge of:
- hou module (Houdini Python API)
- pxr.Usd and pxr.UsdShade (Universal Scene Description)
- Karma render settings and LOP workflows
- PolyHaven API structure and asset types (HDRIs, Models, Materials)

Generate code that would pass a studio's pull request review: typed, documented, error-handled, and performant.
"""

## =============================================================================
## 2. TECHNICAL REQUIREMENTS
## =============================================================================

### Core Pipeline Features
- **Asset Discovery**: Query PolyHaven API for asset metadata, download URLs, and file formats
- **HDRI Ingestion**: Download .hdr/.exr files, convert to ACES-compliant environment maps, create DomeLight primitives
- **Model Ingestion**: Import .gltf/.glb/.obj files via USD import LOPs, preserve hierarchy
- **Material Synthesis**: Auto-generate Karma materials from PolyHaven texture sets (albedo, normal, roughness, metallic, displacement)
- **Stage Assembly**: Construct USD stage with proper scope organization (/assets, /lights, /cameras, /render)
- **Render Configuration**: Programmatically configure Karma render settings (resolution, samples, AOVs, output path)

### Infrastructure Requirements
- **Path Resolution**: Support both local filesystem and network-mounted storage (NAS/SAN)
- **Caching Layer**: Implement checksum-based file caching to avoid redundant downloads
- **Logging**: Structured logging with rotation for pipeline auditing
- **Configuration**: External YAML/JSON config for studio-specific overrides (paths, color spaces, default resolutions)

### Houdini Integration
- **LOP Network Generation**: Build node graphs programmatically using hou.node().createNode()
- **USD Stage Manipulation**: Use hou.stage() and pxr.Usd for low-level primitive operations
- **Karma ROP**: Configure karma render node with production-quality defaults

## =============================================================================
## 3. DRAFTED PIPELINE PROMPT
## =============================================================================

"""
Generate a Python module named `polyhaven_solaris_pipeline.py` that automates asset 
ingestion and rendering in Houdini Solaris.

## FUNCTIONAL SPECIFICATION

### Class: PolyHavenAssetManager
Methods to implement:
- __init__(self, cache_dir: Path, stage: hou.Stage): Initialize with USD stage reference
- fetch_asset_list(self, asset_type: str) -> list[dict]: Query PolyHaven API for available assets
- download_asset(self, asset_id: str, resolution: str = "4k") -> Path: Download with checksum verification
- import_model(self, usd_path: Path, prim_path: str) -> Usd.Prim: Import USD/GLTF to specified SdfPath
- create_karma_material(self, texture_dir: Path, prim_path: str) -> UsdShade.Material: Build material network from texture set
- setup_dome_light(self, hdri_path: Path, prim_path: str = "/lights/dome") -> Usd.Prim: Create environment light with proper exposure

### Class: SolarisStageBuilder
Methods to implement:
- create_scope(self, name: str) -> Usd.Prim: Create organizational scope primitives
- setup_render_settings(self, output_path: Path, resolution: tuple[int,int], samples: int): Configure Karma ROP
- save_stage(self, filepath: Path) -> None: Export USD with proper layer composition

### Class: SecurityValidator
Methods to implement:
- validate_download_url(self, url: str) -> bool: Whitelist polyhaven.com domains only
- sanitize_path(self, user_input: str) -> Path: Prevent path traversal (block '..', null bytes, symlinks)
- verify_checksum(self, filepath: Path, expected_hash: str) -> bool: SHA-256 verification
- validate_file_type(self, filepath: Path, allowed: list[str]) -> bool: Extension and magic number check

## SECURITY REQUIREMENTS (MUST IMPLEMENT)

1. URL Validation:
   ```python
   from urllib.parse import urlparse
   allowed_hosts = {"polyhaven.com", "cdn.polyhaven.com", "dl.polyhaven.org"}
   ```

2. Path Sanitization:
   ```python
   def sanitize_path(base_dir: Path, user_path: str) -> Path:
       # Block traversal attempts
       if ".." in user_path or user_path.startswith("/"):
           raise SecurityError("Path traversal detected")
       return (base_dir / user_path).resolve()
   ```

3. File Type Restrictions:
   - Allow: .usd, .usda, .usdc, .hdr, .exr, .png, .jpg, .glb, .gltf, .obj, .mtl
   - Reject: .exe, .bat, .sh, .py, .zip (unless specifically handled), any with double extensions

4. Network Safety:
   - Implement download timeouts (30s default)
   - Maximum file size enforcement (2GB default)
   - SSL certificate verification mandatory

## CODE STRUCTURE

```python
#!/usr/bin/env hython
"""
PolyHaven Solaris Pipeline
Production-ready asset ingestion for Houdini USD workflows
"""

import hou
from pxr import Usd, UsdShade, Sdf, Gf
import requests
import hashlib
from pathlib import Path
from typing import Optional, Literal
from dataclasses import dataclass
import logging

# Configure logging
logger = logging.getLogger("polyhaven_pipeline")

class SecurityError(Exception):
    """Raised when security validation fails"""
    pass

class PolyHavenAssetManager:
    API_BASE = "https://api.polyhaven.com"
    ALLOWED_HOSTS = {"polyhaven.com", "cdn.polyhaven.com", "dl.polyhaven.org"}
    
    def __init__(self, cache_dir: Path, stage: hou.Stage):
        self.cache_dir = Path(cache_dir).resolve()
        self.stage = stage
        self.session = requests.Session()
        self.session.timeout = (10, 30)  # (connect, read)
        
    def _validate_url(self, url: str) -> None:
        """Security: Validate URL against allowed hosts"""
        # IMPLEMENT HERE
        
    def sanitize_path(self, relative_path: str) -> Path:
        """Security: Prevent directory traversal"""
        # IMPLEMENT HERE
        
    # ... implement remaining methods

# Include error handling, type hints, and docstrings for all methods
```

## DELIVERABLES

1. Complete implementation of all classes with full type hints
2. Unit tests for SecurityValidator methods
3. Example usage script showing batch processing of 5 assets
4. Error handling for network failures, disk full, and invalid USD structures
5. Comments explaining USD/Solaris concepts for future maintainers

Use Houdini 20.0+ APIs and USD 23.08+ features. Optimize for headless/batch execution (no UI dependencies).
"""

## =============================================================================
## 4. SECURITY CHECKLIST
## =============================================================================

| Category | Vulnerability | Mitigation Strategy |
|----------|---------------|---------------------|
| Path Traversal | `../../../etc/passwd` injection | `resolve()` + explicit base path validation; reject `..` and absolute paths |
| SSRF | Attacker-controlled URLs | Strict allowlist for PolyHaven domains only; `urlparse()` |
| Malicious Files | Executables disguised as textures | Extension whitelist + magic number verification |
| DoS | Multi-GB file downloads | File size limits; streaming downloads; timeout enforcement |
| Zip Bomb | Compressed archives expanding exponentially | Skip `.zip` or implement max compression ratio checks |
| Symlink Attacks | Malicious symlinks in cache directory | Use `os.path.realpath()`; verify target within cache boundary |
| Log Injection | Newlines in asset names corrupting logs | Sanitize all user-controlled strings before logging |
| Temp File Leaks | Unclosed file handles | Context managers (`with` statements); explicit cleanup |

## =============================================================================
## FILE METADATA
## =============================================================================
- Created: 2026-03-18
- Purpose: PolyHaven Solaris Pipeline - AI Code Generation Prompt
- Target Platform: Houdini 20.0+ / Solaris / USD
- Author: OpenClaw AI Assistant
