"""Private Unix-socket control plane used by Immich's administrator endpoints."""

import argparse
import fcntl
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import socketserver
import threading

from media_rules import uuids
from worker import Worker


class Control(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, path, worker):
        self.worker = worker
        super().__init__(str(path), Handler)


class Handler(BaseHTTPRequestHandler):
    def respond(self, code, payload):
        data = json.dumps(payload, separators=(',', ':')).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == '/exceptions':
            try:
                self.respond(200, self.server.worker.exceptions())
            except Exception as error:
                print(f'Media encryption exceptions unavailable: {error}', flush=True)
                self.respond(503, {'error': 'Could not read the library state'})
            return
        if self.path != '/status':
            self.respond(404, {'error': 'Unknown endpoint'})
            return
        self.respond(200, self.server.worker.status())

    def do_POST(self):
        if self.path not in ('/preview', '/schedule', '/apply', '/start', '/assets/status', '/assets/preview', '/assets/schedule'):
            self.respond(404, {'error': 'Unknown endpoint'})
            return
        try:
            if self.path == '/start':
                current = self.server.worker.status()
                if current['phase'] == 'running':
                    self.respond(200, current)
                    return
                output = self.server.worker.schedule(current['rule'], immediate=True)
            else:
                size = int(self.headers['Content-Length'])
                if size < 1:
                    raise ValueError('Expected a rule')
                body = json.loads(self.rfile.read(size))
                if self.path.startswith('/assets/'):
                    output = self.handle_assets(body)
                elif self.path == '/preview':
                    output = self.server.worker.preview(body)
                else:
                    output = self.server.worker.schedule(body, immediate=self.path == '/apply')
        except (ValueError, KeyError) as error:
            self.respond(400, {'error': str(error)})
            return
        except Exception as error:
            print(f'Media encryption control failed: {error}', flush=True)
            self.respond(503, {'error': 'Could not read the library state'})
            return
        self.respond(200, output)

    def handle_assets(self, body):
        ids = uuids(body['assetIds'])
        if self.path == '/assets/status':
            return self.server.worker.inspect_assets(ids)
        mode = body['mode']
        if mode not in ('encrypted', 'plaintext', 'inherit'):
            raise ValueError('Invalid media encryption preference')
        if self.path == '/assets/preview':
            return self.server.worker.inspect_assets(ids, mode)
        if type(body['immediate']) is not bool:
            raise ValueError('Expected boolean start option')
        return self.server.worker.schedule_assets(ids, mode, body['immediate'])


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--root', type=Path, required=True)
    args.add_argument('--state', type=Path, required=True)
    args.add_argument('--socket', type=Path, required=True)
    args.add_argument('--server', default='immich_server')
    args.add_argument('--database', default='immich_postgres')
    args = args.parse_args()
    with (args.state / 'control.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        args.socket.unlink(missing_ok=True)
        worker = Worker(args.root.resolve(strict=True), args.state, args.server, args.database)
        with Control(args.socket, worker) as server:
            args.socket.chmod(0o600)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            worker.run()


if __name__ == '__main__':
    main()
