#!/usr/bin/env python3
"""Loopback WebDAV volume backed by an authorized Android ADB connection."""

import argparse
import contextlib
import email.utils
import http.server
import json
import mimetypes
import os
import posixpath
import secrets
import shlex
import socket
import stat
import struct
import subprocess
import threading
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET

DAV = 'DAV:'
ET.register_namespace('D', DAV)
STAT2 = struct.Struct('<4sIQQIIIIQqqq')
DENT2 = struct.Struct('<4sIQQIIIIQqqqI')


def receive(sock, size):
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError('The phone disconnected during a transfer.')
        data.extend(chunk)
    return bytes(data)


class Sync:
    def __init__(self, serial):
        self.sock = socket.create_connection(('127.0.0.1', 5037), timeout=30)
        try:
            self.command('host:transport:' + serial)
            self.command('sync:')
        except Exception:
            self.sock.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.sock.close()

    def command(self, value):
        data = value.encode()
        self.sock.sendall(('%04x' % len(data)).encode() + data)
        status = receive(self.sock, 4)
        if status != b'OKAY':
            length = int(receive(self.sock, 4), 16)
            raise ConnectionError(receive(self.sock, length).decode(errors='replace'))

    def request(self, operation, path):
        data = path.encode('utf-8')
        self.sock.sendall(struct.pack('<4sI', operation, len(data)) + data)

    def info(self, path):
        self.request(b'STA2', path)
        values = STAT2.unpack(receive(self.sock, STAT2.size))
        if values[0] != b'STA2':
            raise OSError('This device does not support ADB stat_v2.')
        if values[1]:
            raise OSError(values[1], os.strerror(values[1]), path)
        return {'mode': values[4], 'size': values[8], 'mtime': values[10]}

    def listing(self, path):
        self.request(b'LIS2', path)
        entries = []
        while True:
            tag = receive(self.sock, 4)
            if tag == b'FAIL':
                length, = struct.unpack('<I', receive(self.sock, 4))
                raise OSError(receive(self.sock, length).decode(errors='replace'))
            values = DENT2.unpack(tag + receive(self.sock, DENT2.size - 4))
            if tag == b'DONE':
                return entries
            if tag != b'DNT2':
                raise OSError('This device does not support ADB ls_v2.')
            name = receive(self.sock, values[-1]).decode('utf-8')
            if name not in ('.', '..') and not values[1]:
                entries.append((name, {'mode': values[4], 'size': values[8], 'mtime': values[10]}))

    def download(self, path):
        self.request(b'RECV', path)
        while True:
            tag, length = struct.unpack('<4sI', receive(self.sock, 8))
            if tag == b'DONE':
                return
            if tag == b'FAIL':
                raise OSError(receive(self.sock, length).decode(errors='replace'))
            if tag != b'DATA' or length > 65536:
                raise OSError('Invalid ADB transfer response.')
            yield receive(self.sock, length)

    def upload(self, path, chunks):
        self.request(b'SEND', path + ',33206')
        for chunk in chunks:
            self.sock.sendall(struct.pack('<4sI', b'DATA', len(chunk)) + chunk)
        self.sock.sendall(struct.pack('<4sI', b'DONE', int(time.time())))
        tag, length = struct.unpack('<4sI', receive(self.sock, 8))
        if tag != b'OKAY':
            raise OSError(receive(self.sock, length).decode(errors='replace'))


