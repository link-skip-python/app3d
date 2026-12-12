"""easy3d-mcp.exe entry point (installed build): the MCP bridge, or --run-module <module>."""
import sys

from easy3d.__main__ import tool_main

if __name__ == "__main__":
    sys.exit(tool_main())
