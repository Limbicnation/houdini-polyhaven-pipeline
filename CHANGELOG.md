# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2026-03-18

### Added
- Initial release of Houdini PolyHaven Pipeline
- Security-audited codebase with defense-in-depth protections
- `SecurityValidator` class with path traversal, SSRF, and file validation
- `PolyHavenAssetManager` for secure asset discovery and download
- `SolarisStageBuilder` for USD stage construction
- Batch processing functionality for HDRIs
- Comprehensive security audit documentation
- Professional README with badges and examples

### Security
- Path traversal prevention (4-layer defense)
- SSRF protection with domain allowlist
- File type validation with double-extension detection
- Download size limits (configurable, default 2GB)
- SSL verification mandatory
- SHA-256 checksum verification
- Log injection prevention

[1.0.0]: https://github.com/yourusername/houdini-polyhaven-pipeline/releases/tag/v1.0.0
