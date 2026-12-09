"""Read frozen JSON artifacts and preserve the batch writer byte format."""
from hashlib import sha256
import json


def read(path):
    return json.loads(path.read_bytes())


def write(path, payload):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoding="utf-8")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def target_ids(manifest):
    """Instance IDs the batch was exported for, as opposed to context parts."""
    return {str(part["id"]) for part in manifest["parts"] if part["scopeRole"] == "TARGET"}
