"""Release only the pause recorded by this worker after an interrupted switch."""

import argparse
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import socket
from urllib.parse import quote


class DockerConnection(HTTPConnection):
    """Use the local Engine API without starting a Docker client per request."""

    def __init__(self):
        super().__init__('localhost')

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect('/var/run/docker.sock')

    def container(self, ident, action=None):
        suffix = action or 'json'
        self.request('POST' if action else 'GET', f'/containers/{quote(ident, safe="")}/{suffix}')
        with self.getresponse() as response:
            contents = response.read()
            if not action and response.status == 200:
                details = json.loads(contents)
                return details['Id'], details['State']
            if action and response.status == 204:
                return None
            raise RuntimeError(f'Docker API {suffix} returned HTTP {response.status}')


def release_pause(state: Path):
    intent = state / 'pause.json'
    if not intent.exists():
        return
    ident = json.loads(intent.read_text())['container']
    with closing(DockerConnection()) as connection:
        _, state = connection.container(ident)
        if state['Paused']:
            connection.container(ident, 'unpause')
    intent.unlink()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', required=True, type=Path)
    release_pause(parser.parse_args().state)
