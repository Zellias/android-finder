"""Exercise the real USB bridge, then the native macOS WebDAV filesystem."""

import hashlib
import http.client
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Sources'))
from bridge import Bridge


def main():
    server = Bridge(shutil.which('adb'), uuid.uuid4().hex)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    devices = [d for d in server.devices() if d['state'] == 'device']
    assert len(devices) == 1, 'Connect one authorized phone for this test.'
    serial = devices[0]['id']
    prefix = '/' + server.token + '/device/' + serial + '/'
    folder = 'Download/AndroidFinder-Test-' + uuid.uuid4().hex
    mounted = False
    mountpoint = Path(tempfile.mkdtemp(prefix='android-finder-mount-'))

    def request(method, path, body=None, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=30)
        connection.request(method, urllib.parse.quote(path, safe='/%'), body, headers or {})
        response = connection.getresponse()
        data = response.read()
        result = response.status, data, dict(response.getheaders())
        connection.close()
        return result

    try:
        assert request('GET', '/wrong/api/status')[0] == 403
        assert request('GET', prefix, headers={'Origin': 'https://example.com'})[0] == 403
        assert request('GET', prefix + '%2e%2e/')[0] == 403
        assert request('DELETE', prefix)[0] == 403
        assert request('PROPFIND', prefix, headers={'Depth': '1'})[0] == 207
        assert request('MKCOL', prefix + folder)[0] == 201
        name = folder + '/تست فارسی & spaces.txt'
        payload = 'Hello from Finder — سلام از مک\n'.encode() * 10000
        assert request('PUT', prefix + name, payload)[0] == 201
        assert request('GET', prefix + name)[1] == payload
        assert request('GET', prefix + name, headers={'Range': 'bytes=5-99'})[:2] == (206, payload[5:100])
        lock_xml = b'<D:lockinfo xmlns:D="DAV:"><D:lockscope><D:exclusive/></D:lockscope><D:locktype><D:write/></D:locktype><D:owner>test</D:owner></D:lockinfo>'
        status, _, headers = request('LOCK', prefix + name, lock_xml)
        assert status == 200
        token = headers['Lock-Token']
        assert request('PUT', prefix + name, b'blocked')[0] == 423
        assert request('PUT', prefix + name, payload, {'If': '(' + token + ')'})[0] == 204
        assert request('UNLOCK', prefix + name, headers={'Lock-Token': token})[0] == 204
        renamed = folder + '/renamed فارسی.txt'
        destination = 'http://127.0.0.1:%d%s' % (server.server_port, urllib.parse.quote(prefix + renamed))
        assert request('MOVE', prefix + name, headers={'Destination': destination})[0] == 201
        assert request('GET', prefix + renamed)[1] == payload
        print('HTTP/ADB: listing, UTF-8 upload/download, byte ranges, locks, rename, and access boundaries passed.', flush=True)

        address = 'http://127.0.0.1:%d%s' % (server.server_port, prefix)
        result = subprocess.run(['/sbin/mount_webdav', '-S', '-v', 'Android Finder Test', address, str(mountpoint)],
                                capture_output=True, text=True, timeout=45)
        assert result.returncode == 0, result.stdout + result.stderr
        mounted = True
        assert (mountpoint / 'Download').is_dir()
        location = mountpoint / folder
        assert (location / 'renamed فارسی.txt').read_bytes() == payload
        data = os.urandom(5 * 1024 * 1024)
        target = location / 'Finder write فارسی.bin'
        target.write_bytes(data)
        assert hashlib.sha256(target.read_bytes()).digest() == hashlib.sha256(data).digest()
        new = location / 'Finder renamed.bin'
        target.rename(new)
        assert new.read_bytes() == data
        directory = location / 'New Folder فارسی'
        directory.mkdir()
        shutil.copyfile(new, directory / 'copied.bin')
        assert (directory / 'copied.bin').read_bytes() == data
        (directory / 'copied.bin').unlink()
        directory.rmdir()
        new.unlink()
        print('Mounted macOS volume: browse, 5 MiB read/write with hash verification, rename, copy, create folder, and delete passed.', flush=True)
    finally:
        if mounted:
            subprocess.run(['/sbin/umount', str(mountpoint)], check=True)
        with server.guard:
            server.locks.clear()
        server.shell(serial, 'rm', '-rf', '--', '/sdcard/' + folder)
        mountpoint.rmdir()
        server.shutdown()


if __name__ == '__main__':
    main()
