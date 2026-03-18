# Houdini PolyHaven Pipeline

[![Security Rating](https://img.shields.io/badge/security-audited-success)](references/comprehensive-security-audit.md)
[![Python](https://img.shields.io/badge/python-3.9%2B-blue)](https://python.org)
[![Houdini](https://img.shields.io/badge/Houdini-20.0%2B-orange)](https://sidefx.com)
[![USD](https://img.shields.io/badge/USD-23.08%2B-green)](https://openusd.org)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

A **production-ready, security-audited** Python pipeline for automated PolyHaven asset ingestion in Houdini Solaris (USD).

> 🔒 **Security First**: All code includes defense-in-depth protections against path traversal, SSRF, and file-based attacks. [View Full Audit](references/comprehensive-security-audit.md)

---

## Features

- 🛡️ **Security Hardened** - Multi-layer validation for all I/O operations
- 🎨 **HDRI Pipeline** - Automated download, caching, and DomeLight setup
- 📦 **Batch Processing** - Efficient multi-asset workflows
- 🔍 **Integrity Verification** - SHA-256 checksums for all downloads
- 🏗️ **USD-Native** - Built on Pixar's Universal Scene Description
- ⚡ **Karma Ready** - Automatic render setup and AOV configuration

---

## Quick Start

### Installation

```bash
# Clone repository
git clone https://github.com/yourusername/houdini-polyhaven-pipeline.git
cd houdini-polyhaven-pipeline

# Install dependencies
pip install -r requirements.txt
```

### Basic Usage

```python
#!/usr/bin/env hython
from polyhaven_pipeline import PolyHavenAssetManager, PipelineConfig

# Initialize
config = PipelineConfig(cache_dir="~/polyhaven_cache")
manager = PolyHavenAssetManager(config)

# Download HDRI
hdri_path = manager.download_asset("kloppenheim_06", resolution="4k")
print(f"Downloaded: {hdri_path}")
```

### With Houdini Solaris

```python
import hou
from polyhaven_pipeline import PolyHavenAssetManager, SolarisStageBuilder

# Get current stage
stage = hou.pwd().stage()

# Initialize with stage
manager = PolyHavenAssetManager(config, stage)

# Create dome light
manager.setup_dome_light(hdri_path, prim_path="/lights/env")
```

---

## Security Features

| Protection | Implementation | Status |
|------------|----------------|--------|
| Path Traversal | 4-layer defense (null bytes, absolute paths, `..`, boundary check) | ✅ |
| SSRF | Domain allowlist + HTTPS enforcement | ✅ |
| File Validation | Extension whitelist + double-extension detection | ✅ |
| Download Limits | Size limits + streaming + timeouts | ✅ |
| Integrity | SHA-256 checksum verification | ✅ |
| Logging | Sanitized output (prevents log injection) | ✅ |

[View Complete Security Audit](references/comprehensive-security-audit.md)

---

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                   PolyHaven API                         │
└─────────────────────┬───────────────────────────────────┘
                      │ HTTPS + Domain Validation
                      ▼
┌─────────────────────────────────────────────────────────┐
│              SecurityValidator                           │
│  • URL allowlist    • Path sanitization   • File check  │
└─────────────────────┬───────────────────────────────────┘
                      │ Validated Request
                      ▼
┌─────────────────────────────────────────────────────────┐
│           PolyHavenAssetManager                        │
│  • Fetch assets    • Download    • Cache    • Verify   │
└─────────────────────┬───────────────────────────────────┘
                      │ USD Prims
                      ▼
┌─────────────────────────────────────────────────────────┐
│            SolarisStageBuilder                         │
│  • Scopes    • Materials    • DomeLights    • Export   │
└─────────────────────────────────────────────────────────┘
```

---

## API Reference

### `SecurityValidator`

```python
# Validate URL against allowlist
SecurityValidator.validate_download_url(url, allowed_hosts)

# Sanitize user-provided paths
SecurityValidator.sanitize_path(base_dir, user_path)

# Verify file integrity
SecurityValidator.verify_checksum(filepath, expected_hash)

# Validate file type
SecurityValidator.validate_file_type(filepath, allowed_extensions)
```

### `PolyHavenAssetManager`

```python
# Fetch available assets
assets = manager.fetch_asset_list(asset_type="hdris")

# Download with caching
path = manager.download_asset("asset_id", resolution="4k")

# Create USD DomeLight
prim = manager.setup_dome_light(hdri_path, prim_path="/lights/dome")
```

### `SolarisStageBuilder`

```python
# Create standard hierarchy (/assets, /lights, /cameras, /render)
scopes = builder.setup_standard_hierarchy()

# Export stage
builder.save_stage(filepath="output.usda")
```

---

## Configuration

```python
from polyhaven_pipeline import PipelineConfig

config = PipelineConfig(
    cache_dir=Path.home() / ".polyhaven_cache",
    max_download_size=2 * 1024**3,      # 2GB max
    download_timeout=(10, 30),           # (connect, read) seconds
    default_resolution="4k",
    allowed_hosts={                      # SSRF protection
        "polyhaven.com",
        "cdn.polyhaven.com",
        "dl.polyhaven.org"
    }
)
```

---

## Batch Processing Example

```python
from polyhaven_pipeline import batch_process_hdris

# Download 5 HDRIs at 2k resolution
downloaded = batch_process_hdris(
    asset_manager=manager,
    count=5,
    resolution="2k"
)

for path in downloaded:
    print(f"✓ {path.name}")
```

---

## Requirements

- **Houdini**: 20.0+ (with Solaris/USD)
- **Python**: 3.9+
- **Dependencies**:
  - `requests` - HTTP client
  - `pxr` - USD Python bindings (included with Houdini)
  - `hou` - Houdini Python module (included with Houdini)

---

## Development

```bash
# Run tests
pytest tests/

# Security audit
python -m security_audit

# Type checking
mypy polyhaven_pipeline/
```

---

## Contributing

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit changes (`git commit -m 'Add amazing feature'`)
4. Push to branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request

Please ensure:
- Code passes security audit
- All tests pass
- Type hints are included
- Docstrings follow Google style

---

## Security

For security concerns, please review our [Security Audit](references/comprehensive-security-audit.md) or email security@yourstudio.com.

---

## License

MIT License - see [LICENSE](LICENSE) file for details.

---

## Acknowledgments

- [PolyHaven](https://polyhaven.com) for the amazing free assets
- [SideFX](https://sidefx.com) for Houdini
- [Pixar](https://openusd.org) for Universal Scene Description

---

<p align="center">
  <sub>Built with 🔒 security in mind for production VFX pipelines</sub>
</p>
