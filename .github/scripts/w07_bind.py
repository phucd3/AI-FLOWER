"""Record the exact daemon identities selected for this certification run."""
import json
import os
from pathlib import Path
import sys
from demo_public_registry import inspect

bindings = {}
for component, key in (("backend", "API"), ("frontend", "WEB")):
    image = os.environ[f"COMMERCIAL_TEST_{key}_IMAGE"]
    metadata = inspect(image)
    if metadata["Id"] != image or metadata["Config"]["Labels"]["org.opencontainers.image.revision"] != os.environ["GITHUB_SHA"]:
        raise ValueError("Image identity or revision mismatch")
    bindings[component] = image
Path(sys.argv[1], "w07-image-bindings.json").write_text(json.dumps(bindings, indent=2)+"\n")
