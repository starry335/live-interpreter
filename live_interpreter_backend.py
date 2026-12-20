from __future__ import annotations

import os
import sys

import gummy_realtime_worker
import live_interpreter
import qwen_livetranslate_worker
import paraformer_mt_worker
import qwen_asr_stream_worker
import runtime_safety


def configure_utf8() -> None:
    os.environ["PYTHONIOENCODING"] = "utf-8"
    os.environ["PYTHONUTF8"] = "1"
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main() -> int:
    configure_utf8()
    runtime_safety.install("backend", os.environ.get("LIVE_INTERPRETER_WORK_DIR", ""))
    args = sys.argv[1:]
    if args[:1] == ["--qwen-asr-worker"]:
        return runtime_safety.guard("qwen-asr", qwen_asr_stream_worker.main, args[1:])
    if args[:1] == ["--paraformer-mt-worker"]:
        return runtime_safety.guard("paraformer-mt", paraformer_mt_worker.main, args[1:])
    if args[:1] == ["--qwen-worker"]:
        return runtime_safety.guard("qwen-live", qwen_livetranslate_worker.main, args[1:])
    if args[:1] == ["--gummy-worker"]:
        return runtime_safety.guard("gummy", gummy_realtime_worker.main, args[1:])
    if args[:1] == ["--local-asr-worker"]:
        import haas_local_worker
        return runtime_safety.guard("local-asr", haas_local_worker.main, args[1:])
    if args[:1] == ["--write-selected-hotwords"] and len(args) >= 2:
        from pathlib import Path
        import hotword_groups
        out_path = Path(args[1])
        groups = [g.strip() for g in (args[2] if len(args) >= 3 else "").split(",") if g.strip()]
        config = hotword_groups.write_selected(out_path, groups)
        print(f"OK pairs={len(config.pairs)} asr={len(config.asr_terms())}", flush=True)
        return 0
    if args[:1] == ["--download-local-asr"] and len(args) >= 2:
        # Used by the macOS frontend: it runs in the frozen bundle, so the
        # downloader must be reachable through this dispatcher rather than a
        # second copy of the logic in Swift.  Progress goes out as JSONL so the
        # app can drive a determinate bar.
        import json
        from pathlib import Path
        import local_asr_download
        target = Path(args[1])

        def report(done: int, total: int) -> None:
            print(json.dumps({"event": "progress", "done": done, "total": total}),
                  flush=True)

        try:
            info = local_asr_download.download(target=target, progress=report)
        except local_asr_download.DownloadError as exc:
            print(json.dumps({"event": "error", "message": str(exc)}), flush=True)
            return 1
        print(json.dumps({"event": "done", **info}), flush=True)
        return 0
    if args[:1] == ["--supervisor"]:
        import session_supervisor
        return runtime_safety.guard("supervisor", session_supervisor.main, args[1:])
    if args[:1] == ["--verify-local-runtime"]:
        import json
        import local_runtime
        print(json.dumps({"installed": local_runtime.installed(),
                          "errors": local_runtime.import_errors()},
                         ensure_ascii=False), flush=True)
        return 0
    if args[:1] == ["--prepare-local-engine"]:
        # One download for the whole feature: the wheel set plus the weights.
        # Progress is a single stream so the UI can drive one bar.
        import json
        import local_runtime
        target = args[1] if len(args) >= 2 else ""

        def report(label: str, done: int, total: int) -> None:
            print(json.dumps({"event": "progress", "stage": label,
                              "done": done, "total": total}), flush=True)

        try:
            info = local_runtime.setup(report, model_target=target or None)
        except Exception as exc:  # always answer in protocol, never a traceback
            print(json.dumps({"event": "error",
                              "message": f"{type(exc).__name__}: {exc}"[:400]}), flush=True)
            return 1
        print(json.dumps({"event": "done", **info}, ensure_ascii=False), flush=True)
        return 0
    if args[:1] == ["--session-api"] and len(args) >= 2:
        # Bridge for UI code that cannot import Python (currently the macOS
        # Swift app).  Keeps one definition of the settings schema, the
        # normalisation rules and the backend argv instead of a second copy in
        # another language.
        import json
        import session_config

        command = args[1]
        if command == "schema":
            available, reason = session_config.local_engine_available()
            payload = session_config.schema()
            payload["capabilities"] = {"local_engine": available,
                                       "local_engine_reason": reason}
            print(json.dumps(payload, ensure_ascii=False), flush=True)
            return 0
        if command == "argv" and len(args) >= 3:
            raw = json.loads(args[2])
            # A UI that resolved its own device (the macOS single-app tap) passes
            # the final argv value; everything else is derived here.
            override = json.loads(args[4]) if len(args) >= 5 else {}
            normalized = session_config.normalize(raw)
            payload = {
                "ok": normalized.ok,
                "errors": normalized.errors,
                "notes": normalized.notes,
                "settings": normalized.settings,
                "flags": session_config.flag_eligibility(normalized.settings),
                "argv": session_config.build_backend_argv(
                    normalized,
                    audio_arg=str(override.get("audio_arg") or
                                  session_config.audio_device_argument(
                                      str(normalized.settings["audio_device"]))),
                    hotwords_argv=json.loads(args[3]) if len(args) >= 4 else []),
            }
            print(json.dumps(payload, ensure_ascii=False), flush=True)
            return 0 if normalized.ok else 1
        print(json.dumps({"ok": False, "errors": ["unknown session-api command"]}),
              flush=True)
        return 2
    return runtime_safety.guard("backend-main", live_interpreter.main, args)


if __name__ == "__main__":
    raise SystemExit(main())
