import json
from datetime import datetime
from pathlib import Path

work = Path(r"C:\Users\one\AppData\Local\Programs\LiveInterpreter\runtime")
START = "2026-11-25T13:59:19"
END = "2026-11-25T19:00:00"


def parse_qwen_logs():
    rows = []
    for name in ("qwen_asr.jsonl.2", "qwen_asr.jsonl.1", "qwen_asr.jsonl"):
        path = work / name
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            stamp = str(message.get("time", ""))
            if START <= stamp <= END:
                rows.append(message)
    rows.sort(key=lambda m: m.get("time", ""))
    return rows


rows = parse_qwen_logs()
finals = [m for m in rows if m.get("event") == "result" and m.get("translation_final")]
source_finals = [m for m in rows if m.get("event") == "result" and m.get("source_final")]
usage = [m for m in rows if m.get("event") == "translation_usage"]
fallbacks = [m for m in finals if m.get("fallback")]
latencies = sorted(float(m.get("latency_ms") or 0) for m in usage)
prompt_tokens = sum(int((m.get("usage") or {}).get("prompt_tokens") or 0) for m in usage)
completion_tokens = sum(int((m.get("usage") or {}).get("completion_tokens") or 0) for m in usage)

times = [datetime.fromisoformat(m["time"]) for m in finals]
gaps = [(times[i] - times[i - 1]).total_seconds() for i in range(1, len(times))]
big = [(round(gaps[i - 1]), finals[i]["time"]) for i in range(1, len(finals)) if gaps[i - 1] > 10]
duration_s = (datetime.fromisoformat("2026-11-25T18:59:30") - datetime.fromisoformat(START)).total_seconds()

print("== content period ==")
print("start:", START, "end: 18:59:30", "duration:", round(duration_s / 3600, 2), "h")
print("qwen log events:", len(rows), "finals:", len(finals), "source_finals:", len(source_finals),
      "translations:", len(usage), "fallback translations:", len(fallbacks))
print("prompt_tokens:", prompt_tokens, "completion_tokens:", completion_tokens)
if latencies:
    print("MT latency p50/p95/max ms:",
          round(latencies[len(latencies) // 2]), round(latencies[int(len(latencies) * 0.95)]), round(latencies[-1]))
print("finals per minute:", round(len(finals) / (duration_s / 60), 2))
print("gaps >10s:", len(big), "sum extra:", round(sum(g - 10 for g, _ in big)), "s max:", max((g for g, _ in big), default=0))
print("first 12 gaps:", big[:12])

# duplicate source lines within 120 s
dups = 0
for i in range(1, len(finals)):
    prev, cur = finals[i - 1], finals[i]
    if prev.get("source") and prev.get("source") == cur.get("source"):
        try:
            delta = (datetime.fromisoformat(cur["time"]) - datetime.fromisoformat(prev["time"])).total_seconds()
        except Exception:
            delta = 999
        if delta <= 120:
            dups += 1
print("repeated source within 120s:", dups)

# daily events lifecycle until the long silence
path = work / "logs" / "2026-11-25" / "events_20261125.jsonl"
records = []
for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
    try:
        records.append(json.loads(line))
    except json.JSONDecodeError:
        continue
start_index = 0
for i, record in enumerate(records):
    if record.get("event") == "session_config" and "qwen-audio-3.1" in str(record.get("model", "")):
        start_index = i
content = []
heartbeats = 0
for record in records[start_index:]:
    if record.get("event") == "heartbeat":
        heartbeats += 1
        if heartbeats >= 40:
            break
        continue
    heartbeats = 0
    content.append(record)
counts = {}
for record in content:
    counts[record.get("event")] = counts.get(record.get("event"), 0) + 1
print("\n== lifecycle (until 40 heartbeat silence) ==")
for key in ("asr_stall", "asr_fallback", "asr_stall_handover", "asr_recovery_probe",
            "asr_reconnected", "asr_fallback_done", "error", "warning", "translation_failed",
            "hotword_hit", "usage_summary"):
    print(f"  {key}: {counts.get(key, 0)}")

# disconnect log
print("\n== stalls ==")
disc = work / "logs" / "2026-11-25" / "disconnect_20261125.log"
stalls = []
for line in disc.read_text(encoding="utf-8", errors="replace").splitlines():
    try:
        m = json.loads(line)
    except json.JSONDecodeError:
        continue
    at = str(m.get("at", ""))
    if START <= at <= END and m.get("kind") == "asr_stall":
        stalls.append((at, m.get("age_s")))
print("count:", len(stalls))
for at, age in stalls:
    print("  ", at, "age", age)

# MT timeouts
mt = work / "logs" / "2026-11-25" / "mt_timeout_20261125.log"
mt_rows = []
for line in mt.read_text(encoding="utf-8", errors="replace").splitlines():
    try:
        m = json.loads(line)
    except json.JSONDecodeError:
        continue
    if START <= str(m.get("at", "")) <= END:
        mt_rows.append(m)
print("\n== MT timeouts:", len(mt_rows), "==")
for m in mt_rows:
    print("  ", m.get("at"), m.get("sentence_id"), "fallback", m.get("fallback"))

# retry results from qwen log raw lines
retry_ok = retry_failed = 0
for name in ("qwen_asr.jsonl.2", "qwen_asr.jsonl.1", "qwen_asr.jsonl"):
    path2 = work / name
    if not path2.exists():
        continue
    for line in path2.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("MT retry ok"):
            retry_ok += 1
        elif line.startswith("MT retry failed"):
            retry_failed += 1
print("MT retries ok/failed:", retry_ok, retry_failed)

# child backup stats
print("\n== backup ==")
child = work / "paraformer_fallback.jsonl"
crows = []
for line in child.read_text(encoding="utf-8", errors="replace").splitlines():
    try:
        m = json.loads(line)
    except json.JSONDecodeError:
        continue
    stamp = str(m.get("time", ""))
    if START <= stamp <= END:
        crows.append(m)
csessions = [m for m in crows if m.get("event") == "usage_summary"]
print("backup sessions:", len(csessions))
print("backup billed seconds:", round(sum(float(m.get("asr_billed_seconds") or 0) for m in csessions), 1))
print("backup translations:", sum(int(m.get("translation_requests") or 0) for m in csessions))
print("backup results:", len([m for m in crows if m.get("event") == "result"]))

# cost
mt_cost = prompt_tokens * 12.0 / 1e6 + completion_tokens * 36.0 / 1e6
asr_cost = duration_s / 3600 * 0.273
backup_sec = sum(float(m.get("asr_billed_seconds") or 0) for m in csessions)
backup_cost = backup_sec / 3600 * 0.864
print("\n== estimated cost ==")
print(f"MT qwen3.8-max: {mt_cost:.2f} CNY")
print(f"ASR 3.1 ({duration_s/3600:.2f} h): {asr_cost:.2f} CNY")
print(f"backup paraformer ({backup_sec:.0f}s): {backup_cost:.2f} CNY")
print(f"total: {mt_cost + asr_cost + backup_cost:.2f} CNY")

# crash check
crash = work / "crash.log"
if crash.exists():
    tail = crash.read_text(encoding="utf-8", errors="replace").splitlines()
    recent = [line for line in tail if START <= line[:19] <= END]
    print("\ncrash entries in content period:", len(recent))
