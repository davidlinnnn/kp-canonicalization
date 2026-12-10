"""The image's model weights (#540): each file the worker package's model manifest lists, from
weights/ whole or as its <name>.partNN chunks joined in name order, written under the weights
root and checked against the manifest's sha256. Run by the Dockerfile:

    python assemble-weights.py WEIGHTS_DIR ROOT
"""

import json
import sys
from pathlib import Path

from kp_canonicalization import weights


def main(source: Path, root: Path) -> None:
    manifest = json.loads(weights.MANIFEST.read_text())
    for component in manifest.values():
        for rel in component["files"]:
            whole = source / rel
            parts = [whole] if whole.is_file() else sorted(whole.parent.glob(f"{whole.name}.part*"))
            if not parts:
                continue  # verify names it missing
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            with (root / rel).open("wb") as out:
                for part in parts:
                    out.write(part.read_bytes())
    weights.verify(manifest, root)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
