"""Pin source reference data independently of publication success."""

from asset_data.metadata.references import SourceReferences
from asset_data.storage.object_store import ObjectStore, key_segment
from asset_data.storage.writes import write_immutable


def reference_key(version: str) -> str:
    return f"catalog/registry/{key_segment(version)}.json"


def pin_references(store: ObjectStore, references: SourceReferences) -> str:
    key = reference_key(references.version)
    write_immutable(store, key, references.model_dump_json().encode())
    return key


def read_references(store: ObjectStore, key: str) -> SourceReferences:
    references = SourceReferences.model_validate_json(store.get(key).body)
    if key != reference_key(references.version):
        raise ValueError("Registry contents differ from the referenced version")
    references.validate_curve_coordinates()
    return references
