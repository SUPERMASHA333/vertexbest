import argparse
import contextlib
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path

from probe import HEADER, prepare, verify


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.csgo = self.root / "csgo"
        (self.csgo / "cfg").mkdir(parents=True)
        (self.csgo / "maps").mkdir()
        (self.csgo / "maps" / "de_dust2.bsp").touch()
        self.project = self.root / "scene.json"
        self.args = argparse.Namespace(csgo_dir=self.csgo, project=self.project,
                                       map="de_dust2", demo="vertexbest_probe")

    def test_prepare_and_verify_source1_header(self):
        with contextlib.redirect_stdout(io.StringIO()):
            prepare(self.args)
            prepare(self.args)
        self.assertEqual(json.loads(self.project.read_text())["map"], "de_dust2")
        self.assertIn("tv_enable 1", (self.csgo / "cfg/vertexbest_probe_setup.cfg").read_text())
        self.assertIn("bot_add_ct", (self.csgo / "cfg/vertexbest_probe_record.cfg").read_text())
        pad = lambda s: s.ljust(260, b"\0")
        header = HEADER.pack(b"HL2DEMO\0", 4, 13700, pad(b"server"), pad(b"player"),
                             pad(b"de_dust2"), pad(b"csgo"), 10.0, 640, 640, 4)
        (self.csgo / "vertexbest_probe.dem").write_bytes(header + b"payload")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            verify(argparse.Namespace(project=self.project))
        self.assertIn('"ticks": 640', output.getvalue())

    def test_prepare_does_not_overwrite_configs(self):
        (self.csgo / "cfg/vertexbest_probe_setup.cfg").write_text("my settings")
        with self.assertRaises(FileExistsError):
            prepare(self.args)
        self.assertFalse(self.project.exists())

    def test_prepare_rejects_project_on_config_path(self):
        self.args.project = self.csgo / "cfg/vertexbest_probe_record.cfg"
        with self.assertRaisesRegex(ValueError, "conflicts"):
            prepare(self.args)
        self.assertFalse(self.args.project.exists())

    def test_verify_rejects_nonfinite_duration(self):
        with contextlib.redirect_stdout(io.StringIO()):
            prepare(self.args)
        pad = lambda s: s.ljust(260, b"\0")
        for seconds in (float("nan"), float("inf")):
            header = HEADER.pack(b"HL2DEMO\0", 4, 13700, pad(b"server"), pad(b"player"),
                                 pad(b"de_dust2"), pad(b"csgo"), seconds, 640, 640, 4)
            (self.csgo / "vertexbest_probe.dem").write_bytes(header + b"payload")
            with self.assertRaisesRegex(ValueError, "invalid playback"):
                verify(argparse.Namespace(project=self.project))

    def test_verify_rejects_truncated_demo(self):
        with contextlib.redirect_stdout(io.StringIO()):
            prepare(self.args)
        (self.csgo / "vertexbest_probe.dem").write_bytes(b"HL2DEMO\0")
        with self.assertRaisesRegex(ValueError, "Truncated"):
            verify(argparse.Namespace(project=self.project))


if __name__ == "__main__":
    unittest.main()
