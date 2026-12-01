from hashlib import sha256
import io
import json

import pytest

from scripts import prepare_team_encoder as models
from scripts import serve_kepco_query_encoder as encoder


def test_fresh_checkout_preserves_the_three_encoder_controls(tmp_path):
    source, references, queries = encoder.encoder_paths(tmp_path)
    assert sha256(source.read_bytes()).hexdigest() == encoder.SOURCE_SHA256

    reference = json.loads((references / 'cpu_reference.json').read_text(encoding='utf-8'))
    rows = [
        json.loads(line)
        for line in (queries / 'data/questions.jsonl').read_text(encoding='utf-8').splitlines()
    ]
    ordered = [rows[index] for index in reference['indices']]
    assert len(rows) == reference['rows'] == 3
    assert [row['id'] for row in ordered] == reference['ids']
    assert [sha256(row['text'].encode()).hexdigest() for row in ordered] == reference['question_sha256']
    assert sha256((references / 'cpu_reference.npy').read_bytes()).hexdigest() == reference['vectors_sha256']


def test_workspace_with_its_full_controls_still_uses_them(tmp_path):
    source = tmp_path / 'chat/kepco_hr_full_eval_960_20261102/encode_full.py'
    references = tmp_path / 'outputs/kepco_hr_full_eval_960_20261102/indexes'
    queries = tmp_path / 'outputs/kepco_hr_retrieval_960_20261102'
    files = [source, queries / 'data/questions.jsonl', *(references / name for name in encoder.REFERENCE_FILES)]
    for file in files:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.touch()

    assert encoder.encoder_paths(tmp_path) == (source, references, queries)


def test_model_download_publishes_only_verified_bytes(tmp_path, monkeypatch):
    expected = b'example model bytes'
    item = models.ModelFile('pinned', 'config.json', len(expected), sha256(expected).hexdigest())
    monkeypatch.setattr(models, 'urlopen', lambda *args, **kwargs: io.BytesIO(b'bad response'))

    with pytest.raises(ValueError, match='integrity'):
        models.prepare_file(tmp_path, item)
    assert not list((tmp_path / item.revision).iterdir())

    monkeypatch.setattr(models, 'urlopen', lambda *args, **kwargs: io.BytesIO(expected))
    models.prepare_file(tmp_path, item)
    existing = tmp_path / item.revision / item.name
    assert existing.read_bytes() == expected
    models.prepare_file(tmp_path, item, verify_only=True)

    existing.write_bytes(b'x' * len(expected))
    with pytest.raises(ValueError, match='SHA-256 mismatch'):
        models.prepare_file(tmp_path, item)
    assert existing.read_bytes() == b'x' * len(expected)
