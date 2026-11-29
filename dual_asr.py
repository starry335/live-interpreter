"""Continuous secondary ASR stream (unbiased) for dual-ASR.

A lightweight Qwen-Audio-3.1 streaming client that runs *alongside* the primary
worker on the same PCM frames.  It has no instant vocabulary and no context, so
its transcript is an unbiased second opinion used by ``asr_consensus``.

This class intentionally does not share the primary worker's translation,
watchdog, fallback or draft machinery: it only feeds audio and stores finals.
"""
from __future__ import annotations

import json
import os
import socket
import ssl
import sys
import threading
import time
import uuid
from typing import Dict, List, Optional

import websocket  # websocket-client

import asr_consensus

QWEN_MODEL = "qwen-audio-3.1-asr-flash-streaming"


class SecondaryQwenAsr:
    def __init__(self, websocket_url: str, api_key: str,
                 model: str = QWEN_MODEL, max_end_silence: int = 500,
                 language: str = "ja", timeout: float = 10.0,
                 cert_path: Optional[str] = None, vad_model: Optional[str] = None,
                 multi_threshold: bool = True):
        self.url = websocket_url
        self.api_key = api_key
        self.model = model
        self.max_end_silence = max(200, min(6000, int(max_end_silence)))
        self.language = language
        self.timeout = timeout
        self.cert_path = cert_path
        self.vad_model = vad_model
        self.multi_threshold = bool(multi_threshold)
        self.ws = None
        self.task_id = ""
        self.ready = threading.Event()
        self.finished = threading.Event()
        self.failed = threading.Event()
        self.error = ""
        self._lock = threading.Lock()
        self._finals: List[asr_consensus.Hypothesis] = []
        self._receiver: Optional[threading.Thread] = None
        self._enabled = False

    # -- lifecycle ------------------------------------------------------------
    def start(self) -> bool:
        try:
            self.task_id = uuid.uuid4().hex
            self.ws = self._new_socket()
            self.ws.send(json.dumps(self._task_request(), ensure_ascii=False))
            if not self.ready.wait(timeout=20) or self.failed.is_set():
                self.close()
                return False
            self._enabled = True
            return True
        except Exception as exc:  # noqa: BLE001
            self.error = f"{type(exc).__name__}: {exc}"[:200]
            self.close()
            return False

    def _new_socket(self):
        sslopt = {}
        if self.cert_path:
            sslopt = {"ca_certs": self.cert_path, "cert_reqs": ssl.CERT_REQUIRED}
        ws = websocket.create_connection(
            self.url,
            header=[f"Authorization: Bearer {self.api_key}",
                    "User-Agent: LiveInterpreter/1.0"],
            timeout=self.timeout,
            enable_multithread=True,
            sockopt=[(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)],
            sslopt=sslopt,
        )
        ws.settimeout(self.timeout)
        self._receiver = threading.Thread(target=self._receive_loop, args=(ws,),
                                          name="dual-asr-receiver", daemon=True)
        self._receiver.start()
        return ws

    def _task_request(self) -> Dict[str, object]:
        parameters = {
            "format": "pcm",
            "sample_rate": 16000,
            "max_sentence_silence": self.max_end_silence,
            "multi_threshold_mode_enabled": self.multi_threshold,
            "heartbeat": True,
        }
        if self.vad_model:
            parameters["vad_model"] = self.vad_model
        if self.language and self.language != "auto":
            parameters["language_hints"] = [self.language]
        return {
            "header": {"action": "run-task", "task_id": self.task_id, "streaming": "duplex"},
            "payload": {
                "task_group": "audio", "task": "asr", "function": "recognition",
                "model": self.model, "parameters": parameters, "input": {},
            },
        }

    def send_audio(self, data: bytes) -> None:
        if not self._enabled or self.ws is None or not data:
            return
        try:
            self.ws.send_binary(data)
        except Exception as exc:  # noqa: BLE001
            self.error = f"{type(exc).__name__}: {exc}"[:200]
            self.failed.set()
            self._enabled = False

    def close(self) -> None:
        self._enabled = False
        ws = self.ws
        self.ws = None
        if ws is not None:
            try:
                if self.ready.is_set() and not self.finished.is_set():
                    ws.send(json.dumps({
                        "header": {"action": "finish-task", "task_id": self.task_id,
                                   "streaming": "duplex"},
                        "payload": {"input": {}},
                    }))
                    self.finished.wait(timeout=3)
            except Exception:  # noqa: BLE001
                pass
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass

    # -- receiver -------------------------------------------------------------
    def _receive_loop(self, ws) -> None:
        while not self.finished.is_set():
            try:
                raw = ws.recv()
            except websocket.WebSocketTimeoutException:
                continue
            except Exception as exc:  # noqa: BLE001
                if not self.finished.is_set():
                    self.error = f"{type(exc).__name__}: {exc}"[:200]
                    self.failed.set()
                    self.finished.set()
                    self.ready.set()
                return
            if not raw:
                continue
            try:
                message = json.loads(raw)
            except Exception:  # noqa: BLE001
                continue
            header = message.get("header") or {}
            event = header.get("event") or ""
            if os.environ.get("DUAL_ASR_DEBUG"):
                print("secondary message", event, header, file=sys.stderr, flush=True)
            if event == "task-started":
                self.ready.set()
                continue
            if event in {"task-finished", "task-failed"}:
                if event == "task-failed":
                    self.error = str(header.get("error_message") or "secondary ASR failed")[:200]
                    self.failed.set()
                self.finished.set()
                self.ready.set()
                return
            if event in {"result", "result-generated"}:
                self._handle_result(message)

    def _handle_result(self, message: Dict[str, object]) -> None:
        payload = message.get("payload") or {}
        output = payload.get("output") or {}
        sentence = output.get("sentence") or {}
        if sentence.get("heartbeat"):
            return
        text = str(sentence.get("text") or "").strip()
        if not text:
            return
        try:
            begin = float(sentence.get("begin_time") or 0.0)
            end = float(sentence.get("end_time") or 0.0)
        except (TypeError, ValueError):
            return
        if not sentence.get("sentence_end"):
            return
        with self._lock:
            self._finals.append(asr_consensus.Hypothesis(
                text=text, begin=begin, end=end, engine="secondary"))
            del self._finals[:-64]

    # -- query ---------------------------------------------------------------
    def hypotheses(self) -> List[asr_consensus.Hypothesis]:
        with self._lock:
            return list(self._finals)

    def wait_for_hypotheses(self, primary: asr_consensus.Hypothesis,
                            timeout_ms: float = 800) -> List[asr_consensus.Hypothesis]:
        deadline = time.monotonic() + max(0.0, timeout_ms / 1000.0)
        while True:
            matched = asr_consensus.find_secondary(primary, self.hypotheses())
            if matched:
                return matched
            if time.monotonic() >= deadline or self.failed.is_set() or self.finished.is_set():
                return []
            time.sleep(0.02)
