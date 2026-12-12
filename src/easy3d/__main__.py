"""Entry point: ``python -m easy3d``."""

import sys


def main() -> int:
    if "--uninstall" in sys.argv:   # Settings > Apps > Uninstall (installed build)
        from easy3d.uninstall import run as uninstall
        return uninstall()
    from easy3d.ui.app import run

    return run(sys.argv)


def tool_main() -> int:
    """easy3d-mcp.exe in the installed build: the MCP bridge, or ``--run-module <module>``."""
    if len(sys.argv) >= 3 and sys.argv[1] == "--run-module":
        import runpy
        module = sys.argv[2]
        sys.argv = [module] + sys.argv[3:]
        runpy.run_module(module, run_name="__main__", alter_sys=True)
        return 0
    from easy3d.agent import bridge
    bridge.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
