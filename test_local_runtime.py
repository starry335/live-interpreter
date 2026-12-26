"""Wheel resolution and isolation for the on-demand local runtime.

The runtime is installed next to the app's data, never into the interpreter's
site-packages, so a torch that already exists on the machine is neither used nor
modified. These tests pin the wheel-selection rules that decide what gets
downloaded for each platform, and the isolation guarantees.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import local_runtime as runtime

ROOT = Path(__file__).resolve().parent


class TagRankTests(unittest.TestCase):
    def test_exact_cpython_tag_wins(self):
        name = f"torch-2.16.0-cp{sys.version_info.major}{sys.version_info.minor}"
        self.assertEqual(
            runtime._tag_rank(f"{name}-cp{sys.version_info.major}{sys.version_info.minor}"
                              "-macosx_14_0_arm64.whl"), 3)

    def test_stable_abi_wheel_is_accepted_when_it_is_older(self):
        # safetensors publishes cp310-abi3 wheels that work on 3.10 and newer.
        # One minor version older, so it is a genuine "older abi3" case rather
        # than an exact match (which correctly ranks higher).
        abi = f"cp{sys.version_info.major}{max(0, sys.version_info.minor - 1)}"
        self.assertEqual(
            runtime._tag_rank(f"safetensors-0.8.0-{abi}-abi3-macosx_11_0_arm64.whl"), 2)

    def test_stable_abi_wheel_from_the_future_is_rejected(self):
        future = sys.version_info.minor + 1
        self.assertIsNone(
            runtime._tag_rank(f"x-0.1-cp3{future}-abi3-macosx_11_0_arm64.whl"))

    def test_platform_pure_wheel_beats_the_generic_one(self):
        # soundfile ships libsndfile only in the platform wheel; picking the
        # generic wheel produces an engine that dies on import.
        self.assertGreater(
            runtime._tag_rank("soundfile-0.14.0-py2.py3-none-macosx_11_0_arm64.whl"),
            runtime._tag_rank("soundfile-0.14.0-py3-none-any.whl"))

    def test_plain_python_wheel_is_still_usable(self):
        self.assertEqual(runtime._tag_rank("filelock-4.7.0-py3-none-any.whl"), 1)


class PlatformTests(unittest.TestCase):
    def test_generic_wheels_are_platform_independent(self):
        self.assertTrue(runtime._platform_ok("filelock-4.7.0-py3-none-any.whl"))

    def test_macos_wheels_match_the_running_architecture(self):
        machine = runtime.platform.machine().lower()
        arm = runtime._platform_ok("numpy-2.5.5-cp312-cp312-macosx_11_0_arm64.whl")
        self.assertEqual(arm, sys.platform == "darwin" and machine in ("arm64", "aarch64"))

    def test_windows_wheels_are_rejected_on_posix(self):
        if os.name == "nt":
            self.skipTest("running on Windows")
        self.assertFalse(runtime._platform_ok("torch-2.16.0-cp312-cp312-win_amd64.whl"))

    def test_64bit_windows_rejects_win32_wheels(self):
        with mock.patch.object(sys, "platform", "win32"), \
             mock.patch.object(runtime.os, "name", "nt"), \
             mock.patch.object(sys, "maxsize", 2**63 - 1):
            self.assertTrue(runtime._platform_ok("numpy-2.5.5-cp313-cp313-win_amd64.whl"))
            self.assertFalse(runtime._platform_ok("numpy-2.5.5-cp313-cp313-win32.whl"))

    def test_free_threaded_wheel_is_rejected(self):
        tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
        self.assertIsNone(runtime._tag_rank(f"numpy-2.5.5-{tag}-{tag}t-win_amd64.whl"))
        self.assertEqual(runtime._tag_rank(f"numpy-2.5.5-{tag}-{tag}-win_amd64.whl"), 3)

    def test_hf_scripts_are_pinned_with_sha256(self):
        self.assertEqual(len(runtime.HF_REVISION), 40)
        self.assertIn("{rev}", runtime.HF_URL)
        for name in runtime.HF_FILES:
            self.assertEqual(len(runtime.HF_FILE_SHA256[name]), 64)

    def test_pyinstaller_fallback_includes_sysconfig(self):
        import ctypes.util  # noqa: F401 - ensure already in sys.modules
        import pyinstaller_local_runtime
        self.assertIn("sysconfig", pyinstaller_local_runtime.FALLBACK)
        self.assertIn("ctypes.util", pyinstaller_local_runtime.FALLBACK)
        self.assertIn("asyncio", pyinstaller_local_runtime.FALLBACK)
        hi = pyinstaller_local_runtime.stdlib_hiddenimports(verbose=False)
        self.assertIn("ctypes.util", hi)
        self.assertIn("sysconfig", hi)


class SelectionTests(unittest.TestCase):
    def test_select_wheel_raises_when_nothing_fits(self):
        with self.assertRaises(runtime.RuntimeError_):
            runtime.select_wheel([{"filename": "torch-2.16.0-cp399-cp399-win_amd64.whl",
                                   "url": "x"}], "torch")

    def test_select_wheel_ignores_yanked_files(self):
        tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
        platform_tag = "win_amd64" if os.name == "nt" else "macosx_11_0_arm64"
        files = [{"filename": f"torch-2.16.0-{tag}-{tag}-{platform_tag}.whl",
                  "url": "yanked", "yanked": True}]
        with mock.patch.object(runtime, "_platform_ok", return_value=True):
            with self.assertRaises(runtime.RuntimeError_):
                runtime.select_wheel(files, "torch")

    def test_missing_runtime_reports_none(self):
        with mock.patch.object(runtime, "runtime_dir",
                               return_value=Path("/nonexistent/runtime")):
            self.assertIsNone(runtime.ensure_path())
            self.assertFalse(runtime.installed())


class IsolationTests(unittest.TestCase):
    def test_ensure_path_puts_the_runtime_first(self):
        with mock.patch.object(Path, "is_file", return_value=True):
            directory = runtime.ensure_path()
        self.assertIsNotNone(directory)
        self.assertEqual(sys.path[0], str(directory))
        sys.path.pop(0)

    def test_runtime_dir_is_per_platform_and_python(self):
        name = runtime.runtime_dir().name
        self.assertIn(sys.platform, name)
        self.assertIn(f"py{sys.version_info.major}{sys.version_info.minor}", name)

    def test_runtime_never_targets_site_packages(self):
        # The isolation guarantee: the install root lives under the app's data
        # directory, not inside any interpreter's site-packages.
        import site
        directory = runtime.runtime_dir()
        for candidate in site.getsitepackages() if hasattr(site, "getsitepackages") else []:
            self.assertNotIn(str(candidate), str(directory))


if __name__ == "__main__":
    unittest.main()
