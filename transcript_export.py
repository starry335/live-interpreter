"""Export readable, privacy-redacted Markdown/TXT transcript logs from runtime JSONL.

Reads append-only daily logs (``<work_dir>/logs/YYYY-MM-DD/events_YYYYMMDD.jsonl``)
and rotating worker logs (``qwen_asr.jsonl``, ``paraformer_mt.jsonl``) to produce a
single human-readable ``.md`` or ``.txt`` file containing:

- UTC timestamp per utterance (exact ``ts_utc`` on v0.9.2+, or reconstructed from
  local worker timestamps / 5-second ``heartbeat.at`` UTC anchors on legacy logs)
- Final Japanese source text and Chinese translation
- Full Decision verdicts (``core_name_decision``: actions, identity/kind,
  error_prob, confidence, reading shortcut, memory hits, confirmed/blocked/drops)
- Hotword hits and session model metadata
- Automatic privacy redaction (OS username paths, Workspace IDs, API key patterns)
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

_WIN_USER_RE = re.compile(r'([A-Za-z]:\\Users\\)([^\\/:*?"<>|\r\n]+)')
_POSIX_USER_RE = re.compile(r'(/Users/|/home/)([^/\s"\'<>]+)')
_WORKSPACE_ID_RE = re.compile(r'\bws-[A-Za-z0-9_-]{6,}\b')
_API_KEY_RE = re.compile(r'\bsk-[A-Za-z0-9_-]{8,}\b')

_ALLOWED_SUFFIXES = {".md", ".txt"}


def redact_privacy(text: str) -> str:
    """Scrub OS user paths, workspace IDs, and accidental API-key tokens."""
    if not text:
        return ""
    cleaned = _WIN_USER_RE.sub(r"\1<USER>", text)
    cleaned = _POSIX_USER_RE.sub(r"\1<USER>", cleaned)
    cleaned = _WORKSPACE_ID_RE.sub("<REDACTED_WORKSPACE_ID>", cleaned)
    cleaned = _API_KEY_RE.sub("<REDACTED_API_KEY>", cleaned)
    return cleaned


def _format_utc_dt(value: dt.datetime) -> str:
    return (
        value.astimezone(dt.timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def convert_iso_to_utc(iso_text: str) -> str:
    """Convert an ISO-8601 timestamp (UTC, offset-aware, or naive local) to UTC Z."""
    raw = str(iso_text or "").strip()
    if not raw:
        return ""
    try:
        normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        parsed = dt.datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            local_tz = dt.datetime.now().astimezone().tzinfo
            parsed = parsed.replace(tzinfo=local_tz)
        return _format_utc_dt(parsed)
    except Exception:
        return ""


def convert_unix_to_utc(unix_seconds: float) -> str:
    try:
        return _format_utc_dt(dt.datetime.fromtimestamp(float(unix_seconds), tz=dt.timezone.utc))
    except Exception:
        return ""


def format_decision_entry(obj: Dict[str, object]) -> str:
    """Format one ``core_name_decision`` event into a compact, readable summary."""
    parts: List[str] = []
    latency_ms = obj.get("latency_ms")
    lat_str = ""
    try:
        if latency_ms is not None and float(latency_ms) > 0:
            lat_str = f"{float(latency_ms):.0f}ms" if float(latency_ms) >= 10 else f"{float(latency_ms):.1f}ms"
    except (TypeError, ValueError):
        lat_str = ""

    actions = obj.get("actions")
    actions_list = actions if isinstance(actions, list) else []

    if obj.get("shortcut") is True:
        reading_items = obj.get("reading") if isinstance(obj.get("reading"), list) else []
        r_parts = []
        for item in reading_items:
            if not isinstance(item, dict):
                continue
            surf = str(item.get("surface") or "").strip()
            best = str(item.get("best_name") or "").strip()
            dist = item.get("distance")
            if surf and best:
                r_parts.append(f"{surf}->{best}(d={dist})")
        suffix = f": {', '.join(r_parts)}" if r_parts else ""
        parts.append(f"shortcut(读音直通{suffix})")
    elif obj.get("memory_hit") and int(obj.get("memory_hit") or 0) > 0 and not actions_list:
        parts.append(f"memory_hit={int(obj.get('memory_hit') or 0)}")

    for act in actions_list:
        if not isinstance(act, dict):
            continue
        surf = str(act.get("surface") or "").strip()
        verdict = str(act.get("action") or "").strip()
        meta: List[str] = []
        if act.get("identity"):
            meta.append(f"identity={act['identity']}")
        elif act.get("kind_choice"):
            meta.append(f"kind={act['kind_choice']}")
        elif act.get("canonical"):
            meta.append(f"target={act['canonical']}")
        if act.get("error_prob") is not None:
            try:
                meta.append(f"err={float(act['error_prob']):.2f}")
            except (TypeError, ValueError):
                pass
        if act.get("identity_confidence") is not None:
            try:
                meta.append(f"conf={float(act['identity_confidence']):.2f}")
            except (TypeError, ValueError):
                pass
        elif act.get("kind_confidence") is not None:
            try:
                meta.append(f"conf={float(act['kind_confidence']):.2f}")
            except (TypeError, ValueError):
                pass
        if act.get("ordinary_prob"):
            try:
                if float(act["ordinary_prob"]) > 0:
                    meta.append(f"ord={float(act['ordinary_prob']):.2f}")
            except (TypeError, ValueError):
                pass
        meta_str = f" ({', '.join(meta)})" if meta else ""
        parts.append(f"`{surf}` -> {verdict}{meta_str}")

    for key, label in (
        ("drops", "drops"),
        ("term_confirmed", "confirmed"),
        ("term_blocked", "blocked"),
        ("term_forced_surfaces", "forced"),
    ):
        vals = obj.get(key)
        if isinstance(vals, list) and vals:
            joined = ", ".join(str(v) for v in vals if str(v).strip())
            if joined:
                parts.append(f"{label}=[{joined}]")

    if lat_str:
        parts.append(lat_str)
    return " | ".join(parts)


@dataclass
class _UtteranceAcc:
    sentence_id: str
    utc: str = ""
    utc_approx: bool = False
    begin_ms: Optional[int] = None
    end_ms: Optional[int] = None
    source_final: str = ""
    source_fallback: str = ""
    is_final: bool = False
    chunk_sources: Dict[int, str] = field(default_factory=dict)
    translation_final: str = ""
    sentence_state_text: str = ""
    sentence_state_final: bool = False
    chunk_translations: Dict[int, str] = field(default_factory=dict)
    decisions: List[str] = field(default_factory=list)
    hotword_hits: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


@dataclass
class _SessionAcc:
    source_file: str
    date_tag: str
    start_utc: str = ""
    asr_model: str = ""
    mt_model: str = ""
    decision_on: Optional[bool] = None
    decision_tier: Optional[int] = None
    source_lang: str = ""
    utterance_order: List[str] = field(default_factory=list)
    utterances: Dict[str, _UtteranceAcc] = field(default_factory=dict)
    last_heartbeat_utc: Optional[float] = None
    last_audio_ms: Optional[float] = None
    session_utc_origin: Optional[float] = None

    def get_utterance(self, sid: str) -> _UtteranceAcc:
        key = sid or "unknown"
        if key not in self.utterances:
            self.utterance_order.append(key)
            self.utterances[key] = _UtteranceAcc(sentence_id=key)
        return self.utterances[key]


def _text_snippet(obj: Dict[str, object]) -> str:
    txt = str(obj.get("source") or obj.get("committed") or obj.get("translation") or "")
    return txt[:32]


def _build_local_time_index(runtime_dirs: Sequence[Path]) -> Dict[str, str]:
    """Index exact UTC times from worker logs for legacy events_*.jsonl lookup."""
    index: Dict[str, str] = {}
    for rd in runtime_dirs:
        for fname in ("qwen_asr.jsonl", "paraformer_mt.jsonl"):
            path = rd / fname
            if not path.is_file():
                continue
            try:
                with path.open("r", encoding="utf-8", errors="replace") as handle:
                    for raw in handle:
                        line = raw.strip()
                        if not line.startswith("{"):
                            continue
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(obj, dict):
                            continue
                        utc = (
                            convert_iso_to_utc(str(obj.get("ts_utc") or ""))
                            or convert_iso_to_utc(str(obj.get("time") or ""))
                        )
                        if not utc:
                            continue
                        ev = str(obj.get("event") or "")
                        sid = str(obj.get("sentence_id") or "")
                        snip = _text_snippet(obj)
                        if ev and sid and snip:
                            key = f"{ev}|{sid}|{snip}"
                            index.setdefault(key, utc)
            except OSError:
                continue
    return index


def _resolve_event_utc(
    obj: Dict[str, object],
    session: _SessionAcc,
    time_index: Dict[str, str],
) -> Tuple[str, bool]:
    if obj.get("ts_utc"):
        u = convert_iso_to_utc(str(obj["ts_utc"]))
        if u:
            return u, False
    if obj.get("time"):
        u = convert_iso_to_utc(str(obj["time"]))
        if u:
            return u, False

    ev = str(obj.get("event") or "")
    sid = str(obj.get("sentence_id") or "")
    snip = _text_snippet(obj)
    if ev and sid and snip:
        found = time_index.get(f"{ev}|{sid}|{snip}")
        if found:
            return found, False

    if session.session_utc_origin is not None and obj.get("begin_time") is not None:
        try:
            u = convert_unix_to_utc(session.session_utc_origin + float(obj["begin_time"]) / 1000.0)
            if u:
                return u, True
        except (TypeError, ValueError):
            pass

    if session.last_heartbeat_utc is not None:
        u = convert_unix_to_utc(session.last_heartbeat_utc)
        if u:
            return u, True

    return "", False


def _parse_jsonl_file(
    file_path: Path,
    date_tag: str,
    time_index: Dict[str, str],
    out_sessions: List[_SessionAcc],
) -> None:
    current: Optional[_SessionAcc] = None
    try:
        handle = file_path.open("r", encoding="utf-8", errors="replace")
    except OSError:
        return
    with handle:
        for raw in handle:
            line = raw.strip()
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            ev = str(obj.get("event") or "")
            if not ev:
                continue

            if ev == "session_config":
                if current is not None and current.utterance_order:
                    out_sessions.append(current)
                current = _SessionAcc(
                    source_file=str(file_path),
                    date_tag=date_tag,
                    asr_model=str(obj.get("model") or obj.get("engine") or ""),
                    source_lang=str(obj.get("source_language") or ""),
                )
                u, approx = _resolve_event_utc(obj, current, time_index)
                if u and not approx:
                    current.start_utc = u
                continue

            if current is None:
                current = _SessionAcc(source_file=str(file_path), date_tag=date_tag)

            if ev == "heartbeat":
                at_val = obj.get("at")
                if at_val is not None:
                    try:
                        at_f = float(at_val)
                        current.last_heartbeat_utc = at_f
                        if not current.start_utc:
                            current.start_utc = convert_unix_to_utc(at_f)
                        if current.session_utc_origin is None and current.last_audio_ms is not None:
                            current.session_utc_origin = at_f - (current.last_audio_ms / 1000.0)
                    except (TypeError, ValueError):
                        pass
                continue

            if ev == "asr_config":
                if obj.get("model"):
                    current.asr_model = str(obj["model"])
                if obj.get("mt_model"):
                    current.mt_model = str(obj["mt_model"])
                if "core_name_decision" in obj and obj["core_name_decision"] is not None:
                    current.decision_on = bool(obj["core_name_decision"])
                if obj.get("term_decision_tier") is not None:
                    try:
                        current.decision_tier = int(obj["term_decision_tier"])
                    except (TypeError, ValueError):
                        pass
                if not current.start_utc:
                    u, approx = _resolve_event_utc(obj, current, time_index)
                    if u and not approx:
                        current.start_utc = u
                continue

            if ev == "usage_summary":
                if not current.asr_model and (obj.get("asr_model") or obj.get("engine")):
                    current.asr_model = str(obj.get("asr_model") or obj.get("engine"))
                if not current.mt_model and obj.get("translation_model"):
                    current.mt_model = str(obj["translation_model"])
                continue

            if obj.get("end_time") is not None:
                try:
                    current.last_audio_ms = float(obj["end_time"])
                except (TypeError, ValueError):
                    pass
            elif obj.get("begin_time") is not None:
                try:
                    current.last_audio_ms = float(obj["begin_time"])
                except (TypeError, ValueError):
                    pass

            if ev in {
                "result",
                "chunk_result",
                "sentence_state",
                "core_name_decision",
                "hotword_hit",
                "context_bleed",
                "dual_asr",
            }:
                sid = str(obj.get("sentence_id") or "")
                if not sid:
                    continue
                utt = current.get_utterance(sid)
                u, approx = _resolve_event_utc(obj, current, time_index)
                if u and (not utt.utc or (utt.utc_approx and not approx)):
                    utt.utc = u
                    utt.utc_approx = approx
                if obj.get("begin_time") is not None and utt.begin_ms is None:
                    try:
                        utt.begin_ms = int(obj["begin_time"])
                    except (TypeError, ValueError):
                        pass
                if obj.get("end_time") is not None:
                    try:
                        utt.end_ms = int(obj["end_time"])
                    except (TypeError, ValueError):
                        pass

                if ev == "result":
                    src = str(obj.get("source") or "")
                    tr = str(obj.get("translation") or "")
                    if src:
                        if obj.get("source_final") is True:
                            utt.source_final = src
                            utt.is_final = True
                        elif len(src) > len(utt.source_fallback):
                            utt.source_fallback = src
                    if tr and (obj.get("translation_final") is True or not utt.translation_final):
                        utt.translation_final = tr
                        if obj.get("translation_final") is True:
                            utt.is_final = True
                elif ev == "chunk_result":
                    try:
                        idx = int(obj.get("chunk_index") or 0)
                    except (TypeError, ValueError):
                        idx = 0
                    src = str(obj.get("source") or "")
                    tr = str(obj.get("translation") or "")
                    is_final = obj.get("chunk_final") is True
                    if is_final:
                        utt.is_final = True
                    if src and (is_final or idx not in utt.chunk_sources):
                        utt.chunk_sources[idx] = src
                    if tr and (is_final or idx not in utt.chunk_translations):
                        utt.chunk_translations[idx] = tr
                elif ev == "sentence_state":
                    committed = str(obj.get("committed") or "")
                    live = str(obj.get("live") or "")
                    combined = (committed + live) if (committed and live) else (committed or live)
                    if combined and (obj.get("sentence_final") is True or not utt.sentence_state_final):
                        utt.sentence_state_text = combined
                        if obj.get("sentence_final") is True:
                            utt.sentence_state_final = True
                            utt.is_final = True
                elif ev == "core_name_decision":
                    formatted = format_decision_entry(obj)
                    if formatted and formatted not in utt.decisions:
                        utt.decisions.append(formatted)
                elif ev == "hotword_hit":
                    terms = obj.get("terms")
                    if isinstance(terms, list):
                        pairs = [
                            f"{t.get('source')} => {t.get('target')}"
                            for t in terms
                            if isinstance(t, dict) and t.get("source")
                        ]
                        hit_line = ", ".join(pairs)
                        if hit_line and hit_line not in utt.hotword_hits:
                            utt.hotword_hits.append(hit_line)
                elif ev == "context_bleed":
                    note = f"context_bleed({obj.get('reason') or ''})"
                    if note not in utt.notes:
                        utt.notes.append(note)
                elif ev == "dual_asr":
                    if obj.get("conflict") is True and "dual_asr_conflict" not in utt.notes:
                        utt.notes.append("dual_asr_conflict")

    if current is not None and current.utterance_order:
        out_sessions.append(current)


def _dedupe_dirs(dirs: Iterable[Path]) -> List[Path]:
    seen = set()
    out: List[Path] = []
    for path in dirs:
        if not path:
            continue
        try:
            resolved = path.expanduser().resolve()
        except OSError:
            continue
        key = str(resolved).lower() if os.name == "nt" else str(resolved)
        if key not in seen and resolved.is_dir():
            seen.add(key)
            out.append(resolved)
    return out


def _collect_daily_files(
    runtime_dirs: Sequence[Path],
    *,
    scope: str = "all",
    days: int = 0,
    dates: Optional[Sequence[str]] = None,
) -> List[Tuple[Path, str]]:
    explicit_dates = {str(d).strip() for d in (dates or ()) if str(d).strip()}
    cutoff: Optional[dt.date] = None
    if not explicit_dates:
        if scope == "today":
            cutoff = dt.date.today()
        elif scope == "7d":
            cutoff = dt.date.today() - dt.timedelta(days=6)
        elif days and int(days) > 0:
            cutoff = dt.date.today() - dt.timedelta(days=int(days) - 1)

    collected: List[Tuple[Path, str]] = []
    for rd in runtime_dirs:
        logs_root = rd / "logs"
        if not logs_root.is_dir():
            continue
        for event_file in sorted(logs_root.rglob("events_*.jsonl")):
            if not event_file.is_file():
                continue
            date_tag = event_file.parent.name
            if explicit_dates and date_tag not in explicit_dates:
                continue
            if cutoff is not None:
                try:
                    parsed_day = dt.date.fromisoformat(date_tag)
                    if parsed_day < cutoff:
                        continue
                except ValueError:
                    pass
            collected.append((event_file, date_tag))
    return collected


def available_dates(work_dir: Path, extra_dirs: Sequence[Path] = ()) -> Dict[str, object]:
    """Return available log dates and counts under ``work_dir``."""
    runtime_dirs = _dedupe_dirs([work_dir, *extra_dirs])
    daily = _collect_daily_files(runtime_dirs, scope="all")
    dates = sorted({tag for _, tag in daily}, reverse=True)
    fallback_logs = 0
    for rd in runtime_dirs:
        for fname in ("qwen_asr.jsonl", "paraformer_mt.jsonl"):
            if (rd / fname).is_file():
                fallback_logs += 1
    return {
        "dates": dates,
        "daily_files": len(daily),
        "fallback_files": fallback_logs,
        "has_logs": bool(daily or fallback_logs),
        "work_dir": str(work_dir),
    }


def default_export_dir(work_dir: Path) -> Path:
    """Prefer the user's Desktop so exported files are immediately easy to find."""
    desktop = Path.home() / "Desktop"
    if desktop.is_dir():
        return desktop
    fallback = Path(work_dir) / "exports"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def is_allowed_export_file(target: Path, work_dir: Path) -> bool:
    """Strictly validate a path before opening it in an editor or file manager."""
    try:
        resolved = target.expanduser().resolve(strict=True)
    except OSError:
        return False
    if not resolved.is_file() or resolved.suffix.lower() not in _ALLOWED_SUFFIXES:
        return False
    allowed_roots: List[Path] = []
    desktop = Path.home() / "Desktop"
    if desktop.is_dir():
        allowed_roots.append(desktop.resolve())
    try:
        allowed_roots.append(Path(work_dir).expanduser().resolve())
    except OSError:
        pass
    for root in allowed_roots:
        try:
            resolved.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def open_exported_file(path: Path, *, action: str = "editor") -> Dict[str, object]:
    """Open an exported ``.md``/``.txt`` file in a text editor or reveal it."""
    resolved = str(path.resolve())
    mode = str(action or "editor").strip().lower()
    if mode not in {"editor", "reveal"}:
        raise ValueError(f"Unsupported action: {action}")

    if sys.platform == "win32":
        if mode == "editor":
            subprocess.Popen(["notepad.exe", resolved])
        else:
            subprocess.Popen(["explorer.exe", f"/select,{resolved}"])
    elif sys.platform == "darwin":
        if mode == "editor":
            subprocess.Popen(["open", "-a", "TextEdit", resolved])
        else:
            subprocess.Popen(["open", "-R", resolved])
    else:
        target = resolved if mode == "editor" else str(path.resolve().parent)
        subprocess.Popen(["xdg-open", target])

    return {"ok": True, "path": resolved, "action": mode}


