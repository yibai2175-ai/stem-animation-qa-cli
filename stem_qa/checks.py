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
            "findings": [f.to_dict() for f in self.findings],
        }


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


def check_safe_zones(
    spec: Mapping[str, Any],
    *,
    expected_aspect: Optional[str] = None,
    aspect_tol: float = 0.01,
    min_font_px: float = 18.0,
) -> CheckReport:
    """Validate resolution, aspect ratio, and element safe-zone margins."""
    findings: List[Finding] = []
    width = float(spec.get("width", 0))
    height = float(spec.get("height", 0))
    aspect = str(expected_aspect or spec.get("aspect", "")).strip()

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

    preset = SAFE_ZONE_PRESETS.get(aspect)
    if preset is None:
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

    target_ratio = float(preset["ratio"])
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

    if int(width) != preset["width"] or int(height) != preset["height"]:
        findings.append(
            Finding(
                module="safe_zone",
                code="SAFE_ZONE_SCALED_PRESET",
                severity=SEVERITY_INFO,
                message=(
                    f"Scaling {aspect} safe-zone preset from "
                    f"{preset['width']}x{preset['height']} to {int(width)}x{int(height)}."
                ),
                location="frame",
            )
        )

    scale_x = width / float(preset["width"])
    scale_y = height / float(preset["height"])
    preset_boxes: Dict[str, Dict[str, float]] = preset["boxes"]

    elements = spec.get("elements", [])
    checked = 0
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
        for name, raw_arr in arrays.items():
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

def check_manifest(manifest_path: Union[str, Path]) -> QAReport:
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
        report.checks.append(check_safe_zones(safe_zone_spec))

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

    return report
