---
name: houdini-polyhaven-pipeline
description: Generate secure, production-ready Python/USD code for PolyHaven asset ingestion in Houdini Solaris. Use when automating HDRI/model import, Karma material creation, or USD stage assembly from PolyHaven assets. Handles security validation, path sanitization, and batch processing workflows.
---

# Houdini PolyHaven Pipeline

Generate secure, production-ready Python/USD code for PolyHaven asset ingestion in Houdini Solaris (USD).

## When to Use

- Importing HDRIs from PolyHaven for environment lighting
- Batch importing 3D models with automatic material assignment
- Creating Karma render setups with proper AOVs
- Building USD stage hierarchies with proper scope organization
- Automating asset caching with checksum validation

## Security Requirements (MUST ENFORCE)

All generated code MUST implement:

### 1. Path Traversal Prevention
```python
from pathlib import Path

def sanitize_path(base_dir: Path, user_path: str) -> Path:
    # Normalize and validate
    base = Path(base_dir).resolve()
    target = (base / user_path).resolve()
    
    # Ensure target is within base directory
    if not str(target).startswith(str(base)):
        raise SecurityError(f"Path traversal detected: {user_path}")
    
    return target
```

### 2. URL Validation (SSRF Prevention)
```python
from urllib.parse import urlparse

ALLOWED_HOSTS = {"polyhaven.com", "cdn.polyhaven.com", "dl.polyhaven.org"}

def validate_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.netloc not in ALLOWED_HOSTS:
        raise SecurityError(f"Domain not allowed: {parsed.netloc}")
```

### 3. File Type Validation
- **Allow:** .usd, .usda, .usdc, .hdr, .exr, .png, .jpg, .glb, .gltf, .obj, .mtl
- **Block:** .exe, .bat, .sh, .py, .zip (unless handled), double extensions

### 4. Network Safety
- Timeout: 30s default
- Max file size: 2GB (configurable)
- SSL verification: Mandatory
- Checksum verification: SHA-256

## Core Classes to Generate

### PolyHavenAssetManager
- `fetch_asset_list(asset_type: str)` - Query PolyHaven API
- `download_asset(asset_id: str, resolution: str)` - Download with caching
- `create_karma_material(texture_dir: Path)` - Build material network
- `setup_dome_light(hdri_path: Path)` - Create environment light

### SolarisStageBuilder
- `create_scope(name: str)` - Create USD scope primitives
- `setup_render_settings(output_path, resolution, samples)` - Configure Karma
- `save_stage(filepath: Path)` - Export USD with composition

### SecurityValidator
- `validate_download_url(url: str)` - URL allowlist check
- `sanitize_path(base_dir: Path, user_path: str)` - Path traversal prevention
- `verify_checksum(filepath: Path, expected_hash: str)` - SHA-256 validation
- `validate_file_type(filepath: Path, allowed: list[str])` - Extension + magic number

## Usage Examples

### Basic HDRI Setup
```python
# Generate code that:
# 1. Downloads HDRI from PolyHaven
# 2. Creates DomeLight in Solaris
# 3. Configures Karma render settings
```

### Batch Model Import
```python
# Generate code that:
# 1. Fetches asset list from PolyHaven API
# 2. Downloads models with checksum verification
# 3. Imports to /assets scope with materials
# 4. Sets up render ROP
```

## Reference Materials

- [Pipeline Prompt Specification](references/pipeline-prompt.md) - Full AI generation prompt
- [Security Audit Report](references/security-audit.md) - Original audit findings
- [Comprehensive Security Audit](references/comprehensive-security-audit.md) - Complete security assessment
- [README.md](../README.md) - Public repository documentation

## Implementation Notes

- Target Houdini 20.0+ with USD 23.08+
- Use `hython` shebang for headless execution
- All methods must include type hints and docstrings
- Prefer `hou.pwd().stage()` for stage access
- Use `UsdShade.Material.Define()` for material creation
