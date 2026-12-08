"""Entry point: ``python -m app3d``."""

import sys


def main() -> int:
    from app3d.ui.app import run

    return run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
