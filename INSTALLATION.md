# Houdini PolyHaven Pipeline - Installation Guide

## Package Contents

```
houdini-polyhaven-pipeline/
├── SKILL.md                              # Main skill definition
├── scripts/
│   └── secure_implementation_example.py  # Reference implementation
└── references/
    ├── pipeline-prompt.md                # Full AI generation prompt
    └── security-audit.md                 # Security audit report
```

## Installation Methods

### Method 1: Direct Copy (Development)

Copy the skill folder to your OpenClaw skills directory:

**Windows:**
```cmd
xcopy /E /I "D:\Qsync\55_Houdini_Projects_Linux\houdini-polyhaven-pipeline" "%USERPROFILE%\.openclaw\skills\houdini-polyhaven-pipeline"
```

**Linux/macOS:**
```bash
cp -r "/mnt/d/Qsync/55_Houdini_Projects_Linux/houdini-polyhaven-pipeline" ~/.openclaw/skills/
```

### Method 2: Packaged Skill File (.skill)

The `.skill` file is a ZIP archive with a `.skill` extension.

**Create the package:**
```bash
cd "D:\Qsync\55_Houdini_Projects_Linux"
zip -r houdini-polyhaven-pipeline.skill houdini-polyhaven-pipeline/
```

**Or using Python:**
```python
import zipfile
import os

skill_dir = r"D:\Qsync\55_Houdini_Projects_Linux\houdini-polyhaven-pipeline"
output_file = r"D:\Qsync\55_Houdini_Projects_Linux\houdini-polyhaven-pipeline.skill"

with zipfile.ZipFile(output_file, 'w', zipfile.ZIP_DEFLATED) as zipf:
    for root, dirs, files in os.walk(skill_dir):
        for file in files:
            file_path = os.path.join(root, file)
            arcname = os.path.relpath(file_path, os.path.dirname(skill_dir))
            zipf.write(file_path, arcname)

print(f"Skill packaged: {output_file}")
```

**Install the .skill file:**
```bash
# Using OpenClaw CLI (if available)
openclaw skill install houdini-polyhaven-pipeline.skill

# Or manually extract to skills directory
unzip houdini-polyhaven-pipeline.skill -d ~/.openclaw/skills/
```

### Method 3: ClawHub Installation

To publish to ClawHub (for team sharing):

1. Create a ClawHub account at https://clawhub.com
2. Package the skill (see Method 2)
3. Publish:
   ```bash
   clawhub publish houdini-polyhaven-pipeline.skill
   ```

## Verification

After installation, verify the skill is recognized:

```bash
openclaw skill list
```

You should see `houdini-polyhaven-pipeline` in the output.

## Usage

Once installed, simply ask your AI assistant:

> "Generate a PolyHaven pipeline script to import 5 HDRIs and set up Karma rendering"

The skill will automatically trigger and provide security-validated code generation.

## Security Certification

This skill has passed security audit (see `references/security-audit.md`):

- ✅ Path traversal prevention
- ✅ SSRF protection (domain allowlist)
- ✅ File type validation
- ✅ Download size limits
- ✅ SSL verification mandatory
- ✅ Checksum verification

## File Locations

| File | Purpose |
|------|---------|
| `SKILL.md` | Skill definition and usage instructions |
| `scripts/secure_implementation_example.py` | Working reference implementation |
| `references/pipeline-prompt.md` | Complete AI generation specification |
| `references/security-audit.md` | Audit findings and recommendations |

---

**Created:** 2026-03-18  
**Version:** 1.0.0  
**Compatibility:** OpenClaw + Houdini 20.0+ / Solaris / USD
