"""Copy pinned OCR browser libraries and models into Worker static assets."""

import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import shutil
from urllib.request import urlopen

from prepare_local import HERE


RELEASES = {
    "tesseract.js": "6.0.1",
    "tesseract.js-core": "6.0.0",
    "@tesseract.js-data/eng": "1.0.0",
    "@tesseract.js-data/kor": "1.0.0",
}
KOREAN_MODEL = "e12c65a915945e4c28e237a9b52bc4a8f39a0cec"
MODEL_FILES = {
    "kor.traineddata": "f888d4038348a0c3d25151e7f452bda0d74ca275b18cab146798bcbb94084fff",
    "LICENSE": "a6cba85bc92e0cff7a450b1d873c0eaa2e9fc96bf472df0247a26bec77bf3ff9",
}


def model_file(cache, filename):
    path = cache / filename
    if path.is_file():
        data = path.read_bytes()
        if sha256(data).hexdigest() == MODEL_FILES[filename]:
            return data
    source = f"https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/{KOREAN_MODEL}/{filename}"
    with urlopen(source, timeout=30) as response:
        data = response.read(20 * 1024 * 1024)
    if sha256(data).hexdigest() != MODEL_FILES[filename]:
        raise ValueError(f"Korean OCR model integrity check failed: {filename}")
    cache.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def stage_ocr(dependencies, snapshot):
    directory = snapshot.resolve()
    if not directory.is_relative_to(HERE / ".local") or not (directory / "wrangler.json").is_file():
        raise ValueError("Choose a Workers team snapshot")
    modules = dependencies.resolve() / "node_modules"
    for package, expected in RELEASES.items():
        config = json.loads((modules / package / "package.json").read_text(encoding="utf-8"))
        if config["version"] != expected:
            raise ValueError(f"Unexpected version for {package}: {config['version']}")

    files = {}
    for filename in ("tesseract.min.js", "worker.min.js", "tesseract.min.js.LICENSE.txt", "worker.min.js.LICENSE.txt"):
        files[filename] = modules / "tesseract.js/dist" / filename
    for filename in ("tesseract-core.wasm.js", "tesseract-core-simd.wasm.js",
                     "tesseract-core-lstm.wasm.js", "tesseract-core-simd-lstm.wasm.js"):
        files["core/" + filename] = modules / "tesseract.js-core" / filename
    for language in ("kor", "eng"):
        files[f"lang/{language}.traineddata.gz"] = modules / f"@tesseract.js-data/{language}/4.0.0_best_int/{language}.traineddata.gz"
    files["lang/detailed/eng.traineddata.gz"] = files["lang/eng.traineddata.gz"]
    files["LICENSE-TESSERACT-JS.txt"] = modules / "tesseract.js/LICENSE.md"
    files["LICENSE-TESSERACT-CORE.txt"] = modules / "tesseract.js-core/LICENSE"
    files["TESSDATA-README.txt"] = modules / "@tesseract.js-data/eng/README.md"
    for filename, source in files.items():
        destination = directory / "assets/ocr" / filename
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    cache = dependencies.resolve() / "tessdata-best" / KOREAN_MODEL
    korean = model_file(cache, "kor.traineddata")
    license_text = model_file(cache, "LICENSE")
    (directory / "assets/ocr/lang/detailed/kor.traineddata.gz").write_bytes(gzip.compress(korean, compresslevel=6, mtime=0))
    (directory / "assets/ocr/LICENSE-TESSDATA-BEST.txt").write_bytes(license_text)
    return len(files) + 2


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("dependencies", type=Path)
    args.add_argument("snapshot", type=Path)
    inputs = args.parse_args()
    print(f"Staged {stage_ocr(inputs.dependencies, inputs.snapshot)} OCR files")
