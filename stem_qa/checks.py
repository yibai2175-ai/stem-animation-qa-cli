"""Core QA check modules for STEM animation scripts and render manifests.

All checks work using the Python standard library only. Optional extras:
- fontTools: exact glyph coverage checks against TTF/OTF/TTC font files.
- numpy: accepts numpy ndarrays directly in numerical/audio APIs.
"""

from __future__ import annotations

import ast
import json
import math
import re
import struct
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

SEVERITY_ERROR = "ERROR"
SEVERITY_WARN = "WARN"
SEVERITY_INFO = "INFO"

_SEVERITY_RANK: Dict[str, int] = {
    SEVERITY_ERROR: 0,
    SEVERITY_WARN: 1,
    SEVERITY_INFO: 2,
}


def _sorted_findings(findings: Sequence["Finding"]) -> List["Finding"]:
    """Return findings in a deterministic canonical order."""
    return sorted(
        findings,
        key=lambda f: (
            _SEVERITY_RANK.get(f.severity, 3),
            f.code,
            f.location,
            f.message,
        ),
    )


def _dump_deterministic_json(payload: Mapping[str, Any], *, indent: int = 2) -> str:
    """Serialize a report payload to deterministic, RFC-8259-compliant JSON."""
    return json.dumps(
        payload,
        indent=indent,
        sort_keys=True,
        ensure_ascii=True,
        allow_nan=False,
    )


@dataclass
class Finding:
    """Single QA issue or informational note."""

    module: str
    code: str
    severity: str
    message: str
    location: str = ""

    def to_dict(self) -> Dict[str, str]:
        data = {
            "module": self.module,
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
        }
        if self.location:
            data["location"] = self.location
        return data


@dataclass
class CheckReport:
    """Result from a single QA check module."""

    module: str
    findings: List[Finding] = field(default_factory=list)
    metrics: Dict[str, Any] = field(default_factory=dict)

    @property
    def error_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == SEVERITY_ERROR)

    @property
    def warn_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == SEVERITY_WARN)

    @property
    def passed(self) -> bool:
        return self.error_count == 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "module": self.module,
            "status": "PASS" if self.passed else "FAIL",
            "error_count": self.error_count,
            "warn_count": self.warn_count,
            "metrics": self.metrics,
            "findings": [f.to_dict() for f in _sorted_findings(self.findings)],
        }

    def to_json(self, *, indent: int = 2) -> str:
        """Serialize this module report to deterministic JSON."""
        return _dump_deterministic_json(self.to_dict(), indent=indent)


@dataclass
class QAReport:
    """Aggregated report across one or more QA check modules."""

    target: str
    checks: List[CheckReport] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def error_count(self) -> int:
        return sum(c.error_count for c in self.checks)

    @property
    def warn_count(self) -> int:
        return sum(c.warn_count for c in self.checks)

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "target": self.target,
            "status": "PASS" if self.passed else "FAIL",
            "error_count": self.error_count,
            "warn_count": self.warn_count,
            "checks": [c.to_dict() for c in self.checks],
        }
        if self.metadata:
            payload["metadata"] = self.metadata
        return payload

    def to_json(self, *, indent: int = 2) -> str:
        """Serialize the aggregated report to deterministic JSON."""
        return _dump_deterministic_json(self.to_dict(), indent=indent)


# ---------------------------------------------------------------------------
# Module 1: LaTeX / matplotlib mathtext pitfall checker
# ---------------------------------------------------------------------------

_LATEX_CMD_PATTERNS: Tuple[Tuple[re.Pattern[str], str, str], ...] = (
    (
        re.compile(r"(?<!\\)(?:\\\\)*\\pmod\b"),
        "LATEX_PMOD",
        r"Unsupported matplotlib mathtext command '\pmod'; replace with '\ (\mathrm{mod}\ ...)' or full LaTeX backend.",
    ),
    (
        re.compile(r"(?<!\\)(?:\\\\)*\\operatorname\b"),
        "LATEX_UNSUPPORTED_OPERATORNAME",
        r"Unsupported matplotlib mathtext command '\operatorname'; replace with '\mathrm{...}'.",
    ),
    (
        re.compile(r"(?<!\\)(?:\\\\)*\\xrightarrow\b"),
        "LATEX_UNSUPPORTED_XRIGHTARROW",
        r"Unsupported matplotlib mathtext command '\xrightarrow'; replace with '\overset{...}{\longrightarrow}' or '\to'.",
    ),
)

_LATEX_HINT_RE = re.compile(
    r"\\(?:frac|sqrt|sum|int|prod|lim|alpha|beta|gamma|delta|theta|lambda|mu|omega|"
    r"sigma|phi|psi|pi|partial|nabla|infty|mathrm|mathbf|mathbb|mathcal|text|left|right|"
    r"pmod|operatorname|xrightarrow|overset|underset|cdot|times|approx|equiv|leq|geq)\b"
)

_PYTHON_TEX_CALLS = frozenset(
    {
        "Tex",
        "MathTex",
        "SingleStringMathTex",
    }
)


def _count_preceding_backslashes(text: str, index: int) -> int:
    count = 0
    pos = index - 1
    while pos >= 0 and text[pos] == "\\":
        count += 1
        pos -= 1
    return count


def _scan_dollar_segments(text: str) -> Tuple[List[str], bool]:
    """Return (math_segments, has_unmatched_dollar).

    Handles escaped dollars (\\$) and paired display-math delimiters ($$...$$).
    """
    segments: List[str] = []
    i = 0
    n = len(text)
    in_delim: Optional[str] = None
    seg_start = 0

    while i < n:
        ch = text[i]
        if ch == "$" and _count_preceding_backslashes(text, i) % 2 == 0:
            is_double = i + 1 < n and text[i + 1] == "$"
            token = "$$" if is_double else "$"
            if in_delim is None:
                in_delim = token
                seg_start = i + len(token)
            elif in_delim == token:
                segments.append(text[seg_start:i])
                in_delim = None
            elif in_delim == "$$" and token == "$":
                # Single dollar inside display math creates an unmatched delimiter.
                return segments, True
            else:
                # Double dollar while expecting single dollar leaves delimiter mismatched.
                return segments, True
            i += len(token)
            continue
        i += 1

    return segments, (in_delim is not None)


def _has_unescaped_percent(text: str) -> bool:
    for idx, ch in enumerate(text):
        if ch == "%" and _count_preceding_backslashes(text, idx) % 2 == 0:
            return True
    return False


def _inspect_latex_snippet(
    snippet: str,
    location: str,
    findings: List[Finding],
    *,
    check_plain_percent: bool,
    force_math: bool = False,
) -> int:
    """Inspect a single snippet and return the number of pitfalls found."""
    initial = len(findings)
    segments, unmatched = _scan_dollar_segments(snippet)
    is_math_context = force_math or bool(segments) or bool(_LATEX_HINT_RE.search(snippet))

    if unmatched:
        findings.append(
            Finding(
                module="latex",
                code="LATEX_UNMATCHED_DOLLAR",
                severity=SEVERITY_ERROR,
                message=r"Unmatched '$' delimiter detected (escape literal dollars as '\$').",
                location=location,
            )
        )

    for pattern, code, message in _LATEX_CMD_PATTERNS:
        if pattern.search(snippet):
            findings.append(
                Finding(
                    module="latex",
                    code=code,
                    severity=SEVERITY_ERROR,
                    message=message,
                    location=location,
                )
            )

    percent_hit = False
    if segments:
        percent_hit = any(_has_unescaped_percent(seg) for seg in segments)
    elif check_plain_percent and is_math_context:
        percent_hit = _has_unescaped_percent(snippet)

    if percent_hit:
        findings.append(
            Finding(
                module="latex",
                code="LATEX_UNESCAPED_PERCENT",
                severity=SEVERITY_ERROR,
                message=r"Unescaped '%' in LaTeX/mathtext expression (escape as '\%').",
                location=location,
            )
        )

    return len(findings) - initial


