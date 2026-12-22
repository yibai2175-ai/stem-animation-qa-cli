# stem-animation-qa-cli

[![CI](https://github.com/yibai2175-ai/stem-animation-qa-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/yibai2175-ai/stem-animation-qa-cli/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Pure-Python QA CLI, library, and composite GitHub Action for STEM animation scripts and render manifests. Zero required dependencies (Python 3.9+ standard library only), with optional extras for `fontTools` and `numpy`.

Built by **Yibai Studio** / **ActionBridge Labs** · MIT Licensed.

---

## Visual Preview & Case Study

![Broadcast-Grade Physics Animations in Pure Python Without TeXLive](https://yibai2175-ai.github.io/assets/devto/fig_5306140.png)

> **See this verification & visual pipeline in production:** [SymPy-Verified STEM Physics Explainer Reel Case Study](https://yibai2175-ai.github.io/case-studies/stem-physics-explainer-reel/)

---

## What It Checks (5 Modules)

| Module | Checks | Key Codes |
| :--- | :--- | :--- |
| **`latex`** | matplotlib mathtext & LaTeX pitfalls: `\pmod`, unescaped `%`, unmatched `$` / `$$`, `\operatorname`, `\xrightarrow` (Python AST mode avoids false positives on plain matplotlib title percentages) | `LATEX_PMOD`, `LATEX_UNESCAPED_PERCENT`, `LATEX_UNMATCHED_DOLLAR`, `LATEX_UNSUPPORTED_OPERATORNAME`, `LATEX_UNSUPPORTED_XRIGHTARROW` |
| **`safe_zone`** | Aspect ratio & safe-zone margin validation for `16:9` (`1920x1080`) and `9:16` (`1080x1920`) with `action`, `title`, `hud`, and `caption` boxes (auto-scales matching aspect resolutions, e.g. `1280x720`) | `SAFE_ZONE_ASPECT_MISMATCH`, `SAFE_ZONE_FRAME_CLIP`, `SAFE_ZONE_OVERFLOW`, `SAFE_ZONE_SMALL_FONT` |
| **`numerical`** | NaN / Inf detection (including string `"NaN"` / `"Inf"`), finiteness ratio stats, energy-drift tolerance `|dE/E0| <= tol`, and optional array bounds | `NUM_NAN_DETECTED`, `NUM_INF_DETECTED`, `NUM_ENERGY_DRIFT`, `NUM_OUT_OF_BOUNDS` |
| **`audio`** | Pure-Python PCM WAV (8/16/24/32-bit) & manifest validator: sample rate (`48000 Hz` default), RMS/peak dBFS, `-6.0 dBFS` target window (`+/- 3.0 dB`), `0 dBFS` clip count, silence & non-finite guards | `AUDIO_SAMPLE_RATE`, `AUDIO_PEAK_HIGH`, `AUDIO_PEAK_LOW`, `AUDIO_CLIPPING`, `AUDIO_SILENT` |
| **`glyphs`** | Unicode/font glyph coverage checker: exact `cmap` checks against TTF/OTF/TTC via optional `fontTools`, or stdlib fallback flagging CJK/fullwidth code-point ranges (`U+3000..U+303F`, `U+3040..U+30FF`, `U+3400..U+4DBF`, `U+4E00..U+9FFF`, `U+AC00..U+D7AF`, `U+F900..U+FAFF`, `U+FF00..U+FFEF`), replacement char `U+FFFD`, and non-ASCII text in `--ascii-only` mode | `GLYPH_MISSING_IN_FONT`, `GLYPH_CJK_UNSUPPORTED`, `GLYPH_REPLACEMENT_CHAR`, `GLYPH_NON_ASCII` |

---

## Installation

```bash
# Pure Python stdlib only
pip install .

# With optional fontTools (TTF/OTF/TTC cmap inspection) and numpy support
pip install ".[all]"
# or individually: ".[font]" / ".[numeric]"
```

You can also run directly from a checkout without installing:

```bash
python3 -m stem_qa --version
```

---

## CLI Usage

```bash
# Run all 5 modules configured in a render manifest
python3 -m stem_qa check examples/clean_manifest.json --format markdown

# Machine-readable JSON report written to file
python3 -m stem_qa check examples/buggy_manifest.json --format json --output qa-report.json

# Run individual modules
python3 -m stem_qa latex scene.py label.tex
python3 -m stem_qa safe-zone render_manifest.json --aspect 9:16
python3 -m stem_qa numerical sim_data.json --tol 1e-4
python3 -m stem_qa audio narration.wav --target-rate 48000 --target-peak -6.0 --peak-tol 3.0
python3 -m stem_qa glyphs captions.txt --font /path/to/font.ttf
python3 -m stem_qa glyphs captions.txt --ascii-only
```

### Exit Codes

- `0` — PASS (zero errors, and zero warnings if `--fail-on-warn` is passed)
- `1` — FAIL (one or more errors, or warnings with `--fail-on-warn`)
- `2` — Usage, file I/O, or JSON parse error

---

## Python Library API

```python
from stem_qa import (
    check_audio_wav,
    check_glyph_coverage,
    check_latex_source,
    check_manifest,
    check_numerical,
    check_safe_zones,
)

latex_report = check_latex_source(r"$a \equiv b \pmod{n}$", mode="mathtext")
print(latex_report.passed, [f.to_dict() for f in latex_report.findings])

manifest_report = check_manifest("examples/clean_manifest.json")
print(manifest_report.to_dict())
```

---

## GitHub Action Usage

```yaml
name: STEM Animation QA

on: [push, pull_request]

jobs:
  qa:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: yibai2175-ai/stem-animation-qa-cli@v1.0.0
        with:
          manifest: examples/clean_manifest.json
          format: markdown
          fail-on-warn: "false"
```

Optional inputs: `latex-paths`, `audio-path`, `glyph-paths`, `font-path`, `ascii-only`, `install-extras` (`none` | `font` | `numeric` | `all`), `report-path`, `python-version`.

Outputs: `status` (`pass` or `fail`), `report-json`.

---

## Running Tests

```bash
python3 -W error::RuntimeWarning -m unittest -v tests/test_qa.py
```

---

## Production STEM Animation Packs & Interactive Lab

Looking for ready-to-render physics and algorithm animation pipelines, or custom production?

| Resource | Details | Link |
| :--- | :--- | :--- |
| **Free Starter `v3.0`** | Free sample STEM animation scenes & starter scripts | [Get Free Starter (`adsbb`)](https://yibai4.gumroad.com/l/adsbb) |
| **Pack 01 `v2.0`** | Physics & math animation pack — code `EARLY19` | [View Pack 01 (`zndgil`)](https://yibai4.gumroad.com/l/zndgil) |
| **Pack 03 `v2.0`** | Algorithms & CS animation pack — code `ALGO14` | [View Pack 03 (`nvhfdx`)](https://yibai4.gumroad.com/l/nvhfdx) |
| **Mega-Bundle `v4.0`** | Full STEM animation bundle — code `BUNDLE45` | [View Mega-Bundle (`hrtmnw`)](https://yibai4.gumroad.com/l/hrtmnw) |
| **Custom Animation (`$79` / `$149`)** | Commissioned physics/STEM animations tailored to your deck or video | [Order Custom (`kodakm`)](https://yibai4.gumroad.com/l/kodakm) |
| **Interactive Physics Lab `/lab v5.0`** | Live browser-based physics simulations | [Open `/lab v5.0`](https://actionbridge-mcp-hf3mflzhvq-de.a.run.app/lab) |

More open-source tools: [github.com/yibai2175-ai](https://github.com/yibai2175-ai) · Contact: `yibai2175@gmail.com`

---

## Live 24-Model Interactive Physics Lab & STEM Kits

Explore 24 deterministic, browser-native 60fps physics and math simulations (zero install, dark cinema & lecture paper themes, `1920x1080` PNG & WebM export) alongside our production STEM kits:

| Resource | Link |
| :--- | :--- |
| **Live 24-Model Interactive Physics Lab (`/lab`)** | [actionbridge-mcp-hf3mflzhvq-de.a.run.app/lab](https://actionbridge-mcp-hf3mflzhvq-de.a.run.app/lab) |
| **Live 1080p Showcase (`/showcase`)** | [actionbridge-mcp-hf3mflzhvq-de.a.run.app/showcase](https://actionbridge-mcp-hf3mflzhvq-de.a.run.app/showcase) |
| **All-Access STEM & MCP Mega-Bundle (Packs 01-06)** | [yibai4.gumroad.com/l/hrtmnw](https://yibai4.gumroad.com/l/hrtmnw) |

---

## License

[MIT License](LICENSE) © 2026 Yibai Studio
