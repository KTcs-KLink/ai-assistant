from hashlib import sha256
import json
from zipfile import ZipFile

import pytest

from scripts import setup_team_windows as setup


def write_bundle(path, manifest, assets):
    with ZipFile(path, 'w') as bundle:
        bundle.writestr(setup.MANIFEST_NAME, json.dumps(manifest))
        for name, data in assets.items():
            bundle.writestr(name, data)


def test_verified_zip_is_installed_once_and_reused(tmp_path):
    name = 'rag/source-originals/example.pdf'
    data = b'sample PDF'
    manifest = {'files': {name: {'bytes': len(data), 'sha256': sha256(data).hexdigest()}}}
    archive = tmp_path / 'approved.zip'
    state = tmp_path / 'state'
    write_bundle(archive, manifest, {name: data})

    directory = setup.prepare_assets(archive, state, manifest)
    assert (directory / name).read_bytes() == data
    assert setup.prepare_assets(archive, state, manifest) == directory
    assert setup.prepare_assets(directory, state, manifest) == directory

    (directory / name).write_bytes(b'x' * len(data))
    with pytest.raises(ValueError, match='SHA-256'):
        setup.prepare_assets(directory, state, manifest)


def test_wrong_or_additional_zip_members_are_not_installed(tmp_path):
    name = 'forms/example.txt'
    original = b'example'
    manifest = {'files': {name: {'bytes': len(original), 'sha256': sha256(original).hexdigest()}}}
    archive = tmp_path / 'modified.zip'
    state = tmp_path / 'state'
    write_bundle(archive, manifest, {name: original, '../unexpected.txt': b'wrong path'})

    with pytest.raises(ValueError, match='ZIP'):
        setup.prepare_assets(archive, state, manifest)
    assert not state.exists()

    write_bundle(archive, manifest, {name: b'x' * len(original)})
    with pytest.raises(ValueError, match='SHA-256'):
        setup.prepare_assets(archive, state, manifest)
    assert not list(state.iterdir())
