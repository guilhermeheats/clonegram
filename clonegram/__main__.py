import sys

from .config import load_env_file

load_env_file()

from .cli import main as _cli_main  # noqa: E402


def main(argv=None):
    return _cli_main(argv)


if __name__ == "__main__":
    sys.exit(main())
