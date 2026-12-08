import sys

from aero_defect.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["verify", *sys.argv[1:]]))