def _extract_python_strings(source: str) -> Tuple[List[Tuple[int, str, bool]], bool]:
    """Extract (lineno, string_value, is_tex_call_arg) tuples from Python source."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return [], False

    tex_arg_ids = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func_name = ""
            if isinstance(node.func, ast.Name):
                func_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                func_name = node.func.attr
            if func_name in _PYTHON_TEX_CALLS:
                for arg in node.args:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        tex_arg_ids.add(id(arg))
                for kw in node.keywords:
                    if (
                        kw.arg in {"label", "text", "title", "xlabel", "ylabel"}
                        and isinstance(kw.value, ast.Constant)
                        and isinstance(kw.value.value, str)
                    ):
                        tex_arg_ids.add(id(kw.value))

    items: List[Tuple[int, str, bool]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            val = node.value
            is_call_arg = id(node) in tex_arg_ids
            if is_call_arg or "$" in val or "\\" in val:
                items.append((getattr(node, "lineno", 1), val, is_call_arg))
    items.sort(key=lambda item: item[0])
    return items, True


def check_latex_source(
    source: str,
    *,
    source_name: str = "<string>",
    mode: str = "auto",
) -> CheckReport:
    """Check LaTeX / matplotlib mathtext snippets or Python animation scripts.

    Modes:
    - ``"auto"``: infer ``"python"`` when ``source_name`` ends with ``.py``, else ``"mathtext"``.
    - ``"python"``: parse AST string literals and inspect math/TeX call arguments.
    - ``"mathtext"``: inspect each non-comment line as a mathtext/LaTeX snippet.
    """
    if mode == "auto":
        resolved_mode = "python" if source_name.endswith(".py") else "mathtext"
    else:
        resolved_mode = mode

    findings: List[Finding] = []
    checked_snippets = 0

    if resolved_mode == "python":
        strings, parsed_ok = _extract_python_strings(source)
        if not parsed_ok:
            findings.append(
                Finding(
                    module="latex",
                    code="LATEX_PARSE_FALLBACK",
                    severity=SEVERITY_WARN,
                    message="Python AST parse failed; falling back to line-based scan.",
                    location=source_name,
                )
            )
            resolved_mode = "mathtext"
        else:
            for lineno, value, is_tex_arg in strings:
                checked_snippets += 1
                _inspect_latex_snippet(
                    value,
                    f"{source_name}:{lineno}",
                    findings,
                    check_plain_percent=True,
                    force_math=is_tex_arg,
                )

    if resolved_mode != "python":
        for lineno, line in enumerate(source.splitlines(), start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith("%"):
                continue
            checked_snippets += 1
            _inspect_latex_snippet(
                line,
                f"{source_name}:{lineno}",
                findings,
                check_plain_percent=True,
                force_math=False,
            )

    return CheckReport(
        module="latex",
        findings=findings,
        metrics={
            "source": source_name,
            "mode": resolved_mode,
            "checked_snippets": checked_snippets,
            "pitfalls_found": sum(1 for f in findings if f.severity == SEVERITY_ERROR),
        },
    )


def check_latex_file(path: Union[str, Path], *, mode: str = "auto") -> CheckReport:
    """Read a file and run :func:`check_latex_source` on its contents."""
    file_path = Path(path)
    content = file_path.read_text(encoding="utf-8")
    return check_latex_source(content, source_name=str(file_path), mode=mode)


# ---------------------------------------------------------------------------
# Module 2: Aspect ratio & safe-zone margin validator
# ---------------------------------------------------------------------------

SAFE_ZONE_PRESETS: Dict[str, Dict[str, Any]] = {
    "16:9": {
        "width": 1920,
        "height": 1080,
        "ratio": 16.0 / 9.0,
        "boxes": {
            "action": {"x": 64, "y": 36, "w": 1792, "h": 1008},
            "title": {"x": 96, "y": 54, "w": 1728, "h": 972},
            "hud": {"x": 115, "y": 65, "w": 1690, "h": 950},
            "caption": {"x": 192, "y": 810, "w": 1536, "h": 216},
        },
    },
    "9:16": {
        "width": 1080,
        "height": 1920,
        "ratio": 9.0 / 16.0,
        "boxes": {
            "action": {"x": 36, "y": 96, "w": 1008, "h": 1728},
            "title": {"x": 64, "y": 160, "w": 952, "h": 1440},
            "hud": {"x": 64, "y": 200, "w": 896, "h": 1320},
            "caption": {"x": 86, "y": 1320, "w": 830, "h": 300},
        },
    },
}


DELIVERY_PRESETS: Dict[str, Dict[str, Any]] = {
    "youtube": {
        "label": "YouTube 16:9",
        "aspect": "16:9",
        "width": 1920,
        "height": 1080,
        "standard_fps": (23.976, 24.0, 25.0, 29.97, 30.0, 50.0, 59.94, 60.0, 120.0),
        "min_fps": 24.0,
        "max_fps": 60.0,
        "min_duration_sec": 1.0,
        "max_duration_sec": 43200.0,
        "recommended_sample_rate": 48000,
        "recommended_channels": (1, 2),
        "min_margins": {"left": 96.0, "right": 96.0, "top": 54.0, "bottom": 54.0},
    },
    "shorts": {
        "label": "TikTok/Shorts 9:16",
        "aspect": "9:16",
        "width": 1080,
        "height": 1920,
        "standard_fps": (23.976, 24.0, 25.0, 29.97, 30.0, 50.0, 59.94, 60.0, 120.0),
        "min_fps": 24.0,
        "max_fps": 60.0,
        "min_duration_sec": 1.0,
        "max_duration_sec": 180.0,
        "recommended_sample_rate": 48000,
        "recommended_channels": (1, 2),
        "min_margins": {"left": 64.0, "right": 120.0, "top": 160.0, "bottom": 320.0},
    },
}

_DELIVERY_PRESET_ALIASES: Dict[str, str] = {
    "youtube": "youtube",
    "youtube-16x9": "youtube",
    "youtube_16_9": "youtube",
    "youtube-16:9": "youtube",
    "yt": "youtube",
    "16:9": "youtube",
    "shorts": "shorts",
    "tiktok": "shorts",
    "tiktok-9x16": "shorts",
    "tiktok_9_16": "shorts",
    "tiktok-9:16": "shorts",
    "tiktok-shorts": "shorts",
    "tiktok_shorts": "shorts",
    "reels": "shorts",
    "9:16": "shorts",
}


def resolve_delivery_preset(name: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Resolve a delivery preset name or alias to ``(canonical_key, preset_dict)``."""
    key = _DELIVERY_PRESET_ALIASES.get(str(name).strip().lower())
    if key is None:
        return None
    return key, DELIVERY_PRESETS[key]


def _normalize_box(raw: Mapping[str, Any]) -> Optional[Tuple[float, float, float, float]]:
    """Normalize either (x, y, w, h) or (x0, y0, x1, y1) box representation."""
    if all(k in raw for k in ("x", "y", "w", "h")):
        x, y, w, h = float(raw["x"]), float(raw["y"]), float(raw["w"]), float(raw["h"])
        return x, y, x + w, y + h
    if all(k in raw for k in ("x0", "y0", "x1", "y1")):
        return float(raw["x0"]), float(raw["y0"]), float(raw["x1"]), float(raw["y1"])
    return None


def _scale_box(
    box: Mapping[str, float],
    scale_x: float,
    scale_y: float,
) -> Tuple[float, float, float, float]:
    x0 = box["x"] * scale_x
    y0 = box["y"] * scale_y
    x1 = (box["x"] + box["w"]) * scale_x
    y1 = (box["y"] + box["h"]) * scale_y
    return x0, y0, x1, y1


