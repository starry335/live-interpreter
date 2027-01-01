# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

import sys as _sys

#: The build helper lives next to this spec, but PyInstaller does not put the
#: spec's directory on sys.path.
_sys.path.insert(0, SPECPATH)

import pyinstaller_local_runtime

#: The local runtime's stdlib closure; see the helper's docstring.
local_runtime_hiddenimports = pyinstaller_local_runtime.stdlib_hiddenimports(verbose=True)

ROOT = Path(SPECPATH)

a = Analysis(
    ['live_interpreter_backend.py'],
    pathex=[str(ROOT)],
    binaries=[],
    datas=collect_data_files('certifi') + [
        (str(ROOT / 'hotwords' / 'yumemita_bangdream_strict.txt'), 'hotwords'),
        (str(ROOT / 'hotwords' / 'yumemita_bangdream.txt'), 'hotwords'),
        (str(ROOT / 'hotwords' / 'yumemita_background.md'), 'hotwords'),
    ],
    hiddenimports=[
        'certifi',
        'websocket',
        'hotwords',
        'hotword_groups',
        'hotword_memory',
        'hotword_taxonomy',
        'hotword_candidates',
        'hotword_tagger',
        'runtime_safety',
        'transcript_export',
        'overlay_style',
        'alpha_subtitle_window',
        'app_icons',
        'subtitle_lines',
        'subtitle_units',
        'subtitle_view',
        'subtitle_appearance',
        'asr_fallback',
        'asr_consensus',
        'dual_asr',
        'qwen_asr_stream_worker',
        'qwen_livetranslate_worker',
        'paraformer_mt_worker',
        'gummy_realtime_worker',
        'haas_local_worker',
        'local_runtime',
        'local_asr_download',
        'session_config',
        'session_supervisor',
        'engine_pairing',
        'decision_gate',
        'stages',
        'pipeline',
        'chunk_committer',
        'chunk_decision',
        'core_name_decision',
        'name_decision',
        'name_decision_graph',
        'pronunciation_evidence',
        'launcher_settings',
        # The on-demand runtime is unpacked next to the app, so PyInstaller
        # cannot see what torch/soundfile import.  Without these stdlib pieces
        # the frozen loader reports "No module named 'glob'" and the local
        # engine never starts (found via --verify-local-runtime).
        'glob',
        'ctypes.util',
        'ctypes',
        'numbers',
        'copyreg',
        'pickle',
        'email',
        'email.mime',
        'xml',
        'xml.etree.ElementTree',
        'shlex',
        'tempfile',
        *local_runtime_hiddenimports,
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['funasr', 'torch', 'transformers', 'numpy', 'soundfile',
              'sentencepiece', 'safetensors', 'tkinter', '_tkinter',
              'matplotlib', 'PIL'],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    name='LiveInterpreterBackend',
    exclude_binaries=True,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='LiveInterpreterBackend',
)
