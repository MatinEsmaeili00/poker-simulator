"""
Download the official poker engine into app/ (one-time setup step).

Why this file exists
--------------------
The simulator plays every hand on the class server's own rules engine:
app/engine.py from https://github.com/binaya07/ai-poker-server

That repository has no license file, so we do NOT store a copy of its code in our
repo. Instead, each teammate downloads it straight from the official repo:

    python -m testing.get_engine

By default it downloads the exact version the simulator was tested with
(PINNED_COMMIT) and checks each file's SHA-256 fingerprint, so you know you got
the same code. To try the newest version of the server instead:

    python -m testing.get_engine --ref main

Then run the tests again, because the rules might have changed.

If the download does not work (no internet, or the repo was moved), clone the server
yourself and copy its app/__init__.py and app/engine.py into our app/ folder.
"""

import argparse
import hashlib
import os
import urllib.request

SERVER_REPO = "binaya07/ai-poker-server"

# The server commit the simulator was built and tested against (2026-11).
PINNED_COMMIT = "23ebed767f4947d411bd5cbee8d69a787c611ee1"

# The files we need, and the SHA-256 fingerprint of each one at PINNED_COMMIT.
# A fingerprint is a short code computed from every byte of a file: if even one
# character changes, the fingerprint changes completely.
FILES = {
    "app/__init__.py": "808b06f9f85cab46a1a171af79e5146cea094f53546229a82977e6023d09d53d",
    "app/engine.py": "385bbfe1c59d37b6491c5c8d2070ab03d8fc1660a60aa2065bb1d3a3008b4dbc",
}

# The repo root (the folder that contains testing/), so the files land in the
# right place no matter which folder you run the command from.
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def download(ref, path):
    """Return the bytes of one file from the official repo at a commit or branch."""
    url = f"https://raw.githubusercontent.com/{SERVER_REPO}/{ref}/{path}"
    with urllib.request.urlopen(url, timeout=30) as response:
        return response.read()


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Download the official poker engine (app/engine.py) from the class server repo."
    )
    parser.add_argument(
        "--ref",
        default=PINNED_COMMIT,
        help="commit or branch to download (default: the commit the simulator was tested with)",
    )
    args = parser.parse_args(argv)
    using_tested_version = args.ref == PINNED_COMMIT

    for path, expected_fingerprint in FILES.items():
        data = download(args.ref, path)

        fingerprint = hashlib.sha256(data).hexdigest()
        if using_tested_version and fingerprint != expected_fingerprint:
            raise SystemExit(
                f"{path} does not match the tested version (fingerprint {fingerprint}). Not saving it."
            )

        target = os.path.join(PROJECT_ROOT, path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "wb") as file:
            file.write(data)
        print(f"Saved {path} ({len(data)} bytes)")

    print(f"Official engine ready: {SERVER_REPO} at {args.ref}")
    if not using_tested_version:
        print("Note: this is not the tested version. Run the tests again:")
        print("    python -m unittest testing.test_simulator")


if __name__ == "__main__":
    main()
