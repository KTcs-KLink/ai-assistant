"""Install or verify the pinned BGE-M3 files used by the local 8890 encoder."""

from argparse import ArgumentParser
from dataclasses import dataclass
from hashlib import file_digest, sha256
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen


ORIGIN = 'https://huggingface.co/BAAI/bge-m3/resolve'
TOKENIZER = '5617a9f61b028005a4858fdac845db406aefb181'
WEIGHTS = '9a0624b896d81da7492a910ffa53731274b6cf3d'
CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class ModelFile:
    revision: str
    name: str
    size: int
    digest: str


FILES = (
    ModelFile(TOKENIZER, 'config.json', 687,
              '26159e7ad065073448460117eb24b7a4572f6f4e78eadff65dc0a11c052449fa'),
    ModelFile(TOKENIZER, 'tokenizer.json', 17098108,
              '21106b6d7dab2952c1d496fb21d5dc9db75c28ed361a05f5020bbba27810dd08'),
    ModelFile(TOKENIZER, 'tokenizer_config.json', 444,
              'a62b2b6784f990259fddef5f16388693a8043be4f69179e6a5257eeb3f9abac4'),
    ModelFile(TOKENIZER, 'special_tokens_map.json', 964,
              '8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835'),
    ModelFile(TOKENIZER, 'sentencepiece.bpe.model', 5069051,
              'cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865'),
    ModelFile(WEIGHTS, 'model.safetensors', 2271064456,
              '993b2248881724788dcab8c644a91dfd63584b6e5604ff2037cb5541e1e38e7e'),
)


def verify(path, item):
    if not path.is_file() or path.stat().st_size != item.size:
        raise ValueError(f'Unexpected file size for {path}.')
    with path.open('rb') as stream:
        if file_digest(stream, 'sha256').hexdigest() != item.digest:
            raise ValueError(f'SHA-256 mismatch for {path}.')


def prepare_file(root, item, *, verify_only=False):
    path = root / item.revision / item.name
    if path.exists() or path.is_symlink():
        verify(path, item)
        print(f'Verified {item.name}', flush=True)
        return
    if verify_only:
        raise ValueError(f'Missing {path}. Run this script without --verify-only to download it.')

    path.parent.mkdir(parents=True, exist_ok=True)
    print(f'Downloading {item.name} ({item.size:,} bytes)', flush=True)
    digest = sha256()
    size = 0
    temp_path = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=f'{item.name}.', suffix='.part', delete=False) as temp:
            temp_path = Path(temp.name)
            with urlopen(f'{ORIGIN}/{item.revision}/{item.name}', timeout=60) as source:
                while chunk := source.read(CHUNK_SIZE):
                    size += len(chunk)
                    if size > item.size:
                        raise ValueError(f'Unexpected download size for {item.name}.')
                    digest.update(chunk)
                    temp.write(chunk)
        if size != item.size or digest.hexdigest() != item.digest:
            raise ValueError(f'Download integrity check failed for {item.name}.')
        try:
            os.link(temp_path, path)
        except FileExistsError:
            verify(path, item)
        print(f'Verified {item.name}', flush=True)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--verify-only', action='store_true', help='Check the cache without downloading files')
    args = parser.parse_args()
    root = Path.home() / '.cache/huggingface/hub/models--BAAI--bge-m3/snapshots'
    try:
        for item in FILES:
            prepare_file(root, item, verify_only=args.verify_only)
    except (OSError, ValueError) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
