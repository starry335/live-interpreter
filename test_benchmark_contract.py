import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class BenchmarkContractTests(unittest.TestCase):
    def test_public_entry_points_exist(self):
        for relative in (
            "bench/README.md",
            "bench/download_data.py",
            "bench/dataset/skill/scripts/eval_stream.py",
            "bench/dataset/skill/docs/GOLD03.md",
            "bench/eval/run_profile.py",
            "tools/replay_stream.py",
            "docs/BENCHMARK_V03.md",
        ):
            self.assertTrue((ROOT / relative).exists(), relative)

    def test_profiles_are_relocatable(self):
        files = list((ROOT / "bench" / "profiles").glob("*.json"))
        self.assertGreaterEqual(len(files), 3)
        for path in files:
            profile = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(profile["worker"], "qwen_asr_stream_worker.py", path.name)
            self.assertNotIn("python", profile, path.name)
            self.assertNotIn("eval_python", profile, path.name)
            for arg in profile.get("args", []):
                self.assertNotIn("D:\\", str(arg), path.name)
                self.assertNotIn("D:/", str(arg), path.name)

    def test_large_data_is_not_committed(self):
        for pattern in ("**/*.wav", "**/*.m4a", "**/*.pcm",):
            self.assertEqual(list((ROOT / "bench").glob(pattern)), [], pattern)


if __name__ == "__main__":
    unittest.main()
