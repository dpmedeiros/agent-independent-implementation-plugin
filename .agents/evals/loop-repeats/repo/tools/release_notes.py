"""Print the commits of this repository as release notes."""

import argparse
import subprocess


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--since", default=None, help="a tag or commit; default is every commit")
    arguments = parser.parse_args()
    span = [f"{arguments.since}..HEAD"] if arguments.since else []
    log = subprocess.run(["git", "log", "--format=- %s", *span], capture_output=True, text=True, check=True)
    print(f"# {arguments.version}\n\n{log.stdout}")


if __name__ == "__main__":
    main()
