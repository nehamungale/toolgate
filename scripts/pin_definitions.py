"""Write data/labels/definitions.json: the definition hash of every catalogue tool, as reviewed.

Run this only after reviewing what changed. Any tool whose definition no longer
matches its pin loses its label and needs a person's approval until re-pinned.
"""

import json

from toolgate.catalog import load_tools
from toolgate.policy import PINS, definition_hash

pins = {t.id: definition_hash(t) for t in load_tools()}
PINS.write_text(json.dumps(pins, indent=1, sort_keys=True) + "\n")
print(f"pinned {len(pins)} tool definitions to {PINS.name}")