def _render_markdown(
    sessions: List[Dict[str, object]],
    *,
    export_utc: str,
    total_utterances: int,
    total_decisions: int,
) -> str:
    lines: List[str] = [
        "# Live Interpreter 转写日志导出",
        "",
        f"- **导出时间 (UTC)**: {export_utc}",
        f"- **统计**: 共 {len(sessions)} 场会话 · {total_utterances} 条转写 · {total_decisions} 条 Decision 判定",
        "- **隐私脱敏**: 已自动替换本机用户名路径与 Workspace ID；本文件**不包含任何 API Key**",
        "- **发送前自查**: 请用记事本快速浏览以下内容；如有误录到的私人对话或不愿分享的片段，直接删除对应段落并保存后再发送。",
        "- **时间说明**: 带 `~` 前缀的时间为旧版本日志依据 5 秒 UTC 心跳推算的近似 UTC 时间。",
        "",
    ]
    for idx, sess in enumerate(sessions, start=1):
        dec_on = sess["decision_on"]
        dec_tier = sess["decision_tier"]
        tier_suffix = f" (tier={dec_tier})" if dec_tier else ""
        if dec_on is True:
            dec_str = f"on{tier_suffix}"
        elif dec_on is False:
            dec_str = "off"
        else:
            dec_str = "unknown"
        lines.extend([
            "---",
            "",
            f"## 会话 {idx} | {sess['start_utc']} | ASR: `{sess['asr_model']}` | MT: `{sess['mt_model']}` | Decision: {dec_str}",
            "",
        ])
        for item in sess["items"]:
            offset_str = (
                f" ({item['begin_ms']}-{item['end_ms']}ms)"
                if item["begin_ms"] is not None and item["end_ms"] is not None
                else ""
            )
            lines.append(f"### [{item['utc']}] #{item['sentence_id']}{offset_str}")
            if item["ja"]:
                lines.append(f"- **日文**: {item['ja']}")
            if item["zh"]:
                lines.append(f"- **中文**: {item['zh']}")
            for dec in item["decisions"]:
                lines.append(f"- **Decision**: {dec}")
            if item["hotword_hits"]:
                lines.append(f"- **热词命中**: {'; '.join(item['hotword_hits'])}")
            if item["notes"]:
                lines.append(f"- **备注**: {'; '.join(item['notes'])}")
            lines.append("")
    return "\n".join(lines)


