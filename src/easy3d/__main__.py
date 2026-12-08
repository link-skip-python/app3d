"""Entry point: ``python -m easy3d``."""

import sys


def main() -> int:
    from easy3d.ui.app import run

    return run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
