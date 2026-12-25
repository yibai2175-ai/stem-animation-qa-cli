# stem-animation-qa-cli

[![CI](https://github.com/yibai2175-ai/stem-animation-qa-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/yibai2175-ai/stem-animation-qa-cli/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Pure-Python QA CLI, library, and composite GitHub Action for STEM animation scripts and render manifests. Zero required dependencies (Python 3.9+ standard library only), with optional extras for `fontTools` and `numpy`.

Built by **Yibai Studio** / **ActionBridge Labs** · MIT Licensed.

---

## Visual Preview & Case Study

![1080p Physics Animations in Pure Python Without TeXLive](https://yibai2175-ai.github.io/assets/devto/fig_5306140.png)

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
| **`production`** *(opt-in)* | Additive delivery-preset & stream advisories (`--preset` / `--advisories`): YouTube `16:9` (`1920x1080`) & TikTok/Shorts `9:16` (`1080x1920`) resolution/aspect checks, odd-dimension H.264/yuv420p guard, FPS & duration/A-V sync advisories, platform safe margins, and audio-stream sanity (sample rate, channels, bitrate, codec, RMS vs peak) | `SAFE_ZONE_PRESET_RESOLUTION`, `SAFE_ZONE_MARGIN_ADVISORY`, `SAFE_ZONE_ODD_DIMENSION`, `PROD_FPS_*`, `PROD_DURATION_*`, `PROD_AV_DURATION_MISMATCH`, `PROD_AUDIO_*`, `PROD_SAFE_MARGIN_INTRUSION` |

> All existing 5 check modules, check codes, and CLI defaults remain unchanged unless `--preset`, `--advisories`, or `"production_qa": true` is explicitly enabled.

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
# Run all 5 modules and emit a GitHub PR-comment Markdown report (--markdown or --format markdown)
python3 -m stem_qa check examples/clean_manifest.json --markdown

# Opt-in YouTube 16:9 (1920x1080) / TikTok & Shorts 9:16 (1080x1920) presets & production advisories
python3 -m stem_qa check examples/clean_manifest.json --preset youtube --advisories --format json
python3 -m stem_qa safe-zone render_manifest.json --preset tiktok

# Deterministic RFC-8259 JSON report written to file (sorted keys, canonical finding order, allow_nan=False)
python3 -m stem_qa check examples/buggy_manifest.json --format json --output qa-report.json

# Run individual modules
python3 -m stem_qa latex scene.py label.tex
python3 -m stem_qa safe-zone render_manifest.json --aspect 9:16
python3 -m stem_qa numerical sim_data.json --tol 1e-4
python3 -m stem_qa audio narration.wav --target-rate 48000 --target-peak -6.0 --peak-tol 3.0 --markdown
python3 -m stem_qa glyphs captions.txt --font /path/to/font.ttf
python3 -m stem_qa glyphs captions.txt --ascii-only
```

### Verified PR-Comment Report Output (`--markdown`, verbatim stdout)

Run `python3 -W error::RuntimeWarning -m stem_qa check examples/clean_manifest.json --markdown`:

```markdown
## STEM Animation QA Report — **PASS**

![STEM QA: PASS](https://img.shields.io/badge/STEM_QA-PASS-brightgreen)

- **Target:** `examples/clean_manifest.json`
- **Errors:** `0`
- **Warnings:** `0`

### Video / Media QA Check

| Check | Value | Target / Spec | Status |
| :--- | :--- | :--- | :---: |
| **Resolution** | `1920x1080` (`16:9`) | `16:9` / `9:16` | **PASS** |
| **FPS** | `60 fps` | `> 0 fps` | **PASS** |
| **Codec** | `h264` | declared container/codec | **PASS** |
| **Duration** | `10.00 s` | `> 0 s` | **PASS** |
| **Peak dBFS** | `-6.20 dBFS` | `-6.0 +/- 3.0 dBFS` | **PASS** |
| **Clipping** | `0 sample(s)` | `0 sample(s)` | **PASS** |

### Module Results

| Module | Status | Errors | Warnings |
| :--- | :---: | :---: | :---: |
| `latex` | **PASS** | 0 | 0 |
| `safe_zone` | **PASS** | 0 | 0 |
| `numerical` | **PASS** | 0 | 0 |
| `audio` | **PASS** | 0 | 0 |
| `glyphs` | **PASS** | 0 | 0 |

---
*Generated by [stem-animation-qa-cli](https://github.com/yibai2175-ai/stem-animation-qa-cli) — Yibai Studio / ActionBridge Labs*
```

Example failure report (`python3 -W error::RuntimeWarning -m stem_qa check examples/buggy_manifest.json --markdown`, exit code `1`):

```markdown
## STEM Animation QA Report — **FAIL**

![STEM QA: FAIL](https://img.shields.io/badge/STEM_QA-FAIL-critical)

- **Target:** `examples/buggy_manifest.json`
- **Errors:** `14`
- **Warnings:** `1`

### Video / Media QA Check

| Check | Value | Target / Spec | Status |
| :--- | :--- | :--- | :---: |
| **Resolution** | `1080x1920` (`9:16`) | `16:9` / `9:16` | **PASS** |
| **FPS** | `24 fps` | `> 0 fps` | **PASS** |
| **Codec** | `mpeg4` | declared container/codec | **PASS** |
| **Duration** | `5.00 s` | `> 0 s` | **PASS** |
| **Peak dBFS** | `0.00 dBFS` | `-6.0 +/- 3.0 dBFS` | **FAIL** |
| **Clipping** | `42 sample(s)` | `0 sample(s)` | **FAIL** |

### Module Results

| Module | Status | Errors | Warnings |
| :--- | :---: | :---: | :---: |
| `latex` | **FAIL** | 5 | 0 |
| `safe_zone` | **FAIL** | 2 | 1 |
| `numerical` | **FAIL** | 3 | 0 |
| `audio` | **FAIL** | 3 | 0 |
| `glyphs` | **FAIL** | 1 | 0 |

### Findings

- **ERROR** `LATEX_PMOD` (`examples/buggy_manifest.json#latex.snippets:1`): Unsupported matplotlib mathtext command '\pmod'; replace with '\ (\mathrm{mod}\ ...)' or full LaTeX backend.
- **ERROR** `LATEX_UNESCAPED_PERCENT` (`examples/buggy_manifest.json#latex.snippets:2`): Unescaped '%' in LaTeX/mathtext expression (escape as '\%').
- **ERROR** `LATEX_UNMATCHED_DOLLAR` (`examples/buggy_manifest.json#latex.snippets:3`): Unmatched '$' delimiter detected (escape literal dollars as '\$').
- **ERROR** `LATEX_UNSUPPORTED_OPERATORNAME` (`examples/buggy_manifest.json#latex.snippets:4`): Unsupported matplotlib mathtext command '\operatorname'; replace with '\mathrm{...}'.
- **ERROR** `LATEX_UNSUPPORTED_XRIGHTARROW` (`examples/buggy_manifest.json#latex.snippets:5`): Unsupported matplotlib mathtext command '\xrightarrow'; replace with '\overset{...}{\longrightarrow}' or '\to'.
- **ERROR** `SAFE_ZONE_OVERFLOW` (`clipped_title`): Element 'clipped_title' (title) exceeds safe box (64.0, 160.0, 1016.0, 1600.0) with (10.0, 40.0, 1070.0, 160.0).
- **WARN** `SAFE_ZONE_SMALL_FONT` (`clipped_title`): Element 'clipped_title' font_px=14.0 is below recommended minimum 18.0px for legibility.
- **ERROR** `SAFE_ZONE_OVERFLOW` (`low_caption`): Element 'low_caption' (caption) exceeds safe box (86.0, 1320.0, 916.0, 1620.0) with (86.0, 1500.0, 1006.0, 1760.0).
- **ERROR** `NUM_ENERGY_DRIFT` (`energies`): Energy relative drift 0.008 exceeds tolerance 0.001 (final=0.008, E0=10).
- **ERROR** `NUM_NAN_DETECTED` (`psi_real`): Series 'psi_real' contains 1 NaN value(s) (first at index 1).
- **ERROR** `NUM_INF_DETECTED` (`psi_real`): Series 'psi_real' contains 1 Inf value(s) (first at index 2).
- **ERROR** `AUDIO_SAMPLE_RATE` (`hot_mix`): Sample rate 44100 Hz != required 48000 Hz.
- **ERROR** `AUDIO_PEAK_HIGH` (`hot_mix`): Peak level 0.00 dBFS hits or exceeds 0.00 dBFS ceiling.
- **ERROR** `AUDIO_CLIPPING` (`hot_mix`): Detected 42 clipped sample(s) at or above 0 dBFS.
- **ERROR** `GLYPH_CJK_UNSUPPORTED` (`examples/buggy_manifest.json#glyphs.text`): Detected 2 CJK/fullwidth code point(s) without a CJK font declaration: U+4E2D, U+6587.

---
*Generated by [stem-animation-qa-cli](https://github.com/yibai2175-ai/stem-animation-qa-cli) — Yibai Studio / ActionBridge Labs*
```

### Exit Codes

- `0` — PASS (zero errors, and zero warnings if `--fail-on-warn` is passed)
- `1` — FAIL (one or more errors, or warnings with `--fail-on-warn`)
- `2` — Usage, file I/O, or JSON parse error

---

## Python Library API

```python
from stem_qa import (
    DELIVERY_PRESETS,
    check_audio_wav,
    check_glyph_coverage,
    check_latex_source,
    check_manifest,
    check_numerical,
    check_production_advisories,
    check_safe_zones,
    resolve_delivery_preset,
)

latex_report = check_latex_source(r"$a \equiv b \pmod{n}$", mode="mathtext")
print(latex_report.passed, [f.to_dict() for f in latex_report.findings])

manifest_report = check_manifest(
    "examples/clean_manifest.json",
    preset="youtube",
    include_advisories=True,
)
print(manifest_report.to_json())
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
# 46 stdlib deterministic tests, zero warnings
python3 -W error::RuntimeWarning -m unittest -v tests/test_qa.py
```

---

## Production STEM Animation Packs & Interactive Lab

Looking for ready-to-render physics and algorithm animation pipelines, or custom production?

| Resource | Details | Link |
| :--- | :--- | :--- |
| **All-Access Bundle `v6.5` (Packs 01–06)** | Verified multi-pack STEM animation & MCP toolkit bundle (`hrtmnw`) | [View All-Access Bundle `v6.5` (`hrtmnw`)](https://yibai4.gumroad.com/l/hrtmnw) |
| **Pack 03 `v2.0` — Visual Algorithms Suite** | 7 pure-NumPy visual algorithm scripts (`ALGO14`) | [View Pack 03 `v2.0` (`ALGO14`)](https://yibai4.gumroad.com/l/nvhfdx) |
| **Custom Animation (`$79` / `$149`)** | Commissioned physics/STEM animations tailored to your deck or video | [Order Custom (`kodakm`)](https://yibai4.gumroad.com/l/kodakm) |
| **24-Model Interactive Physics Lab (`/lab v6.5`)** | Live browser-based 60fps physics simulations (`#lab-featured-strip` & `?model=` permalinks) | [Open `/lab#lab-featured-strip`](https://actionbridge-mcp-hf3mflzhvq-de.a.run.app/lab#lab-featured-strip) |
| **Live 1080p Showcase (`/showcase`)** | Rendered 1080p physics animation gallery | [Open `/showcase`](https://actionbridge-mcp-hf3mflzhvq-de.a.run.app/showcase) |
| **Free Browser Tools & `actionbridge-mcp`** | Live Cloud Run revision: `actionbridge-mcp-00077-zzk` (`ec59d9c`, `608/608`, `53` suites) · GitHub `main`: `624a175` (`632/632`, `55` suites, CI `51841799372`) | [EN `/tools/`](https://yibai2175-ai.github.io/tools/) · [JP `/jp/tools/`](https://yibai2175-ai.github.io/jp/tools/) · [Dogfood preset](https://actionbridge-mcp-hf3mflzhvq-de.a.run.app/playground?tool=audit_mcp_token_budget&preset=dogfood) |
| **Glama MCP Connector** | ActionBridge MCP remote connector directory listing | [Glama MCP Connector](https://glama.ai/mcp/connectors/io.github.yibai2175-ai/actionbridge-mcp) |

More open-source tools: [github.com/yibai2175-ai](https://github.com/yibai2175-ai) · Contact: `yibai2175@gmail.com`

---

## Live 24-Model Interactive Physics Lab & STEM Kits

Explore 24 deterministic, browser-native 60fps physics and math simulations (zero install, dark cinema & lecture paper themes, `#lab-featured-strip` & `?model=` permalinks, `1920x1080` PNG & WebM export) alongside our production STEM kits:

| Resource | Link |
| :--- | :--- |
| **Live 24-Model Interactive Physics Lab (`/lab v6.5`)** | [actionbridge-mcp-hf3mflzhvq-de.a.run.app/lab#lab-featured-strip](https://actionbridge-mcp-hf3mflzhvq-de.a.run.app/lab#lab-featured-strip) |
| **Live 1080p Showcase (`/showcase`)** | [actionbridge-mcp-hf3mflzhvq-de.a.run.app/showcase](https://actionbridge-mcp-hf3mflzhvq-de.a.run.app/showcase) |
| **Live MCP Playground (`actionbridge-mcp-00077-zzk` live: `ec59d9c`, `608/608`, `53` suites; `main` `624a175`: `632/632`, `55` suites, CI `51841799372`)** | [Dogfood Audit (`?tool=audit_mcp_token_budget&preset=dogfood`)](https://actionbridge-mcp-hf3mflzhvq-de.a.run.app/playground?tool=audit_mcp_token_budget&preset=dogfood) |
| **Glama MCP Connector** | [glama.ai/mcp/connectors/io.github.yibai2175-ai/actionbridge-mcp](https://glama.ai/mcp/connectors/io.github.yibai2175-ai/actionbridge-mcp) |
| **All-Access Bundle `v6.5` (Packs 01–06)** | [yibai4.gumroad.com/l/hrtmnw](https://yibai4.gumroad.com/l/hrtmnw) |

---

## License

[MIT License](LICENSE) © 2026 Yibai Studio
