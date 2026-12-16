import sys

from .protocol import serve

if __name__ == "__main__":
    sys.exit(serve(sys.stdin, sys.stdout))
