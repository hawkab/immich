"""Release only the pause recorded by this worker after an interrupted switch."""

import argparse
import json
from pathlib import Path
import subprocess


def release_pause(state: Path):
    intent = state / 'pause.json'
    if not intent.exists():
        return
    ident = json.loads(intent.read_text())['container']
    result = subprocess.run(['docker', 'inspect', '--format', '{{json .State}}', ident],
                            capture_output=True, text=True, check=True)
    if json.loads(result.stdout)['Paused']:
        subprocess.run(['docker', 'unpause', ident], check=True, stdout=subprocess.DEVNULL)
    intent.unlink()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', required=True, type=Path)
    release_pause(parser.parse_args().state)
