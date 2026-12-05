import sys

from .engine import INFO
from .protocol import serve

if __name__ == "__main__":
    sys.exit(serve(INFO))
