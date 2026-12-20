"""The Tk shell (the Windows frontend) must start on the shared contract.

macOS can run Tk, so this exercises the shell that ships on Windows: it builds
its widgets, seeds them from session_config, and derives the backup pairing from
engine_pairing. A headless run keeps the window withdrawn; nothing is shown and
no backend is started.
"""
import os
import pathlib
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("LIVE_INTERPRETER_NO_BACKEND", "1")


class TkShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import tkinter  # noqa: F401
        except Exception as exc:  # pragma: no cover - depends on the machine
            raise unittest.SkipTest(f"tkinter unavailable: {exc}")
        import live_interpreter_launcher as launcher
        import launcher_settings

        # A fresh install: point the shell at a temporary app-data directory so
        # the developer's own saved settings cannot decide what this asserts.
        cls.temp = tempfile.TemporaryDirectory()
        cls.launcher_module = launcher
        try:
            # Patch only while the shell resolves its paths, so the substitution
            # cannot leak into another test module through the shared module.
            with mock.patch.object(launcher_settings, "app_data_dir",
                                   lambda: pathlib.Path(cls.temp.name)):
                cls.app = launcher.Launcher()
        except Exception as exc:  # pragma: no cover - no display
            raise unittest.SkipTest(f"Tk cannot open a display here: {exc}")
        cls.app.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.app.root.destroy()
        except Exception:
            pass
        try:
            cls.temp.cleanup()
        except Exception:
            pass

    def test_it_seeds_the_product_defaults(self):
        import session_config
        self.assertEqual(self.app.asr_engine.get(), session_config.DEFAULT_ENGINE)
        self.assertEqual(self.app.mt_model.get(), "qwen3.8-max")
        self.assertTrue(self.app.asr_backup.get())

    def test_its_engine_choices_are_the_published_ones(self):
        import engine_pairing
        self.assertEqual(tuple(self.launcher_module.MAIN_ENGINE_CHOICES),
                         tuple(engine_pairing.main_choices()))

    def test_it_derives_the_backup_pairing_from_the_shared_rule(self):
        import engine_pairing
        options = engine_pairing.backup_options("qwen3.1-audio",
                                                self.launcher_module.MAIN_ENGINE_CHOICES)
        self.assertEqual(options, ["paraformer-mt", "local-asr"])
        # A local main has no legal backup, so the shell must offer none.
        self.assertEqual(engine_pairing.backup_options(
            "local-asr", self.launcher_module.MAIN_ENGINE_CHOICES), [])


if __name__ == "__main__":
    unittest.main()


class LocalEngineDownloadWindowTests(unittest.TestCase):
    """The Tk download window must exist: the installer polls its attributes.

    The call site shipped without the method -- the launcher raised
    AttributeError the moment a Windows user without the local runtime clicked
    "安装本地识别引擎", which is the only way to get that engine on Windows.
    """

    @classmethod
    def setUpClass(cls):
        try:
            import tkinter  # noqa: F401
        except Exception as exc:  # pragma: no cover
            raise unittest.SkipTest(f"tkinter unavailable: {exc}")
        import live_interpreter_launcher as launcher
        import launcher_settings
        cls.launcher = launcher
        cls._tmp = tempfile.TemporaryDirectory()
        try:
            with mock.patch.object(launcher_settings, "app_data_dir",
                                   lambda: pathlib.Path(cls._tmp.name)):
                cls.app = launcher.Launcher()
        except Exception as exc:  # pragma: no cover
            raise unittest.SkipTest(f"Tk cannot open a display here: {exc}")
        cls.app.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.app.root.destroy()
        except Exception:
            pass
        cls._tmp.cleanup()

    def test_the_window_exposes_the_attributes_the_installer_polls(self):
        window = self.app._open_download_window(pathlib.Path("/tmp/li-install"))
        try:
            for attribute in ("bar", "status", "close_button"):
                self.assertTrue(hasattr(window, attribute), attribute)
            self.assertEqual(str(window.close_button["state"]), "disabled")
        finally:
            window.destroy()

    def test_every_widget_attribute_used_by_the_installer_exists(self):
        source = (pathlib.Path(__file__).resolve().parent
                  / "live_interpreter_launcher.py").read_text(encoding="utf-8")
        install = source[source.index("def prepare_local_engine(self)"):
                         source.index("def prepare_local_engine(self)") + 2600]
        for attribute in ("bar", "status", "close_button"):
            self.assertIn(f"window.{attribute}", install)
        self.assertIn("def _open_download_window", source)
