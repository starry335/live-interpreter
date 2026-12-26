"""PyInstaller helper: the standard-library modules the local runtime needs.

The local recogniser's packages (torch, soundfile, ...) are NOT bundled -- they
are unpacked on demand into the app's data directory.  PyInstaller therefore
cannot see what they import, and it prunes the standard library accordingly: the
frozen loader then fails with "No module named 'glob'" / "'difftime'" one module
at a time (found with ``LiveInterpreterBackend --verify-local-runtime``).

Rather than chase that tail by hand, compute the closure at build time from the
runtime that is installed in the build environment, and feed it to
``hiddenimports``.  When the runtime is absent the helper returns a small static
list so the build still succeeds; ``--verify-local-runtime`` reports any gap.
"""
from __future__ import annotations

import sys
import sysconfig
from typing import List

#: Modules PyInstaller manages itself; listing them can break the bootstrap.
_SKIP = (
    "_frozen_importlib",
    "_frozen_importlib_external",
    "encodings",
    "site",
    "zipimport",
    "importlib._bootstrap",
    "importlib._bootstrap_external",
)

#: Enough for a cold start when the build machine has no runtime installed.
#: Computed from importing torch/soundfile/numpy/sentencepiece/safetensors on
#: Python 3.13 (including Windows-only ``sysconfig`` used by both torch and
#: soundfile's libsndfile loader).
FALLBACK = (
    "abc", "argparse", "ast", "asyncio", "bisect", "bz2", "cmath",
    "concurrent", "concurrent.futures", "contextvars", "copy", "copyreg",
    "csv", "ctypes", "ctypes.util", "dataclasses", "datetime", "difflib",
    "dis", "email", "email.mime", "enum", "fnmatch", "gettext", "glob",
    "graphlib", "gzip", "hashlib", "importlib.util", "inspect", "ipaddress",
    "json", "logging", "lzma", "numbers", "opcode", "pathlib", "pickle",
    "pickletools", "pkgutil", "platform", "pprint", "queue", "quopri",
    "random", "runpy", "selectors", "shlex", "shutil", "socket", "ssl",
    "subprocess", "sysconfig", "tarfile", "tempfile", "textwrap", "timeit",
    "token", "tokenize", "traceback", "typing", "unittest", "unittest.mock",
    "urllib", "uuid", "warnings", "weakref", "winreg", "zipfile",
)

#: The packages whose imports we need to cover.
_RUNTIME_MODULES = ("torch", "soundfile", "numpy", "sentencepiece", "safetensors")


def stdlib_hiddenimports(verbose: bool = False) -> List[str]:
    try:
        import local_runtime  # noqa: WPS433 - build-time helper
    except Exception:
        return list(FALLBACK)
    saved_sys_path = list(sys.path)
    try:
        try:
            local_runtime.ensure_path()
        except Exception:
            return list(FALLBACK)

        before = set(sys.modules)
        loaded = []
        for name in _RUNTIME_MODULES:
            try:
                __import__(name)
                loaded.append(name)
            except Exception as exc:  # a partial runtime is still useful
                if verbose:
                    print(f"[hiddenimports] {name} unavailable: {exc}")
        if not loaded:
            return list(FALLBACK)

        stdlib = sysconfig.get_paths()["stdlib"]
        names = set()
        for name in set(sys.modules) - before:
            module = sys.modules.get(name)
            path = getattr(module, "__file__", None) or ""
            if not path.startswith(stdlib) or "site-packages" in path:
                continue
            if any(name == skip or name.startswith(skip + ".") for skip in _SKIP):
                continue
            names.add(name)
        names.update(FALLBACK)
        if verbose:
            print(f"[hiddenimports] {len(names)} stdlib modules from {', '.join(loaded)}")
        return sorted(names)
    finally:
        # Never leave the on-demand local-runtime directory on sys.path while
        # PyInstaller runs Analysis, or numpy/soundfile/safetensors leak into
        # the frozen bundle.
        sys.path[:] = saved_sys_path