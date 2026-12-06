"""Tern's link proxy: a page loaded through another loopback port pairs and works; nothing else gets in that way."""
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'idea/scripts'
sys.path.insert(0, str(SCRIPTS))
import idea_launch as launch
from idea_runtime import Runtime


class Forwarder:
    """Copies bytes unchanged between a fresh loopback port and the service, as Tern's window proxy does."""

    def __init__(self, target):
        self.target = target
        self.listener = socket.create_server(('127.0.0.1', 0))
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            upstream = socket.create_connection(('127.0.0.1', self.target))
            for a, b in ((client, upstream), (upstream, client)):
                threading.Thread(target=self._pipe, args=(a, b), daemon=True).start()

    @staticmethod
    def _pipe(source, sink):
        try:
            while data := source.recv(65536):
                sink.sendall(data)
        except OSError:
            pass
        finally:
            for s in (source, sink):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def close(self):
        self.listener.close()


@unittest.skipUnless(os.name == 'posix', 'owner runtime is POSIX')
class TernProxyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Path(self.temp.name) / 'ideas'
        self.root = Path(self.temp.name) / 'private'
        self.workspace = Path(self.temp.name) / 'workspace'
        self.workspace.mkdir()
        self.client = Runtime(self.store, self.root)
        self.children = []
        self.addCleanup(self.cleanup)
        self.opened = launch.open_session(self.store, self.root, spawn=self.spawn)
        self.port = int(self.opened['origin'].rstrip('/').rsplit(':', 1)[1])
        self.proxy = Forwarder(self.port)
        self.addCleanup(self.proxy.close)
        self.host = '127.0.0.1:%d' % self.proxy.port
        self.origin = 'http://' + self.host
        self.tab = None

    def spawn(self, *args, **kwargs):
        child = subprocess.Popen(*args, **kwargs)
        self.children.append(child)
        return child

    def cleanup(self):
        end = time.monotonic() + 8
        while any(child.poll() is None for child in self.children) and time.monotonic() < end:
            try:
                self.client.request_owned_stop(timeout=3)
            except Exception:
                time.sleep(.05)
        for child in self.children:
            child.wait(timeout=5)

    def call(self, path, payload=None, *, host=None, origin=None, cookie=None, csrf=None, extra=None, port=None):
        headers = {'Host': host or self.host}
        if path.startswith('/api/'):
            headers['X-Idea-Binding'] = self.opened['binding_id']
        if cookie:
            headers.update({'Cookie': cookie, 'X-Idea-Tab': self.tab})
        if payload is not None:
            headers.update({'Origin': origin or self.origin, 'Content-Type': 'application/json'})
            if csrf:
                headers['X-CSRF-Token'] = csrf
        elif origin:
            headers['Origin'] = origin
        headers.update(extra or {})
        conn = http.client.HTTPConnection('127.0.0.1', port or self.proxy.port, timeout=5)
        try:
            conn.request('POST' if payload is not None else 'GET', path,
                         None if payload is None else json.dumps(payload), headers)
            response = conn.getresponse()
            raw = response.read()
            try:
                body = json.loads(raw)
            except ValueError:
                body = raw
            return response.status, body, response.getheader('Set-Cookie')
        finally:
            conn.close()

    def pair(self):
        status, body, cookie = self.call('/api/v1/pair', {'code': self.opened['pairing_code']})
        self.assertEqual(status, 200, body)
        self.tab = body['tab_secret']
        return cookie.split(';', 1)[0], body['csrf_token']

    def test_page_loads_pairs_and_writes_through_the_proxy(self):
        status, page, _ = self.call('/')
        self.assertEqual(status, 200, page)
        self.assertIn(b'<html', page.lower())
        cookie, csrf = self.pair()
        status, body, _ = self.call('/api/v1/session', cookie=cookie)
        self.assertEqual((status, body['session_id']), (200, self.opened['session_id']), body)
        status, body, _ = self.call('/api/v1/transport', dict(host=self.host, origin=self.origin, secure_context=True),
                                    cookie=cookie, csrf=csrf)
        self.assertEqual((status, body.get('ok')), (200, True), body)
        capture = dict(request_id='through-proxy', raw_text='Words through Tern',
                       workspace=dict(name='Fixture', path=str(self.workspace), confirmed=True))
        status, body, _ = self.call('/api/v1/capture', capture, cookie=cookie, csrf=csrf)
        self.assertEqual((status, body.get('ok')), (200, True), body)

    def test_an_origin_of_another_port_is_refused(self):
        direct = 'http://127.0.0.1:%d' % self.port
        other = 'http://127.0.0.1:%d' % (self.proxy.port + 1 if self.proxy.port < 65535 else 1024)
        code = {'code': self.opened['pairing_code']}
        for host, origin in ((self.host, direct), (self.host, other), ('127.0.0.1:%d' % self.port, self.origin)):
            with self.subTest(host=host, origin=origin):
                status, body, _ = self.call('/api/v1/pair', code, host=host, origin=origin)
                self.assertEqual((status, body['code']), (403, 'wrong_origin'))
        status, body, _ = self.call('/', origin=other)
        self.assertEqual((status, body['code']), (403, 'wrong_origin'))
        self.pair()  # the refused attempts spent nothing

    def test_a_transport_report_must_match_the_request(self):
        cookie, csrf = self.pair()
        direct = '127.0.0.1:%d' % self.port
        for host, origin in ((direct, 'http://' + direct), (self.host, 'http://' + direct), (direct, self.origin)):
            with self.subTest(host=host, origin=origin):
                status, body, _ = self.call('/api/v1/transport', dict(host=host, origin=origin, secure_context=True),
                                            cookie=cookie, csrf=csrf)
                self.assertEqual((status, body['code']), (403, 'transport_mismatch'))

    def test_only_a_literal_loopback_host_with_a_real_port_passes(self):
        for host in ('localhost:%d' % self.proxy.port, 'evil.example:%d' % self.port, 'evil.example', '127.0.0.1',
                     '127.0.0.1:0', '127.0.0.1:0%d' % self.proxy.port, '127.0.0.1:65536', '127.0.0.1:%d ' % self.proxy.port,
                     '127.1:%d' % self.proxy.port, '[::1]:%d' % self.proxy.port, '127.0.0.1:%d.' % self.proxy.port):
            with self.subTest(host=host):
                status, body, _ = self.call('/', host=host)
                self.assertEqual((status, body['code']), (403, 'wrong_host'))

    def test_claim_agent_and_control_routes_keep_the_exact_host(self):
        for path, payload in (('/api/v1/tern-claim?rid=' + 'ab' * 16, None),
                              ('/api/v1/tern-result?rid=%s&how=above' % ('ab' * 16), None),
                              ('/agent/v1/events', None), ('/control/v1/probe', {})):
            with self.subTest(path=path):
                extra = {'Content-Type': 'application/json'} if payload is not None else {}
                conn = http.client.HTTPConnection('127.0.0.1', self.proxy.port, timeout=5)
                try:
                    conn.request('POST' if payload is not None else 'GET', path,
                                 None if payload is None else '{}', {'Host': self.host, **extra})
                    response = conn.getresponse()
                    body = json.loads(response.read())
                finally:
                    conn.close()
                self.assertEqual((response.status, body['code']), (403, 'wrong_host'))


if __name__ == '__main__':
    unittest.main()
