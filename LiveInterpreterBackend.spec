# -*- mode: python ; coding: utf-8 -*-

import sys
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
ANACONDA_BIN = Path(sys.base_prefix) / 'Library' / 'bin'


a = Analysis(
    ['live_interpreter_backend.py'],
    pathex=[str(ROOT)],
    binaries=[],
    datas=collect_data_files('certifi') + [
        (str(ROOT / 'hotwords' / 'yumemita_bangdream_strict.txt'), 'hotwords'),
        (str(ROOT / 'hotwords' / 'yumemita_bangdream.txt'), 'hotwords'),
        (str(ROOT / 'hotwords' / 'yumemita_background.md'), 'hotwords'),
        (str(ROOT / 'tools' / 'ProcessAudio.exe'), 'tools'),
    ],
    hiddenimports=['certifi', 'websocket', 'tkinter', 'tkinter.font', 'hotwords',
                   'hotword_groups', 'hotword_memory', 'hotword_taxonomy', 'hotword_candidates', 'hotword_tagger',
                   'runtime_safety', 'transcript_export', 'overlay_style', 'alpha_subtitle_window', 'app_icons', 'subtitle_lines',
                   'subtitle_units', 'subtitle_view', 'subtitle_appearance',
                   'asr_fallback', 'asr_consensus', 'dual_asr',
                   'qwen_asr_stream_worker', 'qwen_livetranslate_worker',
                   'paraformer_mt_worker', 'gummy_realtime_worker', 'haas_local_worker',
                   'local_runtime', 'local_asr_download',
                   'session_config', 'session_supervisor', 'engine_pairing',
                   'decision_gate', 'stages', 'pipeline', 'launcher_settings',
                   'chunk_committer', 'chunk_decision',
                   'core_name_decision', 'name_decision', 'name_decision_graph',
                   'pronunciation_evidence', *local_runtime_hiddenimports],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['funasr', 'torch', 'transformers', 'numpy', 'soundfile', 'sentencepiece', 'safetensors'],
    noarchive=False,
    optimize=0,
)

if (ANACONDA_BIN / 'tcl86t.dll').exists() and (ANACONDA_BIN / 'tk86t.dll').exists():
    a.binaries = [
        item for item in a.binaries
        if item[0].lower() not in {'tcl86t.dll', 'tk86t.dll'}
    ]
    a.binaries += [
        ('tcl86t.dll', str(ANACONDA_BIN / 'tcl86t.dll'), 'BINARY'),
        ('tk86t.dll', str(ANACONDA_BIN / 'tk86t.dll'), 'BINARY'),
    ]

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
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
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
    upx=True,
    upx_exclude=[],
    name='LiveInterpreterBackend',
)
