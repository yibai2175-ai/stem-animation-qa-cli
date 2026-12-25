"""Command-line interface for stem-animation-qa-cli."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from . import __version__
from .checks import (
    CheckReport,
    QAReport,
    check_audio_spec,
    check_audio_wav,
    check_glyph_file,
    check_latex_file,
    check_manifest,
    check_numerical,
    check_safe_zones,
)


def _format_text(report: QAReport) -> str:
    lines = [
        f"stem-animation-qa-cli v{__version__} | target={report.target}",
        f"Overall: {'PASS' if report.passed else 'FAIL'} "
        f"(errors={report.error_count}, warnings={report.warn_count})",
    ]
    for check in report.checks:
        status = "PASS" if check.passed else "FAIL"
        lines.append(
            f"  [{status}] {check.module} "
            f"(errors={check.error_count}, warnings={check.warn_count})"
        )
        for finding in check.findings:
            loc = f" ({finding.location})" if finding.location else ""
            lines.append(f"    - {finding.severity} {finding.code}{loc}: {finding.message}")
    return "\n".join(lines)


def _format_markdown(report: QAReport) -> str:
    badge = "PASS" if report.passed else "FAIL"
    badge_color = "brightgreen" if report.passed else "critical"
    badge_url = f"https://img.shields.io/badge/STEM_QA-{badge}-{badge_color}"

    safe_check = next((c for c in report.checks if c.module == "safe_zone"), None)
    audio_check = next((c for c in report.checks if c.module == "audio"), None)
    safe_m = safe_check.metrics if safe_check else {}
    audio_m = audio_check.metrics if audio_check else {}
    meta = report.metadata or {}

    # Resolution
    width = safe_m.get("width", meta.get("width"))
    height = safe_m.get("height", meta.get("height"))
    aspect = safe_m.get("aspect", meta.get("aspect"))
    if width and height:
        res_val = f"`{int(width)}x{int(height)}`" + (f" (`{aspect}`)" if aspect else "")
        res_codes = {f.code for f in (safe_check.findings if safe_check else []) if f.severity == "ERROR"}
        res_status = (
            "FAIL"
            if res_codes.intersection(
                {"SAFE_ZONE_INVALID_FRAME", "SAFE_ZONE_ASPECT_MISMATCH", "SAFE_ZONE_UNKNOWN_ASPECT"}
            )
            else "PASS"
        )
    else:
        res_val = "`N/A`"
        res_status = "INFO"

    # FPS
    fps = meta.get("fps", safe_m.get("fps"))
    if fps is not None:
        try:
            fps_num = float(fps)
            fps_str = f"{int(fps_num)}" if fps_num.is_integer() else f"{fps_num:.2f}"
            fps_val = f"`{fps_str} fps`"
            fps_status = "PASS" if fps_num > 0 else "FAIL"
        except (TypeError, ValueError):
            fps_val = f"`{fps}`"
            fps_status = "FAIL"
    else:
        fps_val = "`N/A`"
        fps_status = "INFO"

    # Codec
    codec = meta.get("codec", safe_m.get("codec", audio_m.get("codec")))
    if codec is not None and str(codec).strip():
        codec_val = f"`{str(codec).strip()}`"
        codec_status = "PASS"
    else:
        codec_val = "`N/A`"
        codec_status = "INFO"

    # Duration
    duration_sec = audio_m.get("duration_sec", meta.get("duration_sec", safe_m.get("duration_sec")))
    if duration_sec is not None:
        try:
            dur_num = float(duration_sec)
            dur_val = f"`{dur_num:.2f} s`"
            dur_status = "PASS" if dur_num > 0 else "FAIL"
        except (TypeError, ValueError):
            dur_val = f"`{duration_sec}`"
            dur_status = "FAIL"
    else:
        dur_val = "`N/A`"
        dur_status = "INFO"

    # Peak dBFS
    peak_dbfs = audio_m.get("peak_dbfs")
    target_peak = audio_m.get("target_peak_dbfs")
    peak_tol = audio_m.get("peak_tol_db")
    if target_peak is not None and peak_tol is not None:
        peak_spec = f"`{float(target_peak):.1f} +/- {float(peak_tol):.1f} dBFS`"
    else:
        peak_spec = "`-6.0 +/- 3.0 dBFS`"
    if peak_dbfs is not None:
        peak_val = f"`{float(peak_dbfs):.2f} dBFS`"
        peak_findings = [
            f
            for f in (audio_check.findings if audio_check else [])
            if f.code in {"AUDIO_PEAK_HIGH", "AUDIO_PEAK_LOW", "AUDIO_SILENT"}
        ]
        if any(f.severity == "ERROR" for f in peak_findings):
            peak_status = "FAIL"
        elif any(f.severity == "WARN" for f in peak_findings):
            peak_status = "WARN"
        else:
            peak_status = "PASS"
    elif audio_check and any(f.code == "AUDIO_SILENT" for f in audio_check.findings):
        peak_val = "`-inf dBFS`"
        peak_status = "FAIL"
    else:
        peak_val = "`N/A`"
        peak_status = "INFO"

    # Clipping
    clip_count = audio_m.get("clip_count")
    if clip_count is not None:
        clip_int = int(clip_count)
        clip_val = f"`{clip_int} sample(s)`"
        clip_status = "PASS" if clip_int == 0 else "FAIL"
    else:
        clip_val = "`N/A`"
        clip_status = "INFO"

    lines = [
        f"## STEM Animation QA Report — **{badge}**",
        "",
        f"![STEM QA: {badge}]({badge_url})",
        "",
        f"- **Target:** `{report.target}`",
        f"- **Errors:** `{report.error_count}`",
        f"- **Warnings:** `{report.warn_count}`",
        "",
        "### Video / Media QA Check",
        "",
        "| Check | Value | Target / Spec | Status |",
        "| :--- | :--- | :--- | :---: |",
        f"| **Resolution** | {res_val} | `16:9` / `9:16` | **{res_status}** |",
        f"| **FPS** | {fps_val} | `> 0 fps` | **{fps_status}** |",
        f"| **Codec** | {codec_val} | declared container/codec | **{codec_status}** |",
        f"| **Duration** | {dur_val} | `> 0 s` | **{dur_status}** |",
        f"| **Peak dBFS** | {peak_val} | {peak_spec} | **{peak_status}** |",
        f"| **Clipping** | {clip_val} | `0 sample(s)` | **{clip_status}** |",
        "",
        "### Module Results",
        "",
        "| Module | Status | Errors | Warnings |",
        "| :--- | :---: | :---: | :---: |",
    ]
    for check in report.checks:
        st = "PASS" if check.passed else "FAIL"
        lines.append(f"| `{check.module}` | **{st}** | {check.error_count} | {check.warn_count} |")

    all_findings = [(check.module, f) for check in report.checks for f in check.findings]
    if all_findings:
        lines.extend(["", "### Findings", ""])
        for _, f in all_findings:
            loc = f" (`{f.location}`)" if f.location else ""
            lines.append(f"- **{f.severity}** `{f.code}`{loc}: {f.message}")

    lines.extend(
        [
            "",
            "---",
            "*Generated by [stem-animation-qa-cli](https://github.com/yibai2175-ai/stem-animation-qa-cli) — Yibai Studio / ActionBridge Labs*",
        ]
    )
    return "\n".join(lines)


def _render_report(report: QAReport, fmt: str) -> str:
    if fmt == "json":
        return report.to_json(indent=2)
    if fmt == "markdown":
        return _format_markdown(report)
    return _format_text(report)


def _add_common_output_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--format",
        choices=("text", "json", "markdown"),
        default="text",
        help="Output format (default: text).",
    )
    parser.add_argument(
        "--markdown",
        action="store_true",
        help="Shorthand for --format markdown (GitHub PR-comment report with shields.io badge and media QA table).",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Optional file path to write the formatted report.",
    )
    parser.add_argument(
        "--fail-on-warn",
        action="store_true",
        help="Return exit code 1 when warnings are present.",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stem-qa",
        description="Pure-Python QA CLI for STEM animation scripts, manifests, audio, and fonts.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Run all modules declared in a JSON render manifest.")
    p_check.add_argument("manifest", help="Path to JSON render manifest.")
    p_check.add_argument(
        "--preset",
        choices=("youtube", "shorts", "tiktok"),
        default=None,
        help="Optional delivery preset validation (youtube=16:9 1920x1080, shorts/tiktok=9:16 1080x1920).",
    )
    p_check.add_argument(
        "--advisories",
        action="store_true",
        help="Run additive production QA advisories (FPS, duration, safe margins, audio-stream sanity).",
    )
    _add_common_output_args(p_check)

    p_latex = sub.add_parser("latex", help="Check LaTeX / matplotlib mathtext pitfalls in file(s).")
    p_latex.add_argument("paths", nargs="+", help="Source files (.py, .tex, .txt, .md).")
    p_latex.add_argument("--mode", choices=("auto", "python", "mathtext"), default="auto")
    _add_common_output_args(p_latex)

    p_safe = sub.add_parser("safe-zone", help="Validate aspect ratio and safe-zone margins.")
    p_safe.add_argument("spec", help="Path to JSON safe-zone spec (or manifest with 'safe_zone').")
    p_safe.add_argument("--aspect", choices=("16:9", "9:16"), default=None)
    p_safe.add_argument(
        "--preset",
        choices=("youtube", "shorts", "tiktok"),
        default=None,
        help="Optional delivery preset validation (youtube=16:9 1920x1080, shorts/tiktok=9:16 1080x1920).",
    )
    p_safe.add_argument("--min-font-px", type=float, default=18.0)
    _add_common_output_args(p_safe)

    p_num = sub.add_parser("numerical", help="Check NaN/Inf values and energy drift tolerance.")
    p_num.add_argument("spec", help="Path to JSON data file (or manifest with 'numerical').")
    p_num.add_argument("--tol", type=float, default=None, help="Override energy drift tolerance.")
    _add_common_output_args(p_num)

    p_audio = sub.add_parser("audio", help="Validate audio loudness, clipping, and sample rate.")
    p_audio.add_argument("path", help="Path to .wav file or JSON audio spec.")
    p_audio.add_argument("--target-rate", type=int, default=48000)
    p_audio.add_argument("--target-peak", type=float, default=-6.0)
    p_audio.add_argument("--peak-tol", type=float, default=3.0)
    _add_common_output_args(p_audio)

    p_glyph = sub.add_parser("glyphs", help="Check Unicode/font glyph coverage in file(s).")
    p_glyph.add_argument("paths", nargs="+", help="UTF-8 text or script files.")
    p_glyph.add_argument("--font", default=None, help="Optional TTF/OTF/TTC font path (uses fontTools).")
    p_glyph.add_argument("--font-number", type=int, default=0, help="Font index for .ttc collections.")
    p_glyph.add_argument("--ascii-only", action="store_true", help="Flag any non-ASCII code point as ERROR.")
    p_glyph.add_argument(
        "--no-math-unicode",
        action="store_true",
        help="Disallow Greek/math Unicode symbols in stdlib fallback mode.",
    )
    _add_common_output_args(p_glyph)

    return parser


def _load_json(path_str: str) -> dict:
    path = Path(path_str)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in '{path_str}'.")
    return data


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        checks: List[CheckReport] = []
        if args.command == "check":
            report = check_manifest(
                args.manifest,
                preset=args.preset,
                include_advisories=args.advisories,
            )
        elif args.command == "latex":
            for p in args.paths:
                checks.append(check_latex_file(p, mode=args.mode))
            report = QAReport(target=", ".join(args.paths), checks=checks)
        elif args.command == "safe-zone":
            raw = _load_json(args.spec)
            spec = raw["safe_zone"] if isinstance(raw.get("safe_zone"), dict) else raw
            checks.append(
                check_safe_zones(
                    spec,
                    expected_aspect=args.aspect,
                    min_font_px=args.min_font_px,
                    preset=args.preset,
                )
            )
            report = QAReport(target=args.spec, checks=checks)
        elif args.command == "numerical":
            raw = _load_json(args.spec)
            spec = raw["numerical"] if isinstance(raw.get("numerical"), dict) else raw
            checks.append(check_numerical(spec, energy_tol=args.tol))
            report = QAReport(target=args.spec, checks=checks)
        elif args.command == "audio":
            audio_path = Path(args.path)
            if audio_path.suffix.lower() == ".json":
                raw = _load_json(args.path)
                spec = raw["audio"] if isinstance(raw.get("audio"), dict) else raw
                checks.append(
                    check_audio_spec(
                        spec,
                        base_dir=audio_path.parent,
                        target_sample_rate=args.target_rate,
                        target_peak_dbfs=args.target_peak,
                        peak_tol_db=args.peak_tol,
                    )
                )
            else:
                checks.append(
                    check_audio_wav(
                        audio_path,
                        target_sample_rate=args.target_rate,
                        target_peak_dbfs=args.target_peak,
                        peak_tol_db=args.peak_tol,
                    )
                )
            report = QAReport(target=args.path, checks=checks)
        elif args.command == "glyphs":
            for p in args.paths:
                checks.append(
                    check_glyph_file(
                        p,
                        font_path=args.font,
                        font_number=args.font_number,
                        ascii_only=args.ascii_only,
                        allow_math_unicode=not args.no_math_unicode,
                    )
                )
            report = QAReport(target=", ".join(args.paths), checks=checks)
        else:
            parser.error(f"Unknown command: {args.command}")
            return 2
    except (OSError, ValueError, json.JSONDecodeError, KeyError) as exc:
        print(f"stem-qa error: {exc}", file=sys.stderr)
        return 2

    fmt = "markdown" if args.markdown else args.format
    rendered = _render_report(report, fmt)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)

    if not report.passed:
        return 1
    if args.fail_on_warn and report.warn_count > 0:
        return 1
    return 0