def _render_plain_text(
    sessions: List[Dict[str, object]],
    *,
    export_utc: str,
    total_utterances: int,
    total_decisions: int,
) -> str:
    lines: List[str] = [
        "=" * 60,
        "Live Interpreter 转写日志导出",
        f"导出时间 (UTC): {export_utc}",
        f"统计: 共 {len(sessions)} 场会话 | {total_utterances} 条转写 | {total_decisions} 条 Decision 判定",
        "隐私脱敏: 已自动替换本机用户名路径与 Workspace ID；不含任何 API Key。",
        "提示: 发送前请浏览内容，如有不愿分享的片段可直接删除后保存。",
        "=" * 60,
        "",
    ]
    for idx, sess in enumerate(sessions, start=1):
        dec_on = sess["decision_on"]
        dec_tier = sess["decision_tier"]
        tier_suffix = f" (tier={dec_tier})" if dec_tier else ""
        if dec_on is True:
            dec_str = f"on{tier_suffix}"
        elif dec_on is False:
            dec_str = "off"
        else:
            dec_str = "unknown"
        lines.extend([
            "-" * 60,
            f"[会话 {idx}] {sess['start_utc']} | ASR={sess['asr_model']} | MT={sess['mt_model']} | Decision={dec_str}",
            "-" * 60,
        ])
        for item in sess["items"]:
            lines.append(f"[{item['utc']}] #{item['sentence_id']}")
            if item["ja"]:
                lines.append(f"  JA: {item['ja']}")
            if item["zh"]:
                lines.append(f"  ZH: {item['zh']}")
            for dec in item["decisions"]:
                lines.append(f"  DECISION: {dec}")
            if item["hotword_hits"]:
                lines.append(f"  HOTWORDS: {'; '.join(item['hotword_hits'])}")
            if item["notes"]:
                lines.append(f"  NOTES: {'; '.join(item['notes'])}")
            lines.append("")
    return "\n".join(lines)


