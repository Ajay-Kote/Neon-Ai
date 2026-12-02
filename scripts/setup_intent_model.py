"""Explicitly download the pinned local intent model. Run as a Python module."""

import argparse
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from neon.intent.assets import DEFAULT_MODEL_DIR, MODEL, ONNX_SHA256, REPOSITORY, REVISION, TOKENIZER, TOKENIZER_SHA256

ASSETS = ((f"onnx/{MODEL}", MODEL, ONNX_SHA256, 125_000_000),
          (TOKENIZER, TOKENIZER, TOKENIZER_SHA256, 25_000_000))


def download(client, directory, remote, local, checksum, limit):
    target = directory / local
    if target.is_file():
        with target.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() == checksum:
                return
    temp = None
    try:
        with client.stream("GET", f"https://huggingface.co/{REPOSITORY}/resolve/{REVISION}/{remote}?download=true") as response:
            response.raise_for_status()
            digest = sha256()
            size = 0
            with NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as stream:
                temp = Path(stream.name)
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > limit:
                        raise ValueError("Asset exceeds the expected size.")
                    digest.update(chunk)
                    stream.write(chunk)
            if size == 0 or digest.hexdigest() != checksum:
                raise ValueError("Asset integrity check failed.")
            temp.replace(target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=DEFAULT_MODEL_DIR)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    try:
        with httpx.Client(follow_redirects=True, timeout=60.0) as client:
            for asset in ASSETS:
                download(client, args.directory, *asset)
    except (httpx.HTTPError, OSError, ValueError) as exc:
        parser.exit(1, f"Intent model setup failed ({type(exc).__name__}).\n")
    print(f"Pinned intent model installed at {args.directory}")


if __name__ == "__main__":
    main()
