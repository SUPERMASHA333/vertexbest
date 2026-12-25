import argparse
import contextlib
import json
import os
import subprocess
import sys
import time
import socketserver
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from app import demo_info, save_project
from director import Director, RconError, rcon
from probe import HEADER


class FakeRcon(socketserver.BaseRequestHandler):
    def handle(self):
        def receive():
            size = struct.unpack('<i', self.request.recv(4))[0]
            data = b''
            while len(data) < size:
                data += self.request.recv(size - len(data))
            return struct.unpack('<ii', data[:8]), data[8:-2]

        def reply(request_id, kind, content=b''):
            body = struct.pack('<ii', request_id, kind) + content + b'\0\0'
            self.request.sendall(struct.pack('<i', len(body)) + body)

        (_, kind), password = receive()
        assert kind == 3 and password == b'local-secret'
        reply(1, 0)
        reply(1, 2)
        (_, kind), command = receive()
        assert kind == 2 and command == b'status'
        reply(2, 0, b'hostname: local\n')
        (_, kind), marker = receive()
        assert kind == 2 and marker == b''
        reply(3, 0)


class FakeProcess:
    pid = 12
    returncode = None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.returncode = 0
        return 0

    def terminate(self):
        self.returncode = -15


class DirectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'csgo' / 'cfg').mkdir(parents=True)
        (self.root / 'srcds_run').touch()

    def test_source_rcon_auth_and_command(self):
        with socketserver.TCPServer(('127.0.0.1', 0), FakeRcon) as server:
            worker = threading.Thread(target=server.handle_request)
            worker.start()
            self.assertIn('hostname: local', rcon(server.server_address[1], 'local-secret', 'status'))
            worker.join(timeout=3)

    @patch('director.subprocess.Popen', return_value=FakeProcess())
    def test_start_enables_gotv_before_map_and_refuses_old_demo(self, popen):
        controller = Director()
        controller.start(self.root, 'de_dust2', 'take_1')
        args = popen.call_args.args[0]
        self.assertLess(args.index('+tv_enable'), args.index('+map'))
        if sys.platform != 'win32':
            self.assertIn('-norestart', args)
        self.assertIn('127.0.0.1', args)
        (self.root / 'csgo' / 'take_1.dem').write_bytes(b'old')
        with self.assertRaises(FileExistsError):
            controller.record()

    @patch('director.subprocess.Popen', return_value=FakeProcess())
    @patch('director.rcon', return_value='ok')
    def test_record_stop_and_verify(self, fake_rcon, popen):
        controller = Director()
        controller.start(self.root, 'de_dust2', 'take_1')
        controller.record()
        self.assertTrue(controller.recording)
        pad = lambda v: v.ljust(260, b'\0')
        data = HEADER.pack(b'HL2DEMO\0', 4, 13700, pad(b'local'), pad(b'player'),
                           pad(b'de_dust2'), pad(b'csgo'), 3.0, 192, 192, 2)
        (self.root / 'csgo' / 'take_1.dem').write_bytes(data)
        self.assertTrue(controller.stop_record().endswith('take_1.dem'))
        project = save_project({'server_root': str(self.root), 'map': 'de_dust2',
                                'demo': 'take_1', 'client_app_id': '730',
                                'project_path': str(self.root.parent / (self.root.name + '.json'))})
        self.addCleanup((self.root.parent / (self.root.name + '.json')).unlink, missing_ok=True)
        self.assertEqual(demo_info(project)['ticks'], 192)

    @patch('director.subprocess.Popen', return_value=FakeProcess())
    def test_refuses_mismatched_client_version(self, popen):
        (self.root / 'csgo' / 'steam.inf').write_text('appID=730\n')
        with self.assertRaisesRegex(ValueError, 'App ID'):
            Director().start(self.root, 'de_dust2', 'take_1', client_app_id=4465480)
        popen.assert_not_called()

    @unittest.skipIf(sys.platform == 'win32', 'POSIX process groups only')
    def test_stop_terminates_server_child_if_rcon_is_unavailable(self):
        # A wrapper launches a child that ignores normal termination.
        child_pid = self.root / 'child.pid'
        wrapper = self.root / 'wrapper.py'
        wrapper.write_text("import subprocess,sys\n"
                           "p=subprocess.Popen([sys.executable,'-c',"
                           "'import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(60)'])\n"
                           "open(sys.argv[1],'w').write(str(p.pid))\n"
                           "p.wait()\n")
        process = subprocess.Popen([sys.executable, str(wrapper), str(child_pid)],
                                   start_new_session=True)
        self.addCleanup(lambda: os.killpg(process.pid, 9) if process.poll() is None else None)
        for _ in range(100):
            if child_pid.exists():
                break
            time.sleep(.01)
        self.assertTrue(child_pid.exists())
        controller = Director()
        controller.process = process
        controller.command = lambda _: (_ for _ in ()).throw(OSError('no RCON'))
        controller.stop()
        self.assertIsNotNone(process.poll())
        # Child may be a zombie briefly, but must no longer execute.
        child_stat = Path(f'/proc/{child_pid.read_text()}/stat')
        if child_stat.exists():
            self.assertEqual(child_stat.read_text().split()[2], 'Z')

    def test_project_cannot_overwrite_unrelated_json(self):
        path = self.root.parent / (self.root.name + '.json')
        path.write_text('{"schema_version":1,"server_root":"other"}')
        self.addCleanup(path.unlink, missing_ok=True)
        with self.assertRaisesRegex(ValueError, 'Refusing'):
            save_project({'server_root': str(self.root), 'map': 'de_dust2',
                          'demo': 'take_1', 'client_app_id': '730', 'project_path': str(path)})


if __name__ == '__main__':
    unittest.main()