def export_transcripts(
    work_dir: Path,
    *,
    fmt: str = "md",
    scope: str = "all",
    days: int = 0,
    dates: Optional[Sequence[str]] = None,
    out_path: Optional[Path] = None,
    extra_dirs: Sequence[Path] = (),
) -> Dict[str, object]:
    """Export transcript logs under ``work_dir`` to a readable ``.md`` or ``.txt`` file."""
    chosen_fmt = str(fmt or "md").strip().lower()
    if chosen_fmt not in {"md", "txt"}:
        raise ValueError("导出格式仅支持 md 或 txt")

    chosen_scope = str(scope or "all").strip().lower()
    if chosen_scope not in {"all", "today", "7d", "dates"}:
        chosen_scope = "all"

    runtime_dirs = _dedupe_dirs([Path(work_dir), *extra_dirs])
    time_index = _build_local_time_index(runtime_dirs)
    daily_files = _collect_daily_files(
        runtime_dirs,
        scope=chosen_scope,
        days=days,
        dates=dates,
    )

    raw_sessions: List[_SessionAcc] = []
    if daily_files:
        for file_path, date_tag in daily_files:
            _parse_jsonl_file(file_path, date_tag, time_index, raw_sessions)
    else:
        for rd in runtime_dirs:
            for fname in ("qwen_asr.jsonl", "paraformer_mt.jsonl"):
                fallback_file = rd / fname
                if fallback_file.is_file():
                    mtime_day = dt.date.fromtimestamp(fallback_file.stat().st_mtime).isoformat()
                    _parse_jsonl_file(fallback_file, mtime_day, time_index, raw_sessions)

    rendered_sessions: List[Dict[str, object]] = []
    total_utterances = 0
    total_decisions = 0
    included_dates = set()

    for sess in raw_sessions:
        items: List[Dict[str, object]] = []
        for sid in sess.utterance_order:
            u = sess.utterances[sid]
            ja = u.source_final
            if not ja and u.chunk_sources:
                ja = "".join(u.chunk_sources[k] for k in sorted(u.chunk_sources))
            if not ja:
                ja = u.source_fallback

            zh = u.sentence_state_text
            if not zh and u.chunk_translations:
                zh = "".join(u.chunk_translations[k] for k in sorted(u.chunk_translations))
            if not zh:
                zh = u.translation_final

            ja = redact_privacy(ja).strip()
            zh = redact_privacy(zh).strip()
            if not ja and not zh:
                continue
            # Filter out noisy unfinalized ASR onset-shift partial fragments
            if not u.is_final and not zh and not u.decisions:
                continue

            utc_label = "unknown-utc"
            if u.utc:
                utc_label = f"~{u.utc}" if u.utc_approx else u.utc

            total_utterances += 1
            total_decisions += len(u.decisions)
            items.append({
                "sentence_id": sid,
                "utc": utc_label,
                "begin_ms": u.begin_ms,
                "end_ms": u.end_ms,
                "ja": ja,
                "zh": zh,
                "decisions": [redact_privacy(d) for d in u.decisions],
                "hotword_hits": [redact_privacy(h) for h in u.hotword_hits],
                "notes": [redact_privacy(n) for n in u.notes],
            })

        if items:
            included_dates.add(sess.date_tag)
            sess_start = sess.start_utc
            if not sess_start or (items[0]["utc"] != "unknown-utc" and not items[0]["utc"].startswith("~")):
                for it in items:
                    if it["utc"] != "unknown-utc":
                        sess_start = it["utc"].lstrip("~")
                        break
            if not sess_start:
                sess_start = sess.date_tag
            rendered_sessions.append({
                "date_tag": sess.date_tag,
                "start_utc": sess_start,
                "asr_model": sess.asr_model or "unknown",
                "mt_model": sess.mt_model or "unknown",
                "decision_on": sess.decision_on,
                "decision_tier": sess.decision_tier,
                "items": items,
            })

    if not rendered_sessions:
        raise ValueError("当前范围内没有可导出的转写记录（请先运行同传产生字幕，或将范围切换为「全部记录」）。")

    export_utc = (
        dt.datetime.now(dt.timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    content = (
        _render_markdown(
            rendered_sessions,
            export_utc=export_utc,
            total_utterances=total_utterances,
            total_decisions=total_decisions,
        )
        if chosen_fmt == "md"
        else _render_plain_text(
            rendered_sessions,
            export_utc=export_utc,
            total_utterances=total_utterances,
            total_decisions=total_decisions,
        )
    )

    if out_path is None:
        export_dir = default_export_dir(work_dir)
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        target_path = export_dir / f"LiveInterpreter_转写日志_{stamp}.{chosen_fmt}"
    else:
        target_path = Path(out_path).expanduser()

    target_path.parent.mkdir(parents=True, exist_ok=True)
    # Write UTF-8 with BOM on Windows so Notepad opens Japanese/Chinese cleanly
    encoding = "utf-8-sig" if sys.platform == "win32" else "utf-8"
    target_path.write_text(content, encoding=encoding)

    preview_limit = 8000
    preview = content[:preview_limit]
    if len(content) > preview_limit:
        preview += "\n\n...（预览已截断，请点击「用记事本打开检查隐私」查看或编辑完整文件）"

    return {
        "ok": True,
        "path": str(target_path.resolve()),
        "filename": target_path.name,
        "format": chosen_fmt,
        "scope": chosen_scope,
        "sessions": len(rendered_sessions),
        "utterances": total_utterances,
        "decisions": total_decisions,
        "dates": sorted(included_dates),
        "size_bytes": target_path.stat().st_size,
        "preview": preview,
    }
