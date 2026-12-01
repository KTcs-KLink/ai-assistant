"""Restore the matching forms from a locally available, authorized asset package."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Root of the approved local form package')
    args = parser.parse_args()
    source = args.source.resolve()
    release = json.loads((ROOT/'demo-data/release-assets.json').read_text(encoding='utf-8'))
    files, unverified = [], []
    for item in release['form_files']:
        name = Path(item['path'])
        original, target = (source/name).resolve(), (ROOT/name).resolve()
        if not original.is_relative_to(source) or not target.is_relative_to(ROOT):
            parser.error('Check the form manifest paths.')
        if not original.is_file() or sha256(original.read_bytes()).hexdigest() != item['sha256']:
            unverified.append(name.as_posix())
        else:
            files.append((original, target))
    if unverified:
        parser.error('Missing or different form files:\n' + '\n'.join(unverified))
    for original, target in files:
        if original != target:
            target.parent.mkdir(parents=True, exist_ok=True)
            copyfile(original, target)
    print(f'{len(files)} form files matched the release manifest.')


if __name__ == '__main__':
    main()