def _parse_margin_spec(raw: Any, scale_x: float = 1.0, scale_y: float = 1.0) -> Optional[Dict[str, float]]:
    """Parse an edge margin specification (scalar px or mapping) scaled to frame size."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        if not math.isfinite(val) or val < 0:
            return None
        return {
            "left": val * scale_x,
            "right": val * scale_x,
            "top": val * scale_y,
            "bottom": val * scale_y,
        }
    if isinstance(raw, Mapping):
        out: Dict[str, float] = {}
        for side, scale in (("left", scale_x), ("right", scale_x), ("top", scale_y), ("bottom", scale_y)):
            val = raw.get(side, 0.0)
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)) or float(val) < 0:
                return None
            out[side] = float(val) * scale
        return out
    return None


def _check_element_margins(
    elem_id: str,
    coords: Tuple[float, float, float, float],
    width: float,
    height: float,
    min_margins: Mapping[str, float],
) -> List[str]:
    """Return human-readable margin violations for a box against minimum edge margins."""
    x0, y0, x1, y1 = coords
    actual = {
        "left": x0,
        "right": width - x1,
        "top": y0,
        "bottom": height - y1,
    }
    violations: List[str] = []
    for side in ("left", "right", "top", "bottom"):
        req = float(min_margins[side])
        if actual[side] < req - 1e-6:
            violations.append(f"{side}={actual[side]:.1f}px < {req:.1f}px")
    return violations


def check_safe_zones(
    spec: Mapping[str, Any],
    *,
    expected_aspect: Optional[str] = None,
    aspect_tol: float = 0.01,
    min_font_px: float = 18.0,
    preset: Optional[str] = None,
) -> CheckReport:
    """Validate resolution, aspect ratio, delivery preset, and element safe-zone margins."""
    findings: List[Finding] = []
    width = float(spec.get("width", 0))
    height = float(spec.get("height", 0))
    aspect = str(expected_aspect or spec.get("aspect", "")).strip()

    raw_preset = preset if preset is not None else spec.get("preset")
    resolved_preset_key: Optional[str] = None
    resolved_preset: Optional[Dict[str, Any]] = None
    if raw_preset is not None and str(raw_preset).strip():
        resolved = resolve_delivery_preset(str(raw_preset))
        if resolved is None:
            findings.append(
                Finding(
                    module="safe_zone",
                    code="SAFE_ZONE_UNKNOWN_PRESET",
                    severity=SEVERITY_ERROR,
                    message=(
                        f"Unknown delivery preset '{raw_preset}'; supported presets are "
                        "youtube (16:9 1920x1080) and shorts/tiktok (9:16 1080x1920)."
                    ),
                    location="frame",
                )
            )
            return CheckReport(
                module="safe_zone",
                findings=findings,
                metrics={
                    "width": width,
                    "height": height,
                    "aspect": aspect,
                    "preset": str(raw_preset).strip(),
                    "elements_checked": 0,
                },
            )
        resolved_preset_key, resolved_preset = resolved
        if not aspect:
            aspect = str(resolved_preset["aspect"])

    if width <= 0 or height <= 0:
        findings.append(
            Finding(
                module="safe_zone",
                code="SAFE_ZONE_INVALID_FRAME",
                severity=SEVERITY_ERROR,
                message=f"Invalid frame dimensions: {width}x{height}. Both must be > 0.",
                location="frame",
            )
        )
        return CheckReport(
            module="safe_zone",
            findings=findings,
            metrics={"width": width, "height": height, "aspect": aspect, "elements_checked": 0},
        )

    if (width.is_integer() and int(width) % 2 != 0) or (height.is_integer() and int(height) % 2 != 0):
        findings.append(
            Finding(
                module="safe_zone",
                code="SAFE_ZONE_ODD_DIMENSION",
                severity=SEVERITY_WARN,
                message=(
                    f"Frame {int(width)}x{int(height)} has an odd dimension; "
                    "H.264/yuv420p encoders require even width and height."
                ),
                location="frame",
            )
        )

    actual_ratio = width / height
    if not aspect:
        if abs(actual_ratio - (16.0 / 9.0)) <= aspect_tol:
            aspect = "16:9"
        elif abs(actual_ratio - (9.0 / 16.0)) <= aspect_tol:
            aspect = "9:16"
        else:
            findings.append(
                Finding(
                    module="safe_zone",
                    code="SAFE_ZONE_UNKNOWN_ASPECT",
                    severity=SEVERITY_ERROR,
                    message=f"Unsupported aspect ratio {actual_ratio:.4f} ({int(width)}x{int(height)}); expected 16:9 or 9:16.",
                    location="frame",
                )
            )
            return CheckReport(
                module="safe_zone",
                findings=findings,
                metrics={"width": int(width), "height": int(height), "actual_ratio": round(actual_ratio, 4)},
            )

    preset_cfg = SAFE_ZONE_PRESETS.get(aspect)
    if preset_cfg is None:
        findings.append(
            Finding(
                module="safe_zone",
                code="SAFE_ZONE_UNKNOWN_ASPECT",
                severity=SEVERITY_ERROR,
                message=f"Unknown aspect preset '{aspect}'; supported presets are 16:9 and 9:16.",
                location="frame",
            )
        )
        return CheckReport(
            module="safe_zone",
            findings=findings,
            metrics={"width": int(width), "height": int(height), "aspect": aspect},
        )

    target_ratio = float(preset_cfg["ratio"])
    if abs(actual_ratio - target_ratio) > aspect_tol:
        findings.append(
            Finding(
                module="safe_zone",
                code="SAFE_ZONE_ASPECT_MISMATCH",
                severity=SEVERITY_ERROR,
                message=(
                    f"Frame {int(width)}x{int(height)} has ratio {actual_ratio:.4f}, "
                    f"which mismatches {aspect} ({target_ratio:.4f})."
                ),
                location="frame",
            )
        )

    if resolved_preset is not None and (
        int(width) != resolved_preset["width"] or int(height) != resolved_preset["height"]
    ):
        findings.append(
            Finding(
                module="safe_zone",
                code="SAFE_ZONE_PRESET_RESOLUTION",
                severity=SEVERITY_WARN,
                message=(
                    f"Frame {int(width)}x{int(height)} does not match {resolved_preset['label']} "
                    f"preset target resolution {resolved_preset['width']}x{resolved_preset['height']}."
                ),
                location="frame",
            )
        )

    if int(width) != preset_cfg["width"] or int(height) != preset_cfg["height"]:
        findings.append(
            Finding(
                module="safe_zone",
                code="SAFE_ZONE_SCALED_PRESET",
                severity=SEVERITY_INFO,
                message=(
                    f"Scaling {aspect} safe-zone preset from "
                    f"{preset_cfg['width']}x{preset_cfg['height']} to {int(width)}x{int(height)}."
                ),
                location="frame",
            )
        )

    scale_x = width / float(preset_cfg["width"])
    scale_y = height / float(preset_cfg["height"])
    preset_boxes: Dict[str, Dict[str, float]] = preset_cfg["boxes"]

    effective_margins: Optional[Dict[str, float]] = None
    explicit_margins = spec.get("margins", spec.get("safe_margin_px"))
    if explicit_margins is not None:
        effective_margins = _parse_margin_spec(explicit_margins, 1.0, 1.0)
    elif resolved_preset is not None:
        effective_margins = _parse_margin_spec(resolved_preset["min_margins"], scale_x, scale_y)

    elements = spec.get("elements", [])
    checked = 0
    min_observed: Optional[Dict[str, float]] = None
    for idx, elem in enumerate(elements):
        checked += 1
        elem_id = str(elem.get("id", f"element_{idx}"))
        role = str(elem.get("role", "title")).lower()
        coords = _normalize_box(elem)
        if coords is None:
            findings.append(
                Finding(
                    module="safe_zone",
                    code="SAFE_ZONE_INVALID_BOX",
                    severity=SEVERITY_ERROR,
                    message=f"Element '{elem_id}' must specify (x, y, w, h) or (x0, y0, x1, y1).",
                    location=elem_id,
                )
            )
            continue

        x0, y0, x1, y1 = coords
        if x1 <= x0 or y1 <= y0:
            findings.append(
                Finding(
                    module="safe_zone",
                    code="SAFE_ZONE_INVALID_BOX",
                    severity=SEVERITY_ERROR,
                    message=f"Element '{elem_id}' has non-positive dimensions ({x0}, {y0}) -> ({x1}, {y1}).",
                    location=elem_id,
                )
            )
            continue

        elem_margins = {
            "left": x0,
            "right": width - x1,
            "top": y0,
            "bottom": height - y1,
        }
        if min_observed is None:
            min_observed = dict(elem_margins)
        else:
            for side in ("left", "right", "top", "bottom"):
                min_observed[side] = min(min_observed[side], elem_margins[side])

        if x0 < 0 or y0 < 0 or x1 > width or y1 > height:
            findings.append(
                Finding(
                    module="safe_zone",
                    code="SAFE_ZONE_FRAME_CLIP",
                    severity=SEVERITY_ERROR,
                    message=(
                        f"Element '{elem_id}' clips outside {int(width)}x{int(height)} frame: "
                        f"box=({x0:.1f}, {y0:.1f}, {x1:.1f}, {y1:.1f})."
                    ),
                    location=elem_id,
                )
            )

        if role not in preset_boxes:
            findings.append(
                Finding(
                    module="safe_zone",
                    code="SAFE_ZONE_UNKNOWN_ROLE",
                    severity=SEVERITY_WARN,
                    message=f"Unknown safe-zone role '{role}' for '{elem_id}'; defaulting to 'title'.",
                    location=elem_id,
                )
            )
            safe_box = _scale_box(preset_boxes["title"], scale_x, scale_y)
        else:
            safe_box = _scale_box(preset_boxes[role], scale_x, scale_y)

        sx0, sy0, sx1, sy1 = safe_box
        if x0 < sx0 - 1e-6 or y0 < sy0 - 1e-6 or x1 > sx1 + 1e-6 or y1 > sy1 + 1e-6:
            findings.append(
                Finding(
                    module="safe_zone",
                    code="SAFE_ZONE_OVERFLOW",
                    severity=SEVERITY_ERROR,
                    message=(
                        f"Element '{elem_id}' ({role}) exceeds safe box "
                        f"({sx0:.1f}, {sy0:.1f}, {sx1:.1f}, {sy1:.1f}) with "
                        f"({x0:.1f}, {y0:.1f}, {x1:.1f}, {y1:.1f})."
                    ),
                    location=elem_id,
                )
            )

        if effective_margins is not None:
            margin_violations = _check_element_margins(elem_id, coords, width, height, effective_margins)
            if margin_violations:
                label = resolved_preset["label"] if resolved_preset is not None else "custom safe margin"
                findings.append(
                    Finding(
                        module="safe_zone",
                        code="SAFE_ZONE_MARGIN_ADVISORY",
                        severity=SEVERITY_WARN,
                        message=(
                            f"Element '{elem_id}' encroaches on {label} margins: "
                            + ", ".join(margin_violations)
                            + "."
                        ),
                        location=elem_id,
                    )
                )

        if "font_px" in elem and elem["font_px"] is not None:
            font_px = float(elem["font_px"])
            scaled_min = min_font_px * min(scale_x, scale_y)
            if font_px < scaled_min:
                findings.append(
                    Finding(
                        module="safe_zone",
                        code="SAFE_ZONE_SMALL_FONT",
                        severity=SEVERITY_WARN,
                        message=(
                            f"Element '{elem_id}' font_px={font_px:.1f} is below recommended "
                            f"minimum {scaled_min:.1f}px for legibility."
                        ),
                        location=elem_id,
                    )
                )

    metrics: Dict[str, Any] = {
        "width": int(width),
        "height": int(height),
        "aspect": aspect,
        "actual_ratio": round(actual_ratio, 4),
        "elements_checked": checked,
    }
    if resolved_preset is not None and resolved_preset_key is not None:
        metrics["preset"] = resolved_preset_key
        metrics["preset_label"] = resolved_preset["label"]
        metrics["target_resolution"] = f"{resolved_preset['width']}x{resolved_preset['height']}"
    if effective_margins is not None:
        metrics["margins_checked"] = True
    if min_observed is not None:
        metrics["min_element_margins"] = {k: round(v, 1) for k, v in min_observed.items()}
    for key in ("fps", "codec", "duration_sec"):
        if key in spec and spec[key] is not None:
            metrics[key] = spec[key]
    return CheckReport(
        module="safe_zone",
        findings=findings,
        metrics=metrics,
    )


# ---------------------------------------------------------------------------
# Module 3: Numerical sanity checker
# ---------------------------------------------------------------------------

def _to_float_value(val: Any) -> float:
    if isinstance(val, bool):
        raise ValueError("Boolean value is not a valid numerical sample.")
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        norm = val.strip().lower()
        if norm in {"nan", "+nan", "-nan"}:
            return float("nan")
        if norm in {"inf", "+inf", "infinity", "+infinity"}:
            return float("inf")
        if norm in {"-inf", "-infinity"}:
            return float("-inf")
        return float(norm)
    return float(val)


def _flatten_numeric(data: Any) -> List[float]:
    if hasattr(data, "tolist"):
        data = data.tolist()
    out: List[float] = []
    if isinstance(data, (list, tuple)):
        for item in data:
            out.extend(_flatten_numeric(item))
    else:
        out.append(_to_float_value(data))
    return out


def _scan_series(
    name: str,
    values: Sequence[float],
    findings: List[Finding],
    bounds: Optional[Mapping[str, Any]] = None,
) -> Tuple[int, int, int]:
    """Return (total, nan_count, inf_count) for a single flattened series."""
    total = len(values)
    if total == 0:
        findings.append(
            Finding(
                module="numerical",
                code="NUM_EMPTY_DATA",
                severity=SEVERITY_ERROR,
                message=f"Series '{name}' is empty.",
                location=name,
            )
        )
        return 0, 0, 0

    nan_indices: List[int] = []
    inf_indices: List[int] = []
    finite_vals: List[float] = []

    for idx, v in enumerate(values):
        if math.isnan(v):
            nan_indices.append(idx)
        elif math.isinf(v):
            inf_indices.append(idx)
        else:
            finite_vals.append(v)

    if nan_indices:
        findings.append(
            Finding(
                module="numerical",
                code="NUM_NAN_DETECTED",
                severity=SEVERITY_ERROR,
                message=f"Series '{name}' contains {len(nan_indices)} NaN value(s) (first at index {nan_indices[0]}).",
                location=name,
            )
        )
    if inf_indices:
        findings.append(
            Finding(
                module="numerical",
                code="NUM_INF_DETECTED",
                severity=SEVERITY_ERROR,
                message=f"Series '{name}' contains {len(inf_indices)} Inf value(s) (first at index {inf_indices[0]}).",
                location=name,
            )
        )

    if bounds and finite_vals:
        lo = bounds.get("min")
        hi = bounds.get("max")
        if lo is not None and min(finite_vals) < float(lo):
            findings.append(
                Finding(
                    module="numerical",
                    code="NUM_OUT_OF_BOUNDS",
                    severity=SEVERITY_ERROR,
                    message=f"Series '{name}' min {min(finite_vals):.6g} < allowed lower bound {float(lo):.6g}.",
                    location=name,
                )
            )
        if hi is not None and max(finite_vals) > float(hi):
            findings.append(
                Finding(
                    module="numerical",
                    code="NUM_OUT_OF_BOUNDS",
                    severity=SEVERITY_ERROR,
                    message=f"Series '{name}' max {max(finite_vals):.6g} > allowed upper bound {float(hi):.6g}.",
                    location=name,
                )
            )

    return total, len(nan_indices), len(inf_indices)


def check_numerical(
    spec: Mapping[str, Any],
    *,
    energy_tol: Optional[float] = None,
) -> CheckReport:
    """Validate finiteness and energy conservation drift of simulation data.

    Supported keys in ``spec``:
    - ``energies``: sequence of total energy values ``E(t)``.
    - ``arrays``: mapping of series name -> list/nested list/ndarray of floats.
    - ``tol`` or ``energy_tol``: relative energy drift tolerance ``|dE/E0| <= tol`` (default ``1e-3``).
    - ``bounds``: optional mapping of series name -> ``{"min": ..., "max": ...}``.
    """
    findings: List[Finding] = []
    tol = float(energy_tol if energy_tol is not None else spec.get("energy_tol", spec.get("tol", 1e-3)))

    total_values = 0
    nan_count = 0
    inf_count = 0

    metrics: Dict[str, Any] = {"energy_tol": tol}
    all_bounds = spec.get("bounds") if isinstance(spec.get("bounds"), Mapping) else {}

    if "energies" in spec:
        try:
            energies = _flatten_numeric(spec["energies"])
        except (TypeError, ValueError) as exc:
            findings.append(
                Finding(
                    module="numerical",
                    code="NUM_INVALID_VALUE",
                    severity=SEVERITY_ERROR,
                    message=f"Failed to parse 'energies': {exc}",
                    location="energies",
                )
            )
            energies = []
        t, n_nan, n_inf = _scan_series("energies", energies, findings, all_bounds.get("energies"))
        total_values += t
        nan_count += n_nan
        inf_count += n_inf

        if energies and n_nan == 0 and n_inf == 0:
            e0 = energies[0]
            if abs(e0) > 0.0:
                drifts = [abs(e - e0) / abs(e0) for e in energies]
                drift_mode = "relative"
            else:
                drifts = [abs(e - e0) for e in energies]
                drift_mode = "absolute"

            max_drift = max(drifts)
            final_drift = drifts[-1]
            rms_drift = math.sqrt(sum(d * d for d in drifts) / len(drifts))

            metrics.update(
                {
                    "energy_drift_mode": drift_mode,
                    "energy_initial": e0,
                    "energy_max_drift": max_drift,
                    "energy_final_drift": final_drift,
                    "energy_rms_drift": rms_drift,
                }
            )
            if max_drift > tol:
                findings.append(
                    Finding(
                        module="numerical",
                        code="NUM_ENERGY_DRIFT",
                        severity=SEVERITY_ERROR,
                        message=(
                            f"Energy {drift_mode} drift {max_drift:.6g} exceeds tolerance "
                            f"{tol:.6g} (final={final_drift:.6g}, E0={e0:.6g})."
                        ),
                        location="energies",
                    )
                )

    arrays = spec.get("arrays", {})
    if isinstance(arrays, Mapping):
        for name, raw_arr in sorted(arrays.items(), key=lambda kv: str(kv[0])):
            try:
                vals = _flatten_numeric(raw_arr)
            except (TypeError, ValueError) as exc:
                findings.append(
                    Finding(
                        module="numerical",
                        code="NUM_INVALID_VALUE",
                        severity=SEVERITY_ERROR,
                        message=f"Failed to parse array '{name}': {exc}",
                        location=str(name),
                    )
                )
                continue
            t, n_nan, n_inf = _scan_series(str(name), vals, findings, all_bounds.get(name))
            total_values += t
            nan_count += n_nan
            inf_count += n_inf

    if total_values == 0 and not findings:
        findings.append(
            Finding(
                module="numerical",
                code="NUM_EMPTY_DATA",
                severity=SEVERITY_ERROR,
                message="No 'energies' or 'arrays' data provided for numerical check.",
                location="numerical",
            )
        )

    finite_count = total_values - nan_count - inf_count
    finite_ratio = (finite_count / total_values) if total_values > 0 else 0.0
    metrics.update(
        {
            "total_values": total_values,
            "finite_count": finite_count,
            "nan_count": nan_count,
            "inf_count": inf_count,
            "finite_ratio": round(finite_ratio, 6),
        }
    )

    return CheckReport(module="numerical", findings=findings, metrics=metrics)


# ---------------------------------------------------------------------------
# Module 4: Audio loudness & clipping validator
# ---------------------------------------------------------------------------

def _linear_to_dbfs(value: float) -> Optional[float]:
    if value <= 0.0:
        return None
    return 20.0 * math.log10(value)


def _decode_pcm_frames(raw: bytes, sampwidth: int) -> List[float]:
    """Decode unsigned 8-bit or signed 16/24/32-bit PCM bytes to [-1.0, 1.0]."""
    if sampwidth == 1:
        return [(b - 128) / 128.0 for b in raw]
    if sampwidth == 2:
        count = len(raw) // 2
        ints = struct.unpack(f"<{count}h", raw)
        return [v / 32768.0 for v in ints]
    if sampwidth == 3:
        out: List[float] = []
        for i in range(0, len(raw), 3):
            b0, b1, b2 = raw[i], raw[i + 1], raw[i + 2]
            val = b0 | (b1 << 8) | (b2 << 16)
            if val & 0x800000:
                val -= 0x1000000
            out.append(val / 8388608.0)
        return out
    if sampwidth == 4:
        count = len(raw) // 4
        ints = struct.unpack(f"<{count}i", raw)
        return [v / 2147483648.0 for v in ints]
    raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes.")


def _evaluate_audio_metrics(
    *,
    sample_rate: int,
    channels: int,
    num_samples: int,
    peak_dbfs: Optional[float],
    rms_dbfs: Optional[float],
    clip_count: int,
    target_sample_rate: int,
    target_peak_dbfs: float,
    peak_tol_db: float,
    location: str,
) -> CheckReport:
    findings: List[Finding] = []
    duration_sec = (num_samples / (sample_rate * channels)) if (sample_rate > 0 and channels > 0) else 0.0
    crest_db = (peak_dbfs - rms_dbfs) if (peak_dbfs is not None and rms_dbfs is not None) else None

    if sample_rate != target_sample_rate:
        findings.append(
            Finding(
                module="audio",
                code="AUDIO_SAMPLE_RATE",
                severity=SEVERITY_ERROR,
                message=f"Sample rate {sample_rate} Hz != required {target_sample_rate} Hz.",
                location=location,
            )
        )

    if peak_dbfs is None or rms_dbfs is None:
        findings.append(
            Finding(
                module="audio",
                code="AUDIO_SILENT",
                severity=SEVERITY_ERROR,
                message="Audio signal is completely silent (RMS/peak at -inf dBFS).",
                location=location,
            )
        )
    else:
        lo = target_peak_dbfs - peak_tol_db
        hi = target_peak_dbfs + peak_tol_db
        if peak_dbfs >= 0.0:
            findings.append(
                Finding(
                    module="audio",
                    code="AUDIO_PEAK_HIGH",
                    severity=SEVERITY_ERROR,
                    message=f"Peak level {peak_dbfs:.2f} dBFS hits or exceeds 0.00 dBFS ceiling.",
                    location=location,
                )
            )
        elif peak_dbfs > hi:
            findings.append(
                Finding(
                    module="audio",
                    code="AUDIO_PEAK_HIGH",
                    severity=SEVERITY_WARN,
                    message=(
                        f"Peak level {peak_dbfs:.2f} dBFS exceeds target window "
                        f"[{lo:.1f}, {hi:.1f}] dBFS (target {target_peak_dbfs:.1f} dBFS)."
                    ),
                    location=location,
                )
            )
        elif peak_dbfs < lo:
            findings.append(
                Finding(
                    module="audio",
                    code="AUDIO_PEAK_LOW",
                    severity=SEVERITY_WARN,
                    message=(
                        f"Peak level {peak_dbfs:.2f} dBFS is below target window "
                        f"[{lo:.1f}, {hi:.1f}] dBFS (target {target_peak_dbfs:.1f} dBFS)."
                    ),
                    location=location,
                )
            )

    if clip_count > 0:
        findings.append(
            Finding(
                module="audio",
                code="AUDIO_CLIPPING",
                severity=SEVERITY_ERROR,
                message=f"Detected {clip_count} clipped sample(s) at or above 0 dBFS.",
                location=location,
            )
        )

    metrics: Dict[str, Any] = {
        "sample_rate": sample_rate,
        "channels": channels,
        "num_samples": num_samples,
        "duration_sec": round(duration_sec, 4),
        "peak_dbfs": round(peak_dbfs, 3) if peak_dbfs is not None else None,
        "rms_dbfs": round(rms_dbfs, 3) if rms_dbfs is not None else None,
        "crest_factor_db": round(crest_db, 3) if crest_db is not None else None,
        "clip_count": clip_count,
        "target_sample_rate": target_sample_rate,
        "target_peak_dbfs": target_peak_dbfs,
        "peak_tol_db": peak_tol_db,
    }
    return CheckReport(module="audio", findings=findings, metrics=metrics)


def check_audio_samples(
    samples: Any,
    sample_rate: int,
    *,
    channels: int = 1,
    target_sample_rate: int = 48000,
    target_peak_dbfs: float = -6.0,
    peak_tol_db: float = 3.0,
    clip_threshold: float = 0.9999,
    location: str = "samples",
) -> CheckReport:
    """Validate normalized float audio samples in ``[-1.0, 1.0]``."""
    flat = _flatten_numeric(samples)
    if not flat:
        return CheckReport(
            module="audio",
            findings=[
                Finding(
                    module="audio",
                    code="AUDIO_EMPTY",
                    severity=SEVERITY_ERROR,
                    message="Audio sample buffer is empty.",
                    location=location,
                )
            ],
            metrics={"sample_rate": sample_rate, "channels": channels, "num_samples": 0},
        )

    # Guard against non-finite samples before RMS/peak math.
    non_finite = sum(1 for v in flat if not math.isfinite(v))
    if non_finite:
        return CheckReport(
            module="audio",
            findings=[
                Finding(
                    module="audio",
                    code="AUDIO_NON_FINITE",
                    severity=SEVERITY_ERROR,
                    message=f"Audio sample buffer contains {non_finite} NaN/Inf sample(s).",
                    location=location,
                )
            ],
            metrics={"sample_rate": sample_rate, "channels": channels, "num_samples": len(flat), "non_finite": non_finite},
        )

    abs_vals = [abs(v) for v in flat]
    peak = max(abs_vals)
    rms = math.sqrt(sum(v * v for v in flat) / len(flat))
    clip_count = sum(1 for a in abs_vals if a >= clip_threshold)

    return _evaluate_audio_metrics(
        sample_rate=int(sample_rate),
        channels=int(channels),
        num_samples=len(flat),
        peak_dbfs=_linear_to_dbfs(peak),
        rms_dbfs=_linear_to_dbfs(rms),
        clip_count=clip_count,
        target_sample_rate=target_sample_rate,
        target_peak_dbfs=target_peak_dbfs,
        peak_tol_db=peak_tol_db,
        location=location,
    )


def check_audio_wav(
    path: Union[str, Path],
    *,
    target_sample_rate: int = 48000,
    target_peak_dbfs: float = -6.0,
    peak_tol_db: float = 3.0,
    clip_threshold: float = 0.9999,
) -> CheckReport:
    """Validate a PCM WAV file using the Python standard library only."""
    wav_path = Path(path)
    with wave.open(str(wav_path), "rb") as wf:
        sample_rate = wf.getframerate()
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)

    samples = _decode_pcm_frames(raw, sampwidth)
    # 16-bit full-scale positive sample is 32767/32768 ~= 0.9999695.
    effective_clip = min(clip_threshold, (32767.0 / 32768.0)) if sampwidth == 2 else clip_threshold
    report = check_audio_samples(
        samples,
        sample_rate,
        channels=channels,
        target_sample_rate=target_sample_rate,
        target_peak_dbfs=target_peak_dbfs,
        peak_tol_db=peak_tol_db,
        clip_threshold=effective_clip,
        location=str(wav_path),
    )
    report.metrics["sample_width_bytes"] = sampwidth
    return report


def check_audio_spec(
    spec: Mapping[str, Any],
    *,
    base_dir: Optional[Path] = None,
    target_sample_rate: int = 48000,
    target_peak_dbfs: float = -6.0,
    peak_tol_db: float = 3.0,
) -> CheckReport:
    """Validate an audio manifest dict referencing a WAV file, samples, or stats."""
    sr_target = int(spec.get("target_sample_rate", target_sample_rate))
    peak_target = float(spec.get("target_peak_dbfs", target_peak_dbfs))
    tol_db = float(spec.get("peak_tol_db", peak_tol_db))

    if "path" in spec:
        wav_path = Path(str(spec["path"]))
        if base_dir is not None and not wav_path.is_absolute():
            wav_path = base_dir / wav_path
        return check_audio_wav(
            wav_path,
            target_sample_rate=sr_target,
            target_peak_dbfs=peak_target,
            peak_tol_db=tol_db,
        )

    if "samples" in spec:
        return check_audio_samples(
            spec["samples"],
            int(spec.get("sample_rate", sr_target)),
            channels=int(spec.get("channels", 1)),
            target_sample_rate=sr_target,
            target_peak_dbfs=peak_target,
            peak_tol_db=tol_db,
            location=str(spec.get("id", "audio")),
        )

    peak_dbfs = float(spec["peak_dbfs"]) if spec.get("peak_dbfs") is not None else None
    rms_dbfs = float(spec["rms_dbfs"]) if spec.get("rms_dbfs") is not None else None
    audio_report = _evaluate_audio_metrics(
        sample_rate=int(spec.get("sample_rate", 0)),
        channels=int(spec.get("channels", 1)),
        num_samples=int(spec.get("num_samples", 0)),
        peak_dbfs=peak_dbfs,
        rms_dbfs=rms_dbfs,
        clip_count=int(spec.get("clip_count", 0)),
        target_sample_rate=sr_target,
        target_peak_dbfs=peak_target,
        peak_tol_db=tol_db,
        location=str(spec.get("id", "audio")),
    )
    if spec.get("codec") is not None:
        audio_report.metrics["codec"] = spec["codec"]
    return audio_report


# ---------------------------------------------------------------------------
# Module 5: Unicode / font glyph coverage checker
# ---------------------------------------------------------------------------

# Numeric Unicode ranges (no raw CJK literals in source code).
CJK_RANGES: Tuple[Tuple[int, int, str], ...] = (
    (0x3000, 0x303F, "CJK Symbols and Punctuation"),
    (0x3040, 0x309F, "Hiragana"),
    (0x30A0, 0x30FF, "Katakana"),
    (0x3400, 0x4DBF, "CJK Unified Ideographs Extension A"),
    (0x4E00, 0x9FFF, "CJK Unified Ideographs"),
    (0xAC00, 0xD7AF, "Hangul Syllables"),
    (0xF900, 0xFAFF, "CJK Compatibility Ideographs"),
    (0xFF00, 0xFFEF, "Halfwidth and Fullwidth Forms"),
)

# Common STEM/math Unicode ranges allowed when allow_math_unicode=True.
MATH_UNICODE_RANGES: Tuple[Tuple[int, int], ...] = (
    (0x00A0, 0x00FF),  # Latin-1 Supplement (degree, mu, plus-minus, multiply, divide)
    (0x0370, 0x03FF),  # Greek and Coptic
    (0x2010, 0x2027),  # General punctuation dashes/bullets
    (0x2070, 0x209F),  # Superscripts and Subscripts
    (0x2190, 0x21FF),  # Arrows
    (0x2200, 0x22FF),  # Mathematical Operators
)


def _cjk_range_name(cp: int) -> Optional[str]:
    for start, end, label in CJK_RANGES:
        if start <= cp <= end:
            return label
    return None


def _is_math_unicode(cp: int) -> bool:
    return any(start <= cp <= end for start, end in MATH_UNICODE_RANGES)


def _load_font_cmap(font_path: Path, font_number: int = 0) -> Optional[set]:
    """Load Unicode code points covered by TTF/OTF/TTC via fontTools if installed."""
    try:
        from fontTools.ttLib import TTCollection, TTFont
    except ImportError:
        return None

    suffix = font_path.suffix.lower()
    if suffix == ".ttc":
        ttc = TTCollection(str(font_path))
        font = ttc.fonts[font_number]
        try:
            cmap = font.getBestCmap() or {}
            return set(cmap.keys())
        finally:
            for item in ttc.fonts:
                item.close()
    else:
        with TTFont(str(font_path)) as font:
            cmap = font.getBestCmap() or {}
            return set(cmap.keys())


def check_glyph_coverage(
    text: str,
    *,
    font_path: Optional[Union[str, Path]] = None,
    font_number: int = 0,
    ascii_only: bool = False,
    allow_math_unicode: bool = True,
    source_name: str = "<text>",
) -> CheckReport:
    """Check Unicode character/glyph coverage against a font or ASCII/BMP rules."""
    findings: List[Finding] = []
    unique_chars: List[str] = []
    seen = set()
    for ch in text:
        if ch in {"\n", "\r", "\t", " "}:
            continue
        if ch not in seen:
            seen.add(ch)
            unique_chars.append(ch)

    cjk_cps: List[str] = []
    non_ascii_cps: List[str] = []
    replacement_cps = 0
    control_cps: List[str] = []
    missing_cps: List[str] = []
    font_backend = "stdlib"

    font_cmap: Optional[set] = None
    if font_path is not None:
        fp = Path(font_path)
        loaded = _load_font_cmap(fp, font_number=font_number)
        if loaded is None:
            findings.append(
                Finding(
                    module="glyphs",
                    code="GLYPH_FONTTOOLS_MISSING",
                    severity=SEVERITY_WARN,
                    message=(
                        f"fontTools is not installed; cannot inspect '{fp}'. "
                        "Install optional extra 'stem-animation-qa-cli[font]' or falling back to stdlib range checks."
                    ),
                    location=source_name,
                )
            )
        else:
            font_cmap = loaded
            font_backend = "fonttools"

    for ch in unique_chars:
        cp = ord(ch)
        tag = f"U+{cp:04X}"
        if cp == 0xFFFD:
            replacement_cps += 1
            continue
        if cp < 0x20 or cp == 0x7F:
            control_cps.append(tag)
            continue

        if font_cmap is not None:
            if cp not in font_cmap:
                missing_cps.append(tag)
                if _cjk_range_name(cp) is not None:
                    cjk_cps.append(tag)
        else:
            cjk_label = _cjk_range_name(cp)
            if cjk_label is not None:
                cjk_cps.append(tag)
                non_ascii_cps.append(tag)
            elif cp > 0x7F:
                if ascii_only or not (allow_math_unicode and _is_math_unicode(cp)):
                    non_ascii_cps.append(tag)

    if replacement_cps > 0:
        findings.append(
            Finding(
                module="glyphs",
                code="GLYPH_REPLACEMENT_CHAR",
                severity=SEVERITY_ERROR,
                message=f"Found {replacement_cps} Unicode replacement character(s) (U+FFFD).",
                location=source_name,
            )
        )

    if control_cps:
        findings.append(
            Finding(
                module="glyphs",
                code="GLYPH_CONTROL_CHAR",
                severity=SEVERITY_WARN,
                message=f"Found control character code point(s): {', '.join(control_cps[:8])}.",
                location=source_name,
            )
        )

    if font_cmap is not None and missing_cps:
        sample = ", ".join(missing_cps[:12])
        suffix = f" (+{len(missing_cps) - 12} more)" if len(missing_cps) > 12 else ""
        findings.append(
            Finding(
                module="glyphs",
                code="GLYPH_MISSING_IN_FONT",
                severity=SEVERITY_ERROR,
                message=f"Font '{font_path}' is missing {len(missing_cps)} glyph(s): {sample}{suffix}.",
                location=source_name,
            )
        )
    elif font_cmap is None:
        if cjk_cps:
            sample = ", ".join(cjk_cps[:12])
            suffix = f" (+{len(cjk_cps) - 12} more)" if len(cjk_cps) > 12 else ""
            findings.append(
                Finding(
                    module="glyphs",
                    code="GLYPH_CJK_UNSUPPORTED",
                    severity=SEVERITY_ERROR,
                    message=(
                        f"Detected {len(cjk_cps)} CJK/fullwidth code point(s) without a CJK font "
                        f"declaration: {sample}{suffix}."
                    ),
                    location=source_name,
                )
            )
        other_non_ascii = [cp for cp in non_ascii_cps if cp not in cjk_cps]
        if other_non_ascii:
            sample = ", ".join(other_non_ascii[:12])
            suffix = f" (+{len(other_non_ascii) - 12} more)" if len(other_non_ascii) > 12 else ""
            findings.append(
                Finding(
                    module="glyphs",
                    code="GLYPH_NON_ASCII",
                    severity=SEVERITY_ERROR if ascii_only else SEVERITY_WARN,
                    message=f"Detected {len(other_non_ascii)} non-ASCII code point(s): {sample}{suffix}.",
                    location=source_name,
                )
            )

    missing_count = len(missing_cps) if font_cmap is not None else len(cjk_cps) + (
        len([cp for cp in non_ascii_cps if cp not in cjk_cps]) if ascii_only else 0
    )

    return CheckReport(
        module="glyphs",
        findings=findings,
        metrics={
            "source": source_name,
            "font_backend": font_backend,
            "font_path": str(font_path) if font_path else None,
            "ascii_only": ascii_only,
            "checked_chars": len(text),
            "unique_chars": len(unique_chars),
            "missing_count": missing_count,
            "missing_codepoints": (missing_cps if font_cmap is not None else cjk_cps)[:20],
            "cjk_count": len(cjk_cps),
            "non_ascii_count": len(non_ascii_cps),
        },
    )


def check_glyph_file(
    path: Union[str, Path],
    *,
    font_path: Optional[Union[str, Path]] = None,
    font_number: int = 0,
    ascii_only: bool = False,
    allow_math_unicode: bool = True,
) -> CheckReport:
    """Read a UTF-8 text/script file and run :func:`check_glyph_coverage`."""
    file_path = Path(path)
    content = file_path.read_text(encoding="utf-8")
    return check_glyph_coverage(
        content,
        font_path=font_path,
        font_number=font_number,
        ascii_only=ascii_only,
        allow_math_unicode=allow_math_unicode,
        source_name=str(file_path),
    )


# ---------------------------------------------------------------------------
# Manifest runner (runs all configured modules)
# ---------------------------------------------------------------------------

def check_manifest(
    manifest_path: Union[str, Path],
    *,
    preset: Optional[str] = None,
    include_advisories: bool = False,
) -> QAReport:
    """Load a JSON render manifest and execute every declared QA module."""
    path = Path(manifest_path)
    base_dir = path.parent
    data = json.loads(path.read_text(encoding="utf-8"))
    metadata: Dict[str, Any] = {}
    if isinstance(data.get("name"), str) and data["name"].strip():
        metadata["name"] = data["name"].strip()
    video_spec = data.get("video")
    if isinstance(video_spec, Mapping):
        for key in ("width", "height", "aspect", "fps", "codec", "duration_sec"):
            if video_spec.get(key) is not None:
                metadata[key] = video_spec[key]
    for key in ("fps", "codec", "duration_sec"):
        if key not in metadata and data.get(key) is not None:
            metadata[key] = data[key]
    safe_zone_raw = data.get("safe_zone") if isinstance(data.get("safe_zone"), Mapping) else {}
    effective_preset: Optional[str] = preset
    if effective_preset is None:
        raw_manifest_preset = (
            (video_spec.get("preset") if isinstance(video_spec, Mapping) else None)
            or safe_zone_raw.get("preset")
            or data.get("preset")
        )
        if raw_manifest_preset is not None and str(raw_manifest_preset).strip():
            effective_preset = str(raw_manifest_preset).strip()
    if effective_preset is not None:
        metadata["preset"] = effective_preset
    report = QAReport(target=str(path), metadata=metadata)

    # 1. LaTeX / mathtext
    latex_spec = data.get("latex")
    if isinstance(latex_spec, Mapping):
        if "snippets" in latex_spec:
            combined = "\n".join(str(s) for s in latex_spec["snippets"])
            report.checks.append(
                check_latex_source(combined, source_name=f"{path}#latex.snippets", mode="mathtext")
            )
        for rel in latex_spec.get("files", []):
            fp = Path(str(rel))
            if not fp.is_absolute():
                fp = base_dir / fp
            report.checks.append(check_latex_file(fp))

    # 2. Safe zones
    safe_zone_spec = data.get("safe_zone")
    if isinstance(safe_zone_spec, Mapping):
        report.checks.append(check_safe_zones(safe_zone_spec, preset=effective_preset))

    # 3. Numerical sanity
    numerical_spec = data.get("numerical")
    if isinstance(numerical_spec, Mapping):
        report.checks.append(check_numerical(numerical_spec))

    # 4. Audio loudness & clipping
    audio_spec = data.get("audio")
    if isinstance(audio_spec, Mapping):
        report.checks.append(check_audio_spec(audio_spec, base_dir=base_dir))

    # 5. Unicode / font glyph coverage
    glyph_spec = data.get("glyphs")
    if isinstance(glyph_spec, Mapping):
        font_path: Optional[Path] = None
        if glyph_spec.get("font_path"):
            fp = Path(str(glyph_spec["font_path"]))
            font_path = fp if fp.is_absolute() else base_dir / fp
        ascii_only = bool(glyph_spec.get("ascii_only", False))
        allow_math = bool(glyph_spec.get("allow_math_unicode", True))
        font_number = int(glyph_spec.get("font_number", 0))
        if "text" in glyph_spec:
            report.checks.append(
                check_glyph_coverage(
                    str(glyph_spec["text"]),
                    font_path=font_path,
                    font_number=font_number,
                    ascii_only=ascii_only,
                    allow_math_unicode=allow_math,
                    source_name=f"{path}#glyphs.text",
                )
            )
        for rel in glyph_spec.get("files", []):
            fp = Path(str(rel))
            if not fp.is_absolute():
                fp = base_dir / fp
            report.checks.append(
                check_glyph_file(
                    fp,
                    font_path=font_path,
                    font_number=font_number,
                    ascii_only=ascii_only,
                    allow_math_unicode=allow_math,
                )
            )

    # 6. Optional production QA advisories (opt-in via flag, preset, or manifest key)
    if include_advisories or effective_preset is not None or data.get("production_qa") is True:
        report.checks.append(check_production_advisories(data, preset=effective_preset))

    return report


_STANDARD_FPS_VALUES: Tuple[float, ...] = (
    23.976,
    24.0,
    25.0,
    29.97,
    30.0,
    50.0,
    59.94,
    60.0,
    120.0,
)
_COMMON_SAMPLE_RATES = frozenset({44100, 48000, 96000})
_KNOWN_AUDIO_CODECS = frozenset(
    {"aac", "opus", "pcm", "pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "flac", "wav", "mp3"}
)


def _as_finite_float(val: Any) -> Optional[float]:
    if isinstance(val, bool) or val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def check_production_advisories(
    manifest: Mapping[str, Any],
    *,
    preset: Optional[str] = None,
) -> CheckReport:
    """Run additive production QA advisories for presets, FPS, duration, safe margins, and audio streams."""
    findings: List[Finding] = []
    video_spec = manifest.get("video") if isinstance(manifest.get("video"), Mapping) else {}
    safe_spec = manifest.get("safe_zone") if isinstance(manifest.get("safe_zone"), Mapping) else {}
    audio_spec = manifest.get("audio") if isinstance(manifest.get("audio"), Mapping) else None

    raw_preset = (
        preset
        if preset is not None
        else video_spec.get("preset") or safe_spec.get("preset") or manifest.get("preset")
    )
    resolved_preset_key: Optional[str] = None
    resolved_preset: Optional[Dict[str, Any]] = None
    if raw_preset is not None and str(raw_preset).strip():
        resolved = resolve_delivery_preset(str(raw_preset))
        if resolved is None:
            findings.append(
                Finding(
                    module="production",
                    code="PROD_UNKNOWN_PRESET",
                    severity=SEVERITY_ERROR,
                    message=(
                        f"Unknown delivery preset '{raw_preset}'; supported presets are "
                        "youtube (16:9 1920x1080) and shorts/tiktok (9:16 1080x1920)."
                    ),
                    location="video",
                )
            )
        else:
            resolved_preset_key, resolved_preset = resolved

    # Frame dimensions & delivery preset check
    raw_w = safe_spec.get("width", video_spec.get("width", manifest.get("width")))
    raw_h = safe_spec.get("height", video_spec.get("height", manifest.get("height")))
    width_val = _as_finite_float(raw_w)
    height_val = _as_finite_float(raw_h)
    valid_frame = False
    if raw_w is not None or raw_h is not None:
        if width_val is None or height_val is None or width_val <= 0 or height_val <= 0:
            findings.append(
                Finding(
                    module="production",
                    code="PROD_RESOLUTION_INVALID",
                    severity=SEVERITY_ERROR,
                    message=f"Invalid video dimensions: width={raw_w!r}, height={raw_h!r}. Both must be > 0.",
                    location="video",
                )
            )
        else:
            valid_frame = True
            if (width_val.is_integer() and int(width_val) % 2 != 0) or (
                height_val.is_integer() and int(height_val) % 2 != 0
            ):
                findings.append(
                    Finding(
                        module="production",
                        code="PROD_ODD_DIMENSION",
                        severity=SEVERITY_WARN,
                        message=(
                            f"Frame {int(width_val)}x{int(height_val)} has an odd dimension; "
                            "even width and height are required for yuv420p/H.264 compatibility."
                        ),
                        location="video",
                    )
                )
            if resolved_preset is not None:
                actual_ratio = width_val / height_val
                target_w = float(resolved_preset["width"])
                target_h = float(resolved_preset["height"])
                target_ratio = target_w / target_h
                if abs(actual_ratio - target_ratio) > 0.01:
                    findings.append(
                        Finding(
                            module="production",
                            code="PROD_PRESET_ASPECT_MISMATCH",
                            severity=SEVERITY_ERROR,
                            message=(
                                f"Frame {int(width_val)}x{int(height_val)} (ratio {actual_ratio:.4f}) "
                                f"mismatches {resolved_preset['label']} aspect {resolved_preset['aspect']} "
                                f"({target_ratio:.4f})."
                            ),
                            location="video",
                        )
                    )
                if int(width_val) != int(target_w) or int(height_val) != int(target_h):
                    findings.append(
                        Finding(
                            module="production",
                            code="PROD_PRESET_RESOLUTION_MISMATCH",
                            severity=SEVERITY_WARN,
                            message=(
                                f"Frame {int(width_val)}x{int(height_val)} differs from "
                                f"{resolved_preset['label']} preset target {int(target_w)}x{int(target_h)}."
                            ),
                            location="video",
                        )
                    )

    # FPS advisories
    raw_fps = video_spec.get("fps", manifest.get("fps", safe_spec.get("fps")))
    fps_val: Optional[float] = None
    if raw_fps is not None:
        fps_val = _as_finite_float(raw_fps)
        if fps_val is None or fps_val <= 0:
            findings.append(
                Finding(
                    module="production",
                    code="PROD_FPS_INVALID",
                    severity=SEVERITY_ERROR,
                    message=f"Invalid FPS value {raw_fps!r}; must be a finite number > 0.",
                    location="video",
                )
            )
            fps_val = None
        else:
            if fps_val < 24.0 - 0.05:
                findings.append(
                    Finding(
                        module="production",
                        code="PROD_FPS_LOW",
                        severity=SEVERITY_WARN,
                        message=f"FPS {fps_val:g} is below recommended minimum 24 fps for smooth STEM motion.",
                        location="video",
                    )
                )
            elif fps_val > 120.0 + 0.05:
                findings.append(
                    Finding(
                        module="production",
                        code="PROD_FPS_HIGH",
                        severity=SEVERITY_WARN,
                        message=f"FPS {fps_val:g} exceeds typical delivery maximum of 120 fps.",
                        location="video",
                    )
                )
            std_fps = resolved_preset["standard_fps"] if resolved_preset is not None else _STANDARD_FPS_VALUES
            if not any(abs(fps_val - std) <= 0.05 for std in std_fps):
                findings.append(
                    Finding(
                        module="production",
                        code="PROD_FPS_NONSTANDARD",
                        severity=SEVERITY_WARN,
                        message=(
                            f"FPS {fps_val:g} is non-standard; prefer "
                            "24, 25, 30, 50, or 60 fps for platform transcoding."
                        ),
                        location="video",
                    )
                )
            if resolved_preset is not None and fps_val > float(resolved_preset["max_fps"]) + 0.05:
                findings.append(
                    Finding(
                        module="production",
                        code="PROD_FPS_ABOVE_PRESET",
                        severity=SEVERITY_WARN,
                        message=(
                            f"FPS {fps_val:g} exceeds {resolved_preset['label']} recommended max "
                            f"{float(resolved_preset['max_fps']):g} fps."
                        ),
                        location="video",
                    )
                )

    # Duration advisories (video & audio sync)
    raw_vid_dur = video_spec.get("duration_sec", manifest.get("duration_sec", safe_spec.get("duration_sec")))
    vid_dur: Optional[float] = None
    if raw_vid_dur is not None:
        vid_dur = _as_finite_float(raw_vid_dur)
        if vid_dur is None or vid_dur <= 0:
            findings.append(
                Finding(
                    module="production",
                    code="PROD_DURATION_INVALID",
                    severity=SEVERITY_ERROR,
                    message=f"Invalid duration_sec value {raw_vid_dur!r}; must be a finite number > 0.",
                    location="video",
                )
            )
            vid_dur = None

    audio_dur: Optional[float] = None
    audio_sr: Optional[int] = None
    audio_ch: Optional[int] = None
    if audio_spec is None:
        findings.append(
            Finding(
                module="production",
                code="PROD_AUDIO_MISSING",
                severity=SEVERITY_INFO,
                message="No 'audio' stream declared in manifest (silent animation assumed).",
                location="audio",
            )
        )
    else:
        raw_sr = audio_spec.get("sample_rate")
        if raw_sr is not None or ("path" not in audio_spec and "samples" not in audio_spec):
            sr_float = _as_finite_float(raw_sr)
            if sr_float is None or not sr_float.is_integer() or int(sr_float) <= 0:
                findings.append(
                    Finding(
                        module="production",
                        code="PROD_AUDIO_STREAM_INVALID",
                        severity=SEVERITY_ERROR,
                        message=f"Invalid audio sample_rate {raw_sr!r}; must be a positive integer.",
                        location="audio",
                    )
                )
            else:
                audio_sr = int(sr_float)
                if resolved_preset is not None:
                    rec_sr = int(resolved_preset["recommended_sample_rate"])
                    if audio_sr != rec_sr:
                        findings.append(
                            Finding(
                                module="production",
                                code="PROD_AUDIO_SAMPLE_RATE_ADVISORY",
                                severity=SEVERITY_WARN,
                                message=(
                                    f"Audio sample rate {audio_sr} Hz differs from "
                                    f"{resolved_preset['label']} recommended {rec_sr} Hz."
                                ),
                                location="audio",
                            )
                        )
                elif audio_sr not in _COMMON_SAMPLE_RATES:
                    findings.append(
                        Finding(
                            module="production",
                            code="PROD_AUDIO_SAMPLE_RATE_ADVISORY",
                            severity=SEVERITY_WARN,
                            message=(
                                f"Audio sample rate {audio_sr} Hz is unusual; "
                                "prefer 44100, 48000, or 96000 Hz."
                            ),
                            location="audio",
                        )
                    )

        raw_ch = audio_spec.get("channels")
        if raw_ch is not None:
            ch_float = _as_finite_float(raw_ch)
            if ch_float is None or not ch_float.is_integer() or int(ch_float) <= 0:
                findings.append(
                    Finding(
                        module="production",
                        code="PROD_AUDIO_CHANNELS_INVALID",
                        severity=SEVERITY_ERROR,
                        message=f"Invalid audio channels count {raw_ch!r}; must be a positive integer.",
                        location="audio",
                    )
                )
            else:
                audio_ch = int(ch_float)
                rec_channels = (
                    tuple(resolved_preset["recommended_channels"])
                    if resolved_preset is not None
                    else (1, 2)
                )
                if audio_ch not in rec_channels:
                    findings.append(
                        Finding(
                            module="production",
                            code="PROD_AUDIO_CHANNELS_ADVISORY",
                            severity=SEVERITY_WARN,
                            message=(
                                f"Audio has {audio_ch} channel(s); typical delivery expects mono (1) or stereo (2)."
                            ),
                            location="audio",
                        )
                    )

        raw_clip = audio_spec.get("clip_count")
        if raw_clip is not None:
            clip_float = _as_finite_float(raw_clip)
            if clip_float is None or not clip_float.is_integer() or int(clip_float) < 0:
                findings.append(
                    Finding(
                        module="production",
                        code="PROD_AUDIO_STREAM_INVALID",
                        severity=SEVERITY_ERROR,
                        message=f"Invalid audio clip_count {raw_clip!r}; must be a non-negative integer.",
                        location="audio",
                    )
                )

        peak_val = _as_finite_float(audio_spec.get("peak_dbfs"))
        rms_val = _as_finite_float(audio_spec.get("rms_dbfs"))
        if peak_val is not None and rms_val is not None and rms_val > peak_val + 1e-6:
            findings.append(
                Finding(
                    module="production",
                    code="PROD_AUDIO_LEVEL_INCONSISTENT",
                    severity=SEVERITY_ERROR,
                    message=(
                        f"Audio rms_dbfs ({rms_val:.2f} dBFS) cannot exceed peak_dbfs ({peak_val:.2f} dBFS)."
                    ),
                    location="audio",
                )
            )

        raw_br = audio_spec.get("bitrate_kbps")
        if raw_br is not None:
            br_val = _as_finite_float(raw_br)
            if br_val is None or br_val <= 0:
                findings.append(
                    Finding(
                        module="production",
                        code="PROD_AUDIO_STREAM_INVALID",
                        severity=SEVERITY_ERROR,
                        message=f"Invalid audio bitrate_kbps {raw_br!r}; must be > 0.",
                        location="audio",
                    )
                )
            elif br_val < 96.0:
                findings.append(
                    Finding(
                        module="production",
                        code="PROD_AUDIO_LOW_BITRATE",
                        severity=SEVERITY_WARN,
                        message=f"Audio bitrate {br_val:g} kbps is below recommended minimum 96 kbps.",
                        location="audio",
                    )
                )

        raw_acodec = audio_spec.get("codec")
        if raw_acodec is not None and str(raw_acodec).strip():
            norm_acodec = str(raw_acodec).strip().lower()
            if norm_acodec not in _KNOWN_AUDIO_CODECS:
                findings.append(
                    Finding(
                        module="production",
                        code="PROD_AUDIO_CODEC_ADVISORY",
                        severity=SEVERITY_WARN,
                        message=(
                            f"Audio codec '{raw_acodec}' is not in common delivery codecs "
                            "(aac, opus, pcm, flac, wav, mp3)."
                        ),
                        location="audio",
                    )
                )

        raw_nsamp = audio_spec.get("num_samples")
        if "path" not in audio_spec and "samples" not in audio_spec and raw_nsamp is not None:
            ns_float = _as_finite_float(raw_nsamp)
            if ns_float is not None and ns_float <= 0:
                findings.append(
                    Finding(
                        module="production",
                        code="PROD_AUDIO_EMPTY_STREAM",
                        severity=SEVERITY_WARN,
                        message="Audio stream declares 0 samples (empty audio track).",
                        location="audio",
                    )
                )

        explicit_adur = _as_finite_float(audio_spec.get("duration_sec"))
        if explicit_adur is not None and explicit_adur > 0:
            audio_dur = explicit_adur
        elif audio_sr is not None and audio_sr > 0 and raw_nsamp is not None:
            ns_float = _as_finite_float(raw_nsamp)
            ch_for_dur = audio_ch if (audio_ch is not None and audio_ch > 0) else 1
            if ns_float is not None and ns_float > 0:
                audio_dur = ns_float / float(audio_sr * ch_for_dur)

    effective_dur = vid_dur if vid_dur is not None else audio_dur
    if effective_dur is not None:
        if effective_dur < 1.0:
            findings.append(
                Finding(
                    module="production",
                    code="PROD_DURATION_SHORT",
                    severity=SEVERITY_WARN,
                    message=f"Duration {effective_dur:.2f}s is shorter than 1.00s.",
                    location="video",
                )
            )
        if resolved_preset is not None and effective_dur > float(resolved_preset["max_duration_sec"]):
            findings.append(
                Finding(
                    module="production",
                    code="PROD_DURATION_OVER_PRESET",
                    severity=SEVERITY_WARN,
                    message=(
                        f"Duration {effective_dur:.2f}s exceeds {resolved_preset['label']} "
                        f"maximum {float(resolved_preset['max_duration_sec']):.0f}s."
                    ),
                    location="video",
                )
            )

    if vid_dur is not None and audio_dur is not None:
        sync_tol = max(0.25, 0.02 * vid_dur)
        diff = abs(vid_dur - audio_dur)
        if diff > sync_tol:
            findings.append(
                Finding(
                    module="production",
                    code="PROD_AV_DURATION_MISMATCH",
                    severity=SEVERITY_WARN,
                    message=(
                        f"Video duration ({vid_dur:.2f}s) and audio duration ({audio_dur:.2f}s) "
                        f"differ by {diff:.2f}s (tolerance {sync_tol:.2f}s)."
                    ),
                    location="audio",
                )
            )

    # Safe-margin advisories
    margin_violations_count = 0
    margins_checked = False
    if valid_frame and width_val is not None and height_val is not None:
        elements = safe_spec.get("elements", [])
        if isinstance(elements, list) and elements:
            margins_checked = True
            explicit_margins = safe_spec.get("margins", safe_spec.get("safe_margin_px"))
            if explicit_margins is not None:
                min_margins = _parse_margin_spec(explicit_margins, 1.0, 1.0)
                margin_label = "custom safe margin"
            elif resolved_preset is not None:
                sx = width_val / float(resolved_preset["width"])
                sy = height_val / float(resolved_preset["height"])
                min_margins = _parse_margin_spec(resolved_preset["min_margins"], sx, sy)
                margin_label = str(resolved_preset["label"])
            else:
                min_margins = {
                    "left": 0.05 * width_val,
                    "right": 0.05 * width_val,
                    "top": 0.05 * height_val,
                    "bottom": 0.05 * height_val,
                }
                margin_label = "5% outer safe margin"

            if min_margins is not None:
                for idx, elem in enumerate(elements):
                    if not isinstance(elem, Mapping):
                        continue
                    elem_id = str(elem.get("id", f"element_{idx}"))
                    coords = _normalize_box(elem)
                    if coords is None or coords[2] <= coords[0] or coords[3] <= coords[1]:
                        continue
                    violations = _check_element_margins(elem_id, coords, width_val, height_val, min_margins)
                    if violations:
                        margin_violations_count += 1
                        findings.append(
                            Finding(
                                module="production",
                                code="PROD_SAFE_MARGIN_INTRUSION",
                                severity=SEVERITY_WARN,
                                message=(
                                    f"Element '{elem_id}' encroaches on {margin_label}: "
                                    + ", ".join(violations)
                                    + "."
                                ),
                                location=elem_id,
                            )
                        )

    metrics: Dict[str, Any] = {
        "preset": resolved_preset_key,
        "width": int(width_val) if (valid_frame and width_val is not None) else None,
        "height": int(height_val) if (valid_frame and height_val is not None) else None,
        "fps": fps_val,
        "duration_sec": round(effective_dur, 4) if effective_dur is not None else None,
        "audio_duration_sec": round(audio_dur, 4) if audio_dur is not None else None,
        "audio_sample_rate": audio_sr,
        "audio_channels": audio_ch,
        "margins_checked": margins_checked,
        "elements_margin_violations": margin_violations_count,
    }
    return CheckReport(module="production", findings=findings, metrics=metrics)
