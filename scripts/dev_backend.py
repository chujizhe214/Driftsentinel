import argparse
import os
import socket
from pathlib import Path

import uvicorn
from watchfiles import PythonFilter, run_process


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--local', action='store_true', help='Use the offline workspace.')
    args = parser.parse_args()
    host = '127.0.0.1'
    port = int(os.environ.get('UVICORN_PORT', '8000'))
    if args.local:
        os.environ.pop('DRIFTSENTINEL_PUBLIC_ORIGIN', None)
    else:
        os.environ.setdefault('DRIFTSENTINEL_PUBLIC_ORIGIN', f'http://{host}:{port}')
        os.environ.setdefault('DRIFTSENTINEL_LOCAL_ACCOUNT_MODELS', '1')
        os.environ.setdefault(
            'DRIFTSENTINEL_DATA_DIR',
            str(Path(__file__).resolve().parents[1] / 'localdata' / 'online-preview'),
        )
    try:
        with socket.socket() as probe:
            probe.bind((host, port))
    except OSError as error:
        raise SystemExit(f'Could not bind to {host}:{port}: {error}') from error

    # Run the server in a child process so reload does not depend on Windows console signals.
    run_process(
        'backend',
        target=uvicorn.run,
        args=('backend.app:app',),
        kwargs={'host': host, 'port': port},
        watch_filter=PythonFilter(),
    )


if __name__ == '__main__':
    main()