class Bridge(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, adb, token):
        super().__init__(('127.0.0.1', 0), Handler)
        self.adb = adb
        self.token = token
        self.names = {}
        self.locks = {}
        self.guard = threading.RLock()

    def shell(self, serial, *args):
        command = shlex.join(args)
        result = subprocess.run([self.adb, '-s', serial, 'shell', command],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=40)
        if result.returncode:
            raise OSError(result.stderr.decode(errors='replace').strip() or 'Android file operation failed.')
        return result.stdout.decode('utf-8', errors='replace').strip()

    def devices(self):
        result = subprocess.run([self.adb, 'devices', '-l'], capture_output=True, text=True, timeout=8)
        result.check_returncode()
        devices = []
        for line in result.stdout.splitlines()[1:]:
            fields = line.split()
            if len(fields) < 2:
                continue
            serial, state = fields[:2]
            attrs = dict(f.split(':', 1) for f in fields[2:] if ':' in f)
            name = attrs.get('model', 'Android device').replace('_', ' ')
            if state == 'device' and serial not in self.names:
                try:
                    market = self.shell(serial, 'getprop', 'ro.product.marketname')
                    self.names[serial] = market or self.shell(serial, 'getprop', 'ro.product.model') or name
                except OSError:
                    pass
            devices.append({'id': serial, 'name': self.names.get(serial, name), 'state': state})
        return devices

    def resolve(self, serial, relative):
        root = self.shell(serial, 'readlink', '-f', '/sdcard')
        remote = posixpath.join('/sdcard', relative)
        # Resolve the closest existing ancestor, including links, before any operation.
        ancestor = remote
        while True:
            try:
                resolved = self.shell(serial, 'readlink', '-f', ancestor)
            except OSError:
                resolved = ''
            if resolved:
                if resolved != root and not resolved.startswith(root + '/'):
                    raise PermissionError('Access is limited to shared phone storage.')
                break
            ancestor = posixpath.dirname(ancestor)
            if ancestor == '/':
                raise PermissionError('Invalid shared-storage path.')
        return remote


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'AndroidFinder/1.0'

    def log_message(self, fmt, *args):
        # Do not log capability URLs or private phone filenames.
        pass

    def allowed(self):
        host = self.headers.get('Host', '').split(':')[0]
        return (host in ('127.0.0.1', 'localhost')
                and not self.headers.get('Origin')
                and self.headers.get('Sec-Fetch-Site', '') not in ('cross-site', 'same-site')
                and urllib.parse.urlsplit(self.path).path.startswith('/' + self.server.token + '/'))

    def handle_expect_100(self):
        if not self.allowed():
            self.send_error(403)
            return False
        return super().handle_expect_100()

    def reply(self, status, body=b'', content_type=None, headers=None):
        self.send_response(status)
        self.send_header('Content-Length', str(len(body)))
        if status >= 400:
            self.close_connection = True
            self.send_header('Connection', 'close')
        if content_type:
            self.send_header('Content-Type', content_type)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def chunks(self):
        if self.headers.get('Transfer-Encoding', '').lower() == 'chunked':
            while True:
                line = self.rfile.readline(128)
                length = int(line.split(b';')[0], 16)
                if length == 0:
                    while self.rfile.readline(8192) not in (b'\r\n', b'\n', b''):
                        pass
                    return
                remaining = length
                while remaining:
                    data = self.rfile.read(min(65536, remaining))
                    if not data:
                        raise ConnectionError('Upload was interrupted.')
                    remaining -= len(data)
                    yield data
                if self.rfile.read(2) != b'\r\n':
                    raise ValueError('Invalid chunked upload.')
        else:
            remaining = int(self.headers.get('Content-Length', '0'))
            while remaining:
                data = self.rfile.read(min(65536, remaining))
                if not data:
                    raise ConnectionError('Upload was interrupted.')
                remaining -= len(data)
                yield data

    def body(self):
        data = bytearray()
        for chunk in self.chunks():
            data.extend(chunk)
            if len(data) > 1024 * 1024:
                raise ValueError('Request metadata is too large.')
        return bytes(data)

    def location(self, value=None):
        parts = urllib.parse.urlsplit(value or self.path)
        decoded = urllib.parse.unquote(parts.path, errors='strict')
        prefix = '/' + self.server.token + '/device/'
        if not decoded.startswith(prefix) or '\x00' in decoded:
            raise PermissionError('Invalid device URL.')
        serial, _, relative = decoded[len(prefix):].partition('/')
        if any(p in ('.', '..') for p in relative.split('/')):
            raise PermissionError('Path traversal is not allowed.')
        if not any(d['id'] == serial and d['state'] == 'device' for d in self.server.devices()):
            raise ConnectionError('Unlock the phone and authorize USB debugging, then reconnect.')
        relative = relative.rstrip('/')
        return serial, relative, self.server.resolve(serial, relative)

    def info(self, serial, remote):
        with Sync(serial) as sync:
            return sync.info(remote)

    def exists(self, serial, remote):
        try:
            return self.info(serial, remote)
        except FileNotFoundError:
            return None

    def check_lock(self, serial, relative):
        with self.server.guard:
            now = time.time()
            self.server.locks = {k: v for k, v in self.server.locks.items() if v[1] > now}
            for (device, path), (token, _, _) in self.server.locks.items():
                if device == serial and (relative == path or relative.startswith(path + '/')):
                    if token not in self.headers.get('If', ''):
                        raise BlockingIOError('This file is locked by another Finder operation.')

    def run(self):
        try:
            if not self.allowed():
                self.reply(403)
                self.close_connection = True
                return
            if self.path == '/' + self.server.token + '/api/status' and self.command == 'GET':
                self.reply(200, json.dumps({'devices': self.server.devices()}).encode(), 'application/json')
                return
            serial, relative, remote = self.location()
            method = getattr(self, 'dav_' + self.command, None)
            if method is None:
                self.reply(405)
                return
            method(serial, relative, remote)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except FileNotFoundError:
            self.reply(404)
        except PermissionError as error:
            self.reply(403, str(error).encode())
        except BlockingIOError as error:
            self.reply(423, str(error).encode())
        except (ValueError, ET.ParseError) as error:
            self.reply(400, str(error).encode())
            self.close_connection = True
        except (OSError, subprocess.SubprocessError) as error:
            self.reply(503, str(error).encode())
            self.close_connection = True

    do_OPTIONS = do_PROPFIND = do_GET = do_HEAD = do_PUT = do_MKCOL = run
    do_DELETE = do_MOVE = do_COPY = do_LOCK = do_UNLOCK = do_PROPPATCH = run

    def dav_OPTIONS(self, serial, relative, remote):
        self.reply(200, headers={'DAV': '1, 2', 'MS-Author-Via': 'DAV',
                                'Allow': 'OPTIONS, PROPFIND, GET, HEAD, PUT, MKCOL, DELETE, MOVE, COPY, LOCK, UNLOCK, PROPPATCH'})

    def properties(self, serial, relative, info):
        collection = stat.S_ISDIR(info['mode'])
        href = '/' + self.server.token + '/device/' + urllib.parse.quote(serial, safe='') + '/'
        href += urllib.parse.quote(relative, safe='/') + ('/' if collection and relative else '')
        response = ET.Element('{DAV:}response')
        ET.SubElement(response, '{DAV:}href').text = href
        propstat = ET.SubElement(response, '{DAV:}propstat')
        prop = ET.SubElement(propstat, '{DAV:}prop')
        ET.SubElement(prop, '{DAV:}displayname').text = posixpath.basename(relative) or self.server.names.get(serial, 'Android')
        kind = ET.SubElement(prop, '{DAV:}resourcetype')
        if collection:
            ET.SubElement(kind, '{DAV:}collection')
        ET.SubElement(prop, '{DAV:}getcontentlength').text = str(0 if collection else info['size'])
        ET.SubElement(prop, '{DAV:}getlastmodified').text = email.utils.formatdate(info['mtime'], usegmt=True)
        ET.SubElement(prop, '{DAV:}creationdate').text = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(info['mtime']))
        ET.SubElement(prop, '{DAV:}getetag').text = '"%x-%x"' % (info['size'], info['mtime'])
        ET.SubElement(prop, '{DAV:}getcontenttype').text = 'httpd/unix-directory' if collection else mimetypes.guess_type(relative)[0] or 'application/octet-stream'
        supported = ET.SubElement(prop, '{DAV:}supportedlock')
        entry = ET.SubElement(supported, '{DAV:}lockentry')
        ET.SubElement(ET.SubElement(entry, '{DAV:}lockscope'), '{DAV:}exclusive')
        ET.SubElement(ET.SubElement(entry, '{DAV:}locktype'), '{DAV:}write')
        discovery = ET.SubElement(prop, '{DAV:}lockdiscovery')
        with self.server.guard:
            lock = self.server.locks.get((serial, relative))
            if lock and lock[1] > time.time():
                discovery.append(self.active_lock(*lock))
        ET.SubElement(propstat, '{DAV:}status').text = 'HTTP/1.1 200 OK'
        return response

    def dav_PROPFIND(self, serial, relative, remote):
        self.body()
        root = ET.Element('{DAV:}multistatus')
        info = self.info(serial, remote)
        root.append(self.properties(serial, relative, info))
        if self.headers.get('Depth', '1') != '0' and stat.S_ISDIR(info['mode']):
            with Sync(serial) as sync:
                entries = sync.listing(remote)
            for name, child in entries:
                if stat.S_ISLNK(child['mode']):
                    continue
                root.append(self.properties(serial, posixpath.join(relative, name), child))
        self.reply(207, ET.tostring(root, encoding='utf-8', xml_declaration=True), 'application/xml; charset=utf-8')

    def dav_GET(self, serial, relative, remote):
        info = self.info(serial, remote)
        if stat.S_ISDIR(info['mode']):
            self.reply(200, b'Android Finder volume', 'text/plain')
            return
        start, end = 0, info['size'] - 1
        range_header = self.headers.get('Range', '')
        status = 200
        if range_header:
            if not range_header.startswith('bytes=') or ',' in range_header:
                self.reply(416)
                return
            a, b = range_header[6:].split('-', 1)
            if a:
                start = int(a)
                end = min(int(b), end) if b else end
            else:
                start = max(0, info['size'] - int(b))
            if start < 0 or start > end:
                self.reply(416, headers={'Content-Range': 'bytes */' + str(info['size'])})
                return
            status = 206
        self.send_response(status)
        self.send_header('Content-Type', mimetypes.guess_type(remote)[0] or 'application/octet-stream')
        self.send_header('Content-Length', str(max(0, end - start + 1)))
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Last-Modified', email.utils.formatdate(info['mtime'], usegmt=True))
        if status == 206:
            self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, end, info['size']))
        self.end_headers()
        if self.command == 'HEAD':
            return
        try:
            position = 0
            with Sync(serial) as sync:
                for chunk in sync.download(remote):
                    lo, hi = max(0, start - position), min(len(chunk), end + 1 - position)
                    if hi > lo:
                        self.wfile.write(chunk[lo:hi])
                    position += len(chunk)
                    if position > end:
                        break
        except (OSError, ConnectionError):
            self.close_connection = True
            raise BrokenPipeError('Download interrupted.')

    dav_HEAD = dav_GET

    def dav_PUT(self, serial, relative, remote):
        if not relative:
            raise PermissionError('Cannot replace the storage root.')
        self.check_lock(serial, relative)
        previous = self.exists(serial, remote)
        if previous and stat.S_ISDIR(previous['mode']):
            self.reply(405)
            return
        temporary = posixpath.join(posixpath.dirname(remote), '.android-finder-upload-' + uuid.uuid4().hex)
        try:
            with Sync(serial) as sync:
                sync.upload(temporary, self.chunks())
            self.server.shell(serial, 'mv', '-f', '--', temporary, remote)
        except Exception:
            with contextlib.suppress(OSError):
                self.server.shell(serial, 'rm', '-f', '--', temporary)
            raise
        self.reply(204 if previous else 201)

    def dav_MKCOL(self, serial, relative, remote):
        self.check_lock(serial, relative)
        if self.body():
            self.reply(415)
            return
        if self.exists(serial, remote):
            self.reply(405)
            return
        self.server.shell(serial, 'mkdir', '--', remote)
        self.reply(201)

    def dav_DELETE(self, serial, relative, remote):
        if not relative:
            raise PermissionError('Cannot delete the storage root.')
        self.check_lock(serial, relative)
        self.info(serial, remote)
        self.server.shell(serial, 'rm', '-rf', '--', remote)
        with self.server.guard:
            self.server.locks.pop((serial, relative), None)
        self.reply(204)

    def relocate(self, serial, relative, remote, copy=False):
        if not relative:
            raise PermissionError('Cannot move the storage root.')
        self.check_lock(serial, relative)
        destination = urllib.parse.urlsplit(self.headers.get('Destination', ''))
        if destination.netloc and destination.netloc != self.headers.get('Host'):
            raise PermissionError('The destination must be on the same phone.')
        device, target_relative, target = self.location(destination.path)
        if device != serial or not target_relative or target_relative.startswith(relative + '/'):
            raise PermissionError('Invalid move destination.')
        self.check_lock(serial, target_relative)
        previous = self.exists(serial, target)
        if previous and self.headers.get('Overwrite', 'T') == 'F':
            self.reply(412)
            return
        if previous:
            # Never recursively replace a destination directory with existing files.
            if stat.S_ISDIR(previous['mode']):
                self.reply(409)
                return
        self.info(serial, remote)
        self.server.shell(serial, *(['cp', '-R', '--'] if copy else ['mv', '-f', '--']), remote, target)
        self.reply(204 if previous else 201)

    def dav_MOVE(self, serial, relative, remote):
        self.relocate(serial, relative, remote)

    def dav_COPY(self, serial, relative, remote):
        self.relocate(serial, relative, remote, copy=True)

    def active_lock(self, token, expires, owner):
        active = ET.Element('{DAV:}activelock')
        ET.SubElement(ET.SubElement(active, '{DAV:}locktype'), '{DAV:}write')
        ET.SubElement(ET.SubElement(active, '{DAV:}lockscope'), '{DAV:}exclusive')
        ET.SubElement(active, '{DAV:}depth').text = '0'
        ET.SubElement(active, '{DAV:}owner').text = owner
        ET.SubElement(active, '{DAV:}timeout').text = 'Second-' + str(max(1, int(expires - time.time())))
        ET.SubElement(ET.SubElement(active, '{DAV:}locktoken'), '{DAV:}href').text = token
        return active

    def dav_LOCK(self, serial, relative, remote):
        body = self.body()
        with self.server.guard:
            existing = self.server.locks.get((serial, relative))
            if existing and existing[1] > time.time():
                self.check_lock(serial, relative)
                token, _, owner = existing
            elif body:
                tree = ET.fromstring(body)
                owner = ''.join(tree.findtext('{DAV:}owner', default='Finder'))
                token = 'opaquelocktoken:' + str(uuid.uuid4())
            else:
                self.reply(412)
                return
            lock = (token, time.time() + 600, owner)
            self.server.locks[(serial, relative)] = lock
        created = not self.exists(serial, remote)
        if created:
            with Sync(serial) as sync:
                sync.upload(remote, iter(()))
        root = ET.Element('{DAV:}prop')
        ET.SubElement(root, '{DAV:}lockdiscovery').append(self.active_lock(*lock))
        self.reply(201 if created else 200, ET.tostring(root), 'application/xml', {'Lock-Token': '<' + token + '>'})

    def dav_UNLOCK(self, serial, relative, remote):
        with self.server.guard:
            lock = self.server.locks.get((serial, relative))
            if not lock or self.headers.get('Lock-Token', '').strip('<>') != lock[0]:
                self.reply(409)
                return
            del self.server.locks[(serial, relative)]
        self.reply(204)

    def dav_PROPPATCH(self, serial, relative, remote):
        self.check_lock(serial, relative)
        self.info(serial, remote)
        tree = ET.fromstring(self.body())
        root = ET.Element('{DAV:}multistatus')
        response = ET.SubElement(root, '{DAV:}response')
        ET.SubElement(response, '{DAV:}href').text = urllib.parse.urlsplit(self.path).path
        for prop in tree.findall('.//{DAV:}prop'):
            result = ET.SubElement(response, '{DAV:}propstat')
            result_prop = ET.SubElement(result, '{DAV:}prop')
            for child in prop:
                ET.SubElement(result_prop, child.tag)
            ET.SubElement(result, '{DAV:}status').text = 'HTTP/1.1 403 Forbidden'
        self.reply(207, ET.tostring(root), 'application/xml')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--adb', required=True)
    parser.add_argument('--parent', type=int)
    args = parser.parse_args()
    subprocess.run([args.adb, 'start-server'], check=True, stdout=subprocess.DEVNULL)
    server = Bridge(args.adb, secrets.token_urlsafe(32))
    if args.parent:
        def watch_parent():
            while True:
                time.sleep(2)
                try:
                    os.kill(args.parent, 0)
                except ProcessLookupError:
                    server.shutdown()
                    return
        threading.Thread(target=watch_parent, daemon=True).start()
    print(json.dumps({'port': server.server_port, 'token': server.token}), flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()
