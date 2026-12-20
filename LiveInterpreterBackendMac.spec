# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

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
        'runtime_safety',
        'overlay_style',
        'alpha_subtitle_window',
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
        'chunk_committer',
        'chunk_decision',
        'core_name_decision',
        'name_decision',
        'name_decision_graph',
        'pronunciation_evidence',
        'launcher_settings',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['funasr', 'torch', 'transformers', 'tkinter', '_tkinter', 'matplotlib', 'PIL'],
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
