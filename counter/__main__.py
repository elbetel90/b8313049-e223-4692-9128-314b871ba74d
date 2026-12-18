"""python -m counter"""

from __future__ import annotations

import sys

from counter.env import EnvError, load_env
from counter.pipeline import App
from counter.server import serve


def main() -> int:
    try:
        config = load_env()
    except EnvError as exc:
        print(str(exc), file=sys.stderr, flush=True)
        return 2
    app = App(config)
    try:
        serve(config, app)
    except OSError as exc:
        print("could not listen: %s" % exc, file=sys.stderr, flush=True)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
