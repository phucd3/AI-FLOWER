"""Record the exact daemon identities selected for this certification run."""

import json
import os
from pathlib import Path
import sys
from w07_evidence import observe_pair, run_context

bindings = {
    "context": run_context(),
    "subjects": observe_pair(os.environ["GITHUB_SHA"]),
}
Path(sys.argv[1], "w07-image-bindings.json").write_text(
    json.dumps(bindings, indent=2) + "\n"
)
