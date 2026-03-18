# Houdini PolyHaven Pipeline

[![Security Rating](https://img.shields.io/badge/security-audited-success)](references/security-audit-v2.md)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue)](https://python.org)
[![Houdini](https://img.shields.io/badge/Houdini-21.0%2B-orange)](https://sidefx.com)
[![USD](https://img.shields.io/badge/USD-23.08%2B-green)](https://openusd.org)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

A **production-ready, security-audited** Python pipeline for automated PolyHaven asset ingestion in Houdini Solaris (USD) with full MaterialX/Karma XPU support.

> 🔒 **Security First**: Defense-in-depth with magic number validation, IP-based SSRF blocking, and atomic file operations. [View v2.0 Security Audit](references/security-audit-v2.md)

---

## 🚀 What's New in v2.0

| Feature | v1.0 | v2.0 |
|---------|------|------|
| Magic Number Validation | ❌ | ✅ File header verification |
| IP SSRF Blocking | ❌ | ✅ Blocks IP-based URLs |
| YAML Configuration | ❌ | ✅ Studio-configurable |
| MaterialX Support | Basic | ✅ Full Karma materials |
| Atomic File Writes | ❌ | ✅ Temp + rename pattern |
| Unit Tests | ❌ | ✅ 15 security tests |
| Pipeline Facade | ❌ | ✅ One-line execution |

---

## Features

- 🛡️ **Security Hardened** - Magic numbers, IP blocking, path traversal defense
- 🎨 **HDRI Pipeline** - DomeLight setup with Karma-compatible exposure
- 📦 **Batch Processing** - Multi-asset ingestion with error resilience
- 🔧 **MaterialX Materials** - Automatic PBR material creation from texture sets
- 🏗️ **USD-Native** - Full Solaris LOP network construction
- ⚡ **Karma XPU** - Production render settings with AOVs
- 📊 **Structured Logging** - JSON-line format for pipeline analytics

---

## Quick Start

### Installation

```bash
# Clone repository
git clone https://github.com/Limbicnation/houdini-polyhaven-pipeline.git
cd houdini-polyhaven-pipeline

# Configure for your environment
cp config/pipeline.yaml.example config/pipeline.yaml
# Edit paths in config/pipeline.yaml
```

### Run Unit Tests

```bash
# Validate security controls
hython scripts/polyhaven_solaris_pipeline.py --test

# Expected: 15 tests passed
```

### Run Batch Example

```bash
# Download 5 sample assets (headless mode)
hython scripts/polyhaven_solaris_pipeline.py --config config/pipeline.yaml --batch
```

### Full Pipeline (Inside Houdini)

```python
# In Houdini Python Shell
exec(open("scripts/polyhaven_solaris_pipeline.py").read())

# Load configuration
cfg = PipelineConfig.from_yaml("config/pipeline.yaml")

# Execute pipeline
facade = PipelineFacade(cfg)
summary = facade.run(
    hdri_ids=["industrial_hall_01"],
    model_ids=["rock_formation_01"],
    texture_ids=["moss_ground_001"],
    resolution="2k"
)
```

---

## Security Features

| Protection | Implementation | Status |
|------------|----------------|--------|
| Path Traversal | 5-layer defense (+URL encoding) | ✅ AUDIT-2026-0318-HPP-002 |
| SSRF | Domain allowlist + IP blocking | ✅ Blocks IPv4/IPv6 literals |
| File Validation | Extension + magic numbers | ✅ EXR, HDR, PNG, USD... |
| Download Safety | Atomic writes + size limits | ✅ 2GB default |
| Integrity | SHA-256 verification | ✅ On all downloads |
| Logging | JSON-line, sanitized | ✅ No injection |

[View v1.0 Audit](references/comprehensive-security-audit.md) | [View v2.0 Audit](references/security-audit-v2.md)

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                     PolyHaven API / CDN                         │
└───────────────────────────┬─────────────────────────────────────┘
                            │ HTTPS + Domain Validation
                            ▼
┌─────────────────────────────────────────────────────────────────┐
│                    SecurityValidator                             │
│  • URL allowlist        • IP blocking        • Path sanitization│
│  • File magic numbers   • Checksum verify    • Asset ID regex   │
└───────────────────────────┬─────────────────────────────────────┘
                            │ Validated Request
                            ▼
┌─────────────────────────────────────────────────────────────────┐
│                 PolyHavenAssetManager                            │
│  • API queries    • Streaming download    • Atomic cache writes │
│  • Texture sets   • Checksum validation   • Retry logic         │
└───────────────────────────┬─────────────────────────────────────┘
                            │ File Paths
                            ▼
┌─────────────────────────────────────────────────────────────────┐
│                  SolarisStageBuilder (Houdini)                   │
│  • LOP network       • Dome lights        • Camera setup        │
│  • MaterialX mats    • Karma settings     • AOV configuration   │
└───────────────────────────┬─────────────────────────────────────┘
                            │ USD Stage
                            ▼
┌─────────────────────────────────────────────────────────────────┐
│                     Output (USDC + EXR)                          │
└─────────────────────────────────────────────────────────────────┘
```

---

## Configuration

### pipeline.yaml

```yaml
# Paths (Windows)
cache_dir:  "D:/Projects/.polyhaven_cache"
log_dir:    "D:/Projects/logs"
output_dir: "D:/Projects/renders"

# Download
default_resolution: "2k"           # 1k, 2k, 4k, 8k
max_download_bytes: 2147483648     # 2GB limit
download_timeout_s: 30

# Render
render_resolution: [1920, 1080]    # width × height
render_samples: 512                # Karma pixel samples
colorspace: "aces"

# Houdini
lop_stage_path: "/stage"           # LOP network location

# Camera
camera_focal_length: 50.0
camera_translate: [0.0, 1.5, 5.0]
```

---

## API Reference

### PipelineFacade (Recommended)

```python
from polyhaven_solaris_pipeline import PipelineFacade, PipelineConfig

# One-line setup
facade = PipelineFacade.from_yaml("config/pipeline.yaml")

# Execute full pipeline
summary = facade.run(
    hdri_ids=["kloppenheim_06"],
    model_ids=["wooden_table"],
    texture_ids=["moss_ground_001"],
    resolution="4k"
)
```

### SecurityValidator

```python
sv = SecurityValidator(base_dir)

# Validate URL (blocks IPs, non-HTTPS)
sv.validate_download_url("https://cdn.polyhaven.com/asset.exr")

# Sanitize path (blocks traversal)
path = sv.sanitize_path("subdir/asset.exr")

# Verify file type (magic numbers)
sv.validate_file_type(path, [".exr", ".hdr"])

# Check SHA-256
sv.verify_checksum(path, "abc123...")
```

### PolyHavenAssetManager

```python
manager = PolyHavenAssetManager(config, validator)

# List available assets
hdris = manager.fetch_asset_list("hdris")

# Download HDRI
hdri_path = manager.download_asset("kloppenheim_06", resolution="4k")

# Download texture set
textures = manager.download_texture_set("moss_ground_001")
# Returns: {"albedo": Path, "normal": Path, "roughness": Path, ...}
```

### SolarisStageBuilder (Houdini Required)

```python
builder = SolarisStageBuilder(config, validator)

# Create hierarchy
builder.bootstrap_scopes()  # /assets, /lights, /cameras, /materials, /Render

# Add dome light with HDRI
builder.setup_dome_light(hdri_path, prim_path="/lights/dome")

# Import 3D model
builder.import_model(model_path, prim_path="/assets/table")

# Create MaterialX material
builder.create_karma_material(textures, prim_path="/materials/moss")

# Configure Karma render with AOVs
builder.setup_render_settings(
    output_path=Path("renders/"),
    resolution=(1920, 1080),
    samples=512,
    enable_aovs=True
)

# Save USD stage
builder.save_stage(Path("output.usdc"))
```

---

## CLI Commands

```bash
# Run unit tests (15 security tests)
hython scripts/polyhaven_solaris_pipeline.py --test

# Run batch example (downloads 5 assets)
hython scripts/polyhaven_solaris_pipeline.py --config config/pipeline.yaml --batch

# List available HDRIs
hython scripts/polyhaven_solaris_pipeline.py --config config/pipeline.yaml --list hdris

# List available models
hython scripts/polyhaven_solaris_pipeline.py --config config/pipeline.yaml --list models

# List available textures
hython scripts/polyhaven_solaris_pipeline.py --config config/pipeline.yaml --list textures
```

---

## Batch Processing Example

```python
# Download multiple assets with error resilience
facade = PipelineFacade(cfg)

summary = facade.run(
    hdri_ids=[
        "industrial_hall_01",
        "kloofendal_48d_partly_cloudy"
    ],
    model_ids=[
        "rock_formation_01"
    ],
    texture_ids=[
        "moss_ground_001",
        "rough_concrete_wall"
    ],
    resolution="2k"
)

# Check results
print(f"HDRIs: {len(summary['hdris'])}")
print(f"Models: {len(summary['models'])}")
print(f"Materials: {len(summary['materials'])}")
print(f"Errors: {len(summary['errors'])}")
```

---

## Requirements

- **Houdini**: 21.0+ (with Solaris/USD)
- **Python**: 3.10+ (matching Houdini's Python)
- **Dependencies**:
  - `requests` - HTTP client
  - `pyyaml` - Configuration parsing
  - `pxr` - USD Python bindings (included with Houdini)
  - `hou` - Houdini Python module (included with Houdini)

---

## Testing

```bash
# Security unit tests
hython scripts/polyhaven_solaris_pipeline.py --test

# Integration test
hython scripts/integration_test.py

# Manual HDRI download test
hython -c "
from scripts.polyhaven_solaris_pipeline import *
cfg = PipelineConfig.from_yaml('config/pipeline.yaml')
facade = PipelineFacade(cfg)
facade.run(hdri_ids=['kloppenheim_06'], resolution='1k')
"
```

---

## Security

- **Certification**: AUDIT-2026-0318-HPP-002
- **Auditor**: OpenClaw Security Review
- **Valid Until**: 2027-03-18

For security concerns, review our [Security Audit](references/security-audit-v2.md).

---

## Documentation

| Document | Description |
|----------|-------------|
| [Integration Guide](INTEGRATION_GUIDE.md) | Setup and migration instructions |
| [Security Audit v2](references/security-audit-v2.md) | Complete v2.0 security assessment |
| [Security Audit v1](references/comprehensive-security-audit.md) | Original v1.0 audit |
| [Integration Test Results](INTEGRATION_TEST_RESULTS.md) | Test suite results |

---

## License

MIT License - see [LICENSE](LICENSE) file.

---

## Acknowledgments

- [PolyHaven](https://polyhaven.com) - Free CC0 assets
- [SideFX](https://sidefx.com) - Houdini
- [Pixar](https://openusd.org) - Universal Scene Description
- [Academy Software Foundation](https://www.aswf.io) - MaterialX

---

<p align="center">
  <sub>🔒 Security-audited for production VFX pipelines</sub>
</p>
