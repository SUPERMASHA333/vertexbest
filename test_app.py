import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app import Handler


class AppHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def request(self, action, payload, origin=None):
        headers = {'Content-Type': 'application/json', 'Origin': origin or self.base}
        return Request(self.base + '/api/' + action, data=json.dumps(payload).encode(),
                       headers=headers, method='POST')

    def test_save_and_reopen_scene(self):
        scene = self.root / 'scene.json'
        data = {'server_root': str(self.root / 'server'), 'project_path': str(scene),
                'map': 'de_dust2', 'demo': 'take_1', 'client_app_id': '730'}
        with urlopen(self.request('save', data)) as response:
            self.assertEqual(response.status, 200)
        self.assertTrue(scene.exists())
        with urlopen(self.request('load', {'project_path': str(scene)})) as response:
            self.assertEqual(json.load(response)['project']['demo'], 'take_1')
        with urlopen(self.base) as response:
            self.assertIn('Vertexbest'.encode(), response.read())

    def test_get_rejects_untrusted_host_and_disallows_frames(self):
        with self.assertRaises(HTTPError) as result:
            urlopen(Request(self.base + '/api/status', headers={'Host': 'evil.example'}))
        self.assertEqual(result.exception.code, 403)
        with urlopen(self.base) as response:
            self.assertEqual(response.headers['X-Frame-Options'], 'DENY')
            self.assertEqual(response.headers['Content-Security-Policy'], "frame-ancestors 'none'")

    def test_array_is_not_a_project(self):
        scene = self.root / 'array.json'
        scene.write_text('[]')
        payload = {'server_root': str(self.root / 'server'), 'project_path': str(scene),
                   'map': 'de_dust2', 'demo': 'take_1', 'client_app_id': '730'}
        for action, data in [('load', {'project_path': str(scene)}), ('save', payload)]:
            with self.subTest(action=action), self.assertRaises(HTTPError) as result:
                urlopen(self.request(action, data))
            self.assertEqual(result.exception.code, 400)
            self.assertIn('project', json.load(result.exception)['error'])
        self.assertEqual(scene.read_text(), '[]')

    def test_verify_does_not_save_unsaved_settings(self):
        scene = self.root / 'scene.json'
        payload = {'server_root': str(self.root / 'server'), 'project_path': str(scene),
                   'map': 'de_dust2', 'demo': 'take_1', 'client_app_id': '730'}
        with urlopen(self.request('save', payload)):
            pass
        changed = dict(payload, demo='take_2')
        with self.assertRaises(HTTPError) as result:
            urlopen(self.request('verify', changed))
        self.assertEqual(result.exception.code, 400)
        self.assertEqual(json.loads(scene.read_text())['demo'], 'take_1')

    def test_cross_origin_write_denied(self):
        with self.assertRaises(HTTPError) as result:
            urlopen(self.request('stop', {}, origin='https://example.org'))
        self.assertEqual(result.exception.code, 403)


if __name__ == '__main__':
    unittest.main()
