"""Private child watchdog. An EOF from the owner also occurs after a hard crash."""

import os
import subprocess
import sys
import threading


def main():
    try:
        child = subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL)
    except OSError:
        print("tool_unavailable", file=sys.stderr)
        return 126

    def watch():
        try:
            os.read(sys.stdin.fileno(), 1)
        finally:
            if child.poll() is None:
                child.kill()

    threading.Thread(target=watch, daemon=True).start()
    return child.wait()


if __name__ == "__main__":
    sys.exit(main())
