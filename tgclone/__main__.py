import sys

from .config import load_env_file

load_env_file()

from .cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
