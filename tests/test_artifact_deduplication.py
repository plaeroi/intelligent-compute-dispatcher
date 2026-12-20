import numpy as np

from icd.artifacts import ArtifactStore


def test_identical_content_never_replaces_published_blobs_or_metadata(
    tmp_path, monkeypatch
):
    store = ArtifactStore(tmp_path)
    json_ref = store.put_json({"value": 42})
    array_ref = store.put_array(np.arange(4))

    def deny_replacement(*args):
        raise PermissionError("existing immutable data is open")

    monkeypatch.setattr("icd.artifacts.os.replace", deny_replacement)
    assert store.put_json({"value": 42}) == json_ref
    assert store.put_array(np.arange(4)) == array_ref
