"""Bind immutable full-HR retrieval windows to real, resumable BGE-M3 vectors.

No source, classification, golden answer, or prior index is modified here.
The existing loopback GPU encoder is shared; this process never starts/stops it.
"""
from __future__ import annotations
import os
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
from pathlib import Path
import argparse
from datetime import datetime, timezone
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "outputs/kepco_hr_full_20261102"
OUT = ROOT / "outputs/kepco_hr_full_eval_960_20261102"
INDEX = OUT / "indexes"
OLD = ROOT / "outputs/kepco_hr_retrieval_960_20261102"
GOLD = ROOT / "outputs/kepco_hr_gold_960_20261102/data/golden_set.jsonl"
MODEL = "BAAI/bge-m3"
REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
WEIGHTS = "993b2248881724788dcab8c644a91dfd63584b6e5604ff2037cb5541e1e38e7e"
IDENTITY = dict(model=MODEL, revision=REVISION, weights_sha256=WEIGHTS, dimension=1024,
                pooling="CLS_then_FP32_L2", dtype="FP16", stored_vectors="FP32", truncation=False)


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1048576), b""):
            digest.update(block)
    return digest.hexdigest()


def text_sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def numeric_identity(runtime):
    keys = list(IDENTITY) + ["torch", "transformers", "tokenizers", "torch_directml", "adapter", "attention", "loader", "tokenizer_json_sha256"]
    return {key:runtime.get(key) for key in keys}


def numeric_fingerprint(runtime):
    return text_sha(json.dumps(numeric_identity(runtime), sort_keys=True, separators=(",", ":")))


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def records(path):
    with Path(path).open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def now():
    return datetime.now(timezone.utc).isoformat()


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    for attempt in range(10):
        try:
            temp.replace(path)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(.1 * (attempt+1))


def save_array(path, values):
    path = Path(path)
    temp = path.with_suffix(".tmp.npy")
    np.save(temp, values, allow_pickle=False)
    temp.replace(path)


def validate_array(array, count):
    if (array.shape != (count, 1024) or array.dtype != np.float32 or not np.isfinite(array).all()
            or float(np.max(np.abs(np.linalg.norm(array, axis=1)-1), initial=0)) >= 1e-4):
        raise ValueError("VECTOR_ORDER_SHAPE_DTYPE_FINITE_OR_NORM_INVALID")


def health(url):
    with urllib.request.urlopen(url + "/health", timeout=10) as response:
        value = json.load(response)
    if value.get("ready") is not True or any(value.get(key) != expected for key, expected in IDENTITY.items()):
        raise ValueError("EXACT_BGE_ENCODER_IDENTITY_REQUIRED")
    if value.get("transformers") != "4.45.2" or value.get("tokenizers") != "0.20.3":
        raise ValueError("CANONICAL_ENCODER_TOKENIZER_VERSIONS_REQUIRED")
    if value.get("index", {}).get("index_state") == "BUILDING":
        raise ValueError("SHARED_ENCODER_BUSY_BUILDING_ITS_OWN_INDEX")
    if value.get("numeric_reference_state") != "PASSED" or value.get("parameter_readback_passed") is not True:
        raise ValueError("INDEPENDENT_REFERENCE_AND_RESIDENT_PARAMETER_CHECK_REQUIRED")
    count = value.get("resident_encoder_layer_count", 0)
    value.setdefault("resident_encoder_layer_count", count)
    value.setdefault("streamed_encoder_layer_count", 24-count)
    return value


def embed_batch(url, texts):
    if not 1 <= len(texts) <= 64:
        raise ValueError("BATCH_SIZE")
    request = urllib.request.Request(url + "/embed_batch", data=json.dumps({"texts": texts}, ensure_ascii=False).encode(),
                                     headers={"Content-Type": "application/json"})
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=600 if len(texts)>8 else 120) as response:
        value = json.load(response)
    if any(value.get(key) != expected for key, expected in dict(model=MODEL, revision=REVISION, weights_sha256=WEIGHTS, dimension=1024).items()):
        raise ValueError("BATCH_RESPONSE_IDENTITY_REQUIRED")
    vector = np.asarray(value["vectors"], dtype=np.float32)
    validate_array(vector, len(texts))
    flags = value.get("cached")
    if not isinstance(flags, list) or len(flags) != len(texts) or any(type(flag) is not bool for flag in flags):
        raise ValueError("BATCH_CACHE_FLAGS_INVALID")
    return vector, dict(wall_seconds=time.perf_counter()-started, cached=flags, service_elapsed_ms=value.get("elapsed_ms"))


def source_windows():
    path = BASE / "indexes/windows.jsonl"
    meta = read(BASE / "indexes/windows.meta.json")
    if meta["windows_sha256"] != sha(path) or meta["source_sha256"] != sha(BASE / "data/reviewed_units.jsonl"):
        raise ValueError("IMMUTABLE_FULL_HR_SOURCE_HASH_MISMATCH")
    if meta["model"] != MODEL or meta["revision"] != REVISION or meta["truncation"] is not False:
        raise ValueError("WINDOW_MODEL_OR_TRUNCATION_MISMATCH")
    rows = records(path)
    if len(rows) != 8511 or len({row["id"] for row in rows}) != len(rows):
        raise ValueError("FULL_WINDOW_ID_COVERAGE_MISMATCH")
    for row in rows:
        if (row["retrieval_text_sha256"] != text_sha(row["retrieval_text"]) or not 0 < row["bge_tokens"] <= 700
                or row.get("retrieval_only") is not True):
            raise ValueError("RETRIEVAL_WINDOW_IDENTITY_OR_LIMIT_MISMATCH")
    check = read(BASE / "validation/canonical_tokenizer_recheck.json")
    if (check.get("state") != "PASSED" or check.get("windows_sha256") != meta["windows_sha256"]
            or check.get("checked") != 8511 or check.get("mismatch_count") != 0):
        raise ValueError("EXISTING_CANONICAL_TOKENIZER_RECHECK_REQUIRED")
    return rows, meta


def pilot(url, rows, encoder):
    chosen = sorted(rows, key=lambda row: (-row["bge_tokens"], row["id"]))[:8]
    result, timings = [], []
    for offset in range(0, 8, 4):
        batch = chosen[offset:offset+4]
        values, info = embed_batch(url, [row["retrieval_text"] for row in batch])
        result.extend(values)
        timings.append(dict(ids=[row["id"] for row in batch], batch_size=len(batch), tokens=[row["bge_tokens"] for row in batch], **info))
    values = np.stack(result).astype(np.float32)
    validate_array(values, 8)
    save_array(INDEX / "pilot_vectors.npy", values)
    value = dict(state="PASSED", at=now(), model=MODEL, revision=REVISION, weights_sha256=WEIGHTS,
                 rows=8, ids=[row["id"] for row in chosen], max_tokens=max(row["bge_tokens"] for row in chosen),
                 batches=timings, vectors_sha256=sha(INDEX / "pilot_vectors.npy"), encoder_runtime=encoder,
                 full_dense_completed=False, other_processes_started_or_stopped=False)
    write(INDEX / "dense_pilot.json", value)
    print(json.dumps(dict(stage="real_gpu_pilot", state="PASSED", rows=8, seconds=sum(row["wall_seconds"] for row in timings))), flush=True)
    return value


def reuse_queries(url, encoder):
    old_source = OLD / "data/questions.jsonl"
    old_vector = OLD / "indexes/questions.npy"
    old_meta = read(OLD / "indexes/questions.json")
    questions = records(old_source)
    cases = records(GOLD)
    if len(cases) != 960 or len(questions) != 960:
        raise ValueError("FROZEN_960_QUERY_SET_REQUIRED")
    if (old_meta["source_sha256"] != sha(old_source) or old_meta["vectors_sha256"] != sha(old_vector)
            or old_meta["ids"] != [row["id"] for row in questions]
            or old_meta["model"] != MODEL or old_meta["revision"] != REVISION or old_meta["weights_sha256"] != WEIGHTS
            or old_meta.get("truncation") is not False or old_meta.get("normalized") is not True):
        raise ValueError("EXISTING_960_QUERY_IDENTITY_MISMATCH")
    for case, question in zip(cases, questions):
        if case["case_id"] != question["id"] or case["question"] != question["text"]:
            raise ValueError("GOLDEN_QUERY_ID_ORDER_OR_TEXT_CHANGED")
    prior_health = read(OLD / "provenance/encoder_health_before.json")
    after_health = read(OLD / "provenance/encoder_health_after.json")
    if prior_health != after_health or any(prior_health.get(key) != value for key, value in IDENTITY.items()):
        raise ValueError("OLD_QUERY_ENCODER_IDENTITY_OR_NUMERIC_MODE_MISMATCH")
    values = np.load(old_vector, allow_pickle=False)
    validate_array(values, 960)
    # Recompute three representative exact questions on the currently shared
    # encoder to detect an incompatible query transform or numeric runtime.
    sample_indices = [0, 480, 959]
    fresh, info = embed_batch(url, [questions[index]["text"] for index in sample_indices])
    reference = values[sample_indices]
    cosine = (reference*fresh).sum(axis=1)
    max_abs = np.max(np.abs(reference-fresh), axis=1)
    if float(np.min(cosine)) < .9999:
        raise ValueError("EXISTING_QUERY_VECTOR_SPOTCHECK_FAILED")
    path = INDEX / "queries.npy"
    save_array(path, values)
    meta = dict(**IDENTITY, rows=960, ids=[row["id"] for row in questions], questions=[row["text"] for row in questions],
                question_sha256=[text_sha(row["text"]) for row in questions], source_sha256=sha(old_source),
                golden_set_sha256=sha(GOLD), vectors_sha256=sha(path), normalized=True, numeric_storage="float32",
                reused_exact_vectors=960, newly_computed_question_vectors=0, query_preprocessing="exact raw question; no prefix; no answers",
                reuse_source=old_vector.relative_to(ROOT).as_posix(), reuse_source_meta_sha256=sha(OLD / "indexes/questions.json"),
                reuse_source_before_health_sha256=sha(OLD / "provenance/encoder_health_before.json"),
                reuse_source_after_health_sha256=sha(OLD / "provenance/encoder_health_after.json"),
                origin_encoder_runtime=prior_health, numeric_runtime_identity=numeric_identity(encoder),
                numeric_runtime_fingerprint_sha256=numeric_fingerprint(encoder),
                numeric_runtime_binding="Exact 960 old-vector hashes and raw query text preserved; compatibility with current verified encoder sampled on three exact queries; 960 vectors were reused, not all recomputed.",
                spotcheck=dict(indices=sample_indices, newly_recomputed_vectors=3, cosine=cosine.tolist(), max_absolute_difference=max_abs.tolist(),
                               minimum_cosine_required=.9999, all_passed=True, request_info=info),
                encoder_runtime=encoder, at=now())
    write(INDEX / "queries_vectors.json", meta)
    print(json.dumps(dict(stage="query_vectors_ready", rows=960, reused=960, real_encoder_spotchecks=3)), flush=True)
    return meta


def compatible_document_vectors(windows, encoder, source_meta):
    """Reuse only identical window text under the same complete numeric runtime."""
    complete = ROOT / "outputs/kepco_hr_complete_20261102/indexes"
    if not all((complete/name).is_file() for name in ("vectors.npy", "vectors.json", "windows.jsonl", "windows.meta.json")):
        return {}, dict(reused_identical_windows=0, reason="NO_COMPATIBLE_PRIOR_INDEX")
    meta = read(complete / "vectors.json")
    window_meta = read(complete / "windows.meta.json")
    if (meta["vectors_sha256"] != sha(complete / "vectors.npy") or meta["windows_sha256"] != sha(complete / "windows.jsonl")
            or window_meta["windows_sha256"] != meta["windows_sha256"] or meta.get("normalized") is not True
            or meta.get("truncation") is not False
            or window_meta["tokenizer_provenance"]["fingerprint_sha256"] != source_meta["tokenizer_provenance"]["fingerprint_sha256"]):
        raise ValueError("PRIOR_DOCUMENT_INDEX_IDENTITY_MISMATCH")
    runtime = meta["encoder_runtime"]
    keys = list(IDENTITY) + ["torch", "transformers", "tokenizers", "torch_directml", "adapter", "attention", "loader", "tokenizer_json_sha256"]
    if any(runtime.get(key) != encoder.get(key) for key in keys):
        info = dict(reused_identical_windows=0, reason="PRIOR_DOCUMENT_NUMERIC_RUNTIME_MISMATCH_NO_REUSE",
                    source=complete.relative_to(ROOT).as_posix(), source_files_modified=False, at=now())
        write(INDEX / "document_vector_reuse.json", info)
        return {}, info
    old_rows = records(complete / "windows.jsonl")
    if meta["ids"] != [row["id"] for row in old_rows] or len(set(meta["ids"])) != len(old_rows):
        raise ValueError("PRIOR_DOCUMENT_VECTOR_ORDER_MISMATCH")
    array = np.load(complete / "vectors.npy", allow_pickle=False)
    validate_array(array, len(old_rows))
    target = {row["id"]:row for row in windows}
    lookup = {}
    for row, vector in zip(old_rows, array):
        current = target.get(row["id"])
        if current is None:
            continue
        keys = ("retrieval_text", "retrieval_text_sha256", "bge_tokens", "text_sha256", "start", "end", "unit_record_id")
        if any(row.get(key) != current.get(key) for key in keys):
            continue
        if text_sha(row["retrieval_text"]) != row["retrieval_text_sha256"]:
            raise ValueError("PRIOR_DOCUMENT_RETRIEVAL_TEXT_HASH_MISMATCH")
        lookup[row["id"]] = vector
    info = dict(state="VERIFIED_EXACT_REUSE", source=complete.relative_to(ROOT).as_posix(),
                source_vectors_sha256=sha(complete / "vectors.npy"), source_windows_sha256=sha(complete / "windows.jsonl"),
                source_meta_sha256=sha(complete / "vectors.json"), source_rows=len(old_rows),
                reused_identical_windows=len(lookup), nonmatching_prior_windows=len(old_rows)-len(lookup),
                ids=sorted(lookup), match_keys=["window ID", "retrieval text exact", "retrieval text SHA256", "source unit/range", "BGE token count"],
                numeric_runtime_keys_checked=list(IDENTITY)+["torch", "transformers", "tokenizers", "torch_directml", "adapter", "attention", "loader", "tokenizer_json_sha256"],
                source_files_modified=False, at=now())
    write(INDEX / "document_vector_reuse.json", info)
    print(json.dumps(dict(stage="verified_identical_window_reuse", reused=len(lookup), prior_rows=len(old_rows))), flush=True)
    return lookup, info


def cpu_reference(url, window_reference=False):
    """Three exact-query controls, original FP32 parameters and official HF layers.

    Keep one encoder layer in memory at a time. The original word embedding
    table is memory-mapped and only requested token rows are materialized.
    Official embeddings receive those rows plus the *original* position IDs.
    Pooler output is unused because BGE uses last_hidden_state[:, 0, :].
    """
    import gc
    import struct
    from types import SimpleNamespace
    import torch
    import transformers
    import tokenizers
    from accelerate import init_empty_weights
    from transformers import AutoTokenizer, AutoConfig
    from transformers.modeling_utils import PreTrainedModel
    from transformers.models.xlm_roberta.modeling_xlm_roberta import (
        XLMRobertaEmbeddings, XLMRobertaLayer, create_position_ids_from_input_ids)
    if transformers.__version__ != "4.45.2" or tokenizers.__version__ != "0.20.3":
        raise ValueError("CPU_REFERENCE_REQUIRES_CANONICAL_TRANSFORMERS_ENVIRONMENT")
    torch.set_num_threads(2)
    checkpoint = Path.home() / ".cache/huggingface/hub/models--BAAI--bge-m3/snapshots/9a0624b896d81da7492a910ffa53731274b6cf3d/model.safetensors"
    tokenizer_path = checkpoint.parent.parent / REVISION
    if sha(checkpoint) != WEIGHTS:
        raise ValueError("CPU_REFERENCE_CHECKPOINT_HASH_MISMATCH")
    with checkpoint.open("rb") as handle:
        header_size = struct.unpack("<Q", handle.read(8))[0]
        header = json.loads(handle.read(header_size))
    def mapped(name):
        info = header[name]
        if info["dtype"] != "F32":
            raise ValueError("REFERENCE_PARAMETER_DTYPE")
        return np.memmap(checkpoint, mode="r", dtype="<f4", offset=8+header_size+info["data_offsets"][0], shape=tuple(info["shape"]))
    def tensor(name):
        return torch.from_numpy(np.array(mapped(name), dtype=np.float32, copy=True))
    source = records(OLD / "data/questions.jsonl")
    indices = [0, 480, 600]
    selected = [source[index] for index in indices]
    if window_reference:
        chosen = max(records(BASE / "indexes/windows.jsonl"), key=lambda row: (row["bge_tokens"], row["id"]))
        selected = [dict(id=chosen["id"], text=chosen["retrieval_text"])]
        indices = []
    tokenizer = AutoTokenizer.from_pretrained(tokenizer_path, use_fast=True, local_files_only=True)
    config = AutoConfig.from_pretrained(tokenizer_path, local_files_only=True)
    config._attn_implementation = "eager"
    encoded = tokenizer([row["text"] for row in selected], padding=True, truncation=False, add_special_tokens=True, return_tensors="pt")
    ids, attention = encoded["input_ids"], encoded["attention_mask"]
    positions = create_position_ids_from_input_ids(ids, config.pad_token_id, 0)
    word_rows = torch.from_numpy(np.array(mapped("embeddings.word_embeddings.weight")[ids.numpy()], dtype=np.float32, copy=True))
    with init_empty_weights():
        embeddings = XLMRobertaEmbeddings(config)
    assigned = []
    for name, parameter in list(embeddings.named_parameters()):
        if name == "word_embeddings.weight":
            continue
        actual = tensor("embeddings." + name)
        if actual.shape != parameter.shape:
            raise ValueError("REFERENCE_EMBEDDING_PARAMETER_SHAPE")
        parent, leaf = name.rsplit(".", 1)
        embeddings.get_submodule(parent).register_parameter(leaf, torch.nn.Parameter(actual, requires_grad=False))
        assigned.append(name)
    embeddings.eval()
    if any(parameter.device.type == "meta" for name, parameter in embeddings.named_parameters() if name != "word_embeddings.weight"):
        raise ValueError("REFERENCE_NON_WORD_EMBEDDING_PARAMETER_NOT_LOADED")
    extended_mask = PreTrainedModel.get_extended_attention_mask(
        SimpleNamespace(dtype=torch.float32, config=config), attention, ids.shape, dtype=torch.float32)
    started = time.monotonic()
    layer_checks = []
    with torch.no_grad():
        hidden = embeddings(inputs_embeds=word_rows, position_ids=positions, token_type_ids=torch.zeros_like(ids))
        del embeddings, word_rows
        gc.collect()
        for index in range(config.num_hidden_layers):
            with init_empty_weights():
                layer = XLMRobertaLayer(config)
            names = list(layer.state_dict())
            state = {name:tensor(f"encoder.layer.{index}." + name) for name in names}
            result = layer.load_state_dict(state, strict=True, assign=True)
            if result.missing_keys or result.unexpected_keys or any(parameter.device.type != "cpu" or parameter.dtype != torch.float32 for parameter in layer.parameters()):
                raise ValueError("REFERENCE_LAYER_STRICT_PARAMETER_LOAD")
            layer.eval()
            if any(module.training for module in layer.modules()):
                raise ValueError("REFERENCE_DROPOUT_NOT_DISABLED")
            hidden = layer(hidden, attention_mask=extended_mask, output_attentions=False)[0]
            layer_checks.append(dict(layer=index, tensors=len(names), strict_load=True, dtype="float32", eval=True, output_finite=bool(torch.isfinite(hidden).all())))
            if not layer_checks[-1]["output_finite"]:
                raise ValueError("REFERENCE_NONFINITE_HIDDEN_STATE")
            del layer, state, result
            gc.collect()
            print(json.dumps(dict(stage="cpu_fp32_reference", completed_layers=index+1, total_layers=config.num_hidden_layers, seconds=round(time.monotonic()-started, 2))), flush=True)
        values = torch.nn.functional.normalize(hidden[:, 0, :].float(), p=2, dim=1).cpu().numpy().astype(np.float32)
    validate_array(values, len(selected))
    path = INDEX / ("long_window_cpu_reference.npy" if window_reference else "cpu_reference.npy")
    save_array(path, values)
    frozen = np.load(OLD / "indexes/questions.npy", allow_pickle=False)[indices] if not window_reference else None
    current, info = embed_batch(url, [row["text"] for row in selected])
    report = dict(state="REFERENCE_COMPUTED", model=MODEL, revision=REVISION, weights_sha256=WEIGHTS,
                  tokenizer_json_sha256=sha(tokenizer_path / "tokenizer.json"), transformers=transformers.__version__,
                  tokenizers=tokenizers.__version__, torch=torch.__version__, runtime="CPU_FP32_ORIGINAL_WEIGHTS_OFFICIAL_LAYER_STREAM",
                  source_dtype="FP32", execution_dtype="FP32", pooling="CLS_then_FP32_L2", rows=len(selected),
                  indices=indices, ids=[row["id"] for row in selected], question_sha256=[text_sha(row["text"]) for row in selected],
                  token_ids=ids.tolist(), position_ids=positions.tolist(), attention_mask=attention.tolist(),
                  extended_mask_dtype=str(extended_mask.dtype), official_embeddings=True,
                  original_word_rows_gathered_only=True, explicit_original_position_ids=True,
                  non_word_embedding_parameters_loaded=assigned, encoder_layers=layer_checks,
                  last_hidden_state_equivalence="Official XLMRoberta embeddings followed by all 24 official encoder layers with the HF additive attention mask; no pooler because BGE consumes CLS last_hidden_state.",
                  vectors_sha256=sha(path), old_query_cosine=(values*frozen).sum(axis=1).tolist() if frozen is not None else None,
                  compared_encoder_url=url, compared_encoder_cosine=(values*current).sum(axis=1).tolist(),
                  old_query_max_abs=np.max(np.abs(values-frozen),axis=1).tolist() if frozen is not None else None,
                  compared_encoder_max_abs=np.max(np.abs(values-current),axis=1).tolist(),
                  elapsed_seconds=time.monotonic()-started, current_request=info, at=now(),
                  scope="One 700-token document-window numeric control" if window_reference else "Three query numeric controls; not whole-corpus model validation or retrieval evaluation")
    if window_reference:
        report.update(state="PASSED" if float(np.min((values*current).sum(axis=1))) >= .9999 else "FAILED",
                      minimum_cosine_required=.9999)
    write(INDEX / ("long_window_cpu_reference.json" if window_reference else "cpu_reference.json"), report)
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return report


class VerifiedLayerEncoder:
    """Original word rows on CPU; verified official FP16 encoder layers on GPU.

    This bypasses the giant flattened word-table GPU copy path. No attention,
    positional logic, model weights, pooling, or input text is replaced.
    """
    def __init__(self, resident=0, long_microbatch=2, short_microbatch=4):
        import gc
        import struct
        import threading
        import torch
        import torch_directml
        import transformers
        import tokenizers
        from importlib.metadata import version
        from accelerate import init_empty_weights
        from transformers import AutoTokenizer, AutoConfig
        from transformers.models.xlm_roberta.modeling_xlm_roberta import XLMRobertaEmbeddings, XLMRobertaLayer
        self.torch, self.directml, self.gc = torch, torch_directml, gc
        self.init_empty_weights, self.layer_class = init_empty_weights, XLMRobertaLayer
        self.lock = threading.Lock()
        self.long_microbatch, self.short_microbatch = long_microbatch, short_microbatch
        torch.set_num_threads(2)
        self.path = Path.home() / ".cache/huggingface/hub/models--BAAI--bge-m3/snapshots/9a0624b896d81da7492a910ffa53731274b6cf3d/model.safetensors"
        self.tok_path = self.path.parent.parent / REVISION
        if sha(self.path) != WEIGHTS or transformers.__version__ != "4.45.2" or tokenizers.__version__ != "0.20.3":
            raise ValueError("VERIFIED_ENCODER_FIXED_SNAPSHOT_OR_BACKEND_MISMATCH")
        with self.path.open("rb") as handle:
            self.header_size = struct.unpack("<Q", handle.read(8))[0]
            self.header = json.loads(handle.read(self.header_size))
        self.tok = AutoTokenizer.from_pretrained(self.tok_path, use_fast=True, local_files_only=True)
        self.config = AutoConfig.from_pretrained(self.tok_path, local_files_only=True)
        self.config._attn_implementation = "eager"
        names = [torch_directml.device_name(i).rstrip("\x00") for i in range(torch_directml.device_count())]
        selected = next(i for i, name in enumerate(names) if "NVIDIA" in name)
        self.device = torch_directml.device(selected)
        self.word_table = self.mapped("embeddings.word_embeddings.weight")
        self.parameter_checks = {}
        with init_empty_weights():
            self.embeddings = XLMRobertaEmbeddings(self.config)
        self.load_parameters(self.embeddings, "embeddings.", skip={"word_embeddings.weight"})
        self.layers = {}
        self.runtime = dict(**IDENTITY, torch=torch.__version__, transformers=transformers.__version__,
                            tokenizers=tokenizers.__version__, numpy=np.__version__, torch_directml=version("torch-directml"),
                            adapter=names[selected], attention="eager", max_tokens=8192, inference_token_limit=700,
                            loader="CPU_WORD_GATHER_VERIFIED_OFFICIAL_ENCODER_LAYERS", word_embedding_gpu_table=False,
                            original_word_rows_cpu_gather=True, official_embeddings=True, official_encoder_layers=24,
                            tokenizer_json_sha256=sha(self.tok_path / "tokenizer.json"),
                            microbatch=short_microbatch, long_input_microbatch=long_microbatch, group_limit=64, api_max_batch=64, source_truncation=False,
                            resident_encoder_layers=False, resident_encoder_layer_count=0, streamed_encoder_layer_count=24,
                            numeric_reference_state="PENDING")
        control = read(INDEX / "cpu_reference.json")
        if control["weights_sha256"] != WEIGHTS or control.get("rows") != 3:
            raise ValueError("INDEPENDENT_FP32_CONTROL_REQUIRED")
        query_rows = records(OLD / "data/questions.jsonl")
        selected_rows = [query_rows[index] for index in control["indices"]]
        if [text_sha(row["text"]) for row in selected_rows] != control["question_sha256"]:
            raise ValueError("INDEPENDENT_CONTROL_INPUT_MISMATCH")
        reference = np.load(INDEX / "cpu_reference.npy", allow_pickle=False)
        started = time.perf_counter()
        values = self.encode([row["text"] for row in selected_rows])
        cosine = (values*reference).sum(axis=1)
        if float(np.min(cosine)) < .9999:
            write(INDEX / "verified_gpu_control.json", dict(state="FAILED", cosine=cosine.tolist(), at=now()))
            raise ValueError("VERIFIED_LAYER_STREAM_DOES_NOT_MATCH_ORIGINAL_CPU_REFERENCE")
        self.runtime.update(numeric_reference_state="PASSED", numeric_reference_minimum_cosine=float(np.min(cosine)),
                            numeric_reference_sha256=sha(INDEX / "cpu_reference.npy"))
        write(INDEX / "verified_gpu_control.json", dict(state="PASSED", cosine=cosine.tolist(),
              max_abs=np.max(np.abs(values-reference),axis=1).tolist(), seconds=time.perf_counter()-started,
              independent_reference_sha256=sha(INDEX / "cpu_reference.npy"), at=now()))
        print(json.dumps(dict(stage="verified_layer_stream_control", state="PASSED", cosine=cosine.tolist(), seconds=time.perf_counter()-started)), flush=True)
        if resident:
            self.layers = {index:self.load_layer(index) for index in range(resident)}
            # A full pass after all layers have been allocated detects a later
            # allocation/copy accidentally overwriting a previously loaded one.
            for index, layer in self.layers.items():
                self.verify_parameters(layer, f"encoder.layer.{index}.")
            self.verify_parameters(self.embeddings, "embeddings.", skip={"word_embeddings.weight"})
            values = self.encode([row["text"] for row in selected_rows])
            cosine = (values*reference).sum(axis=1)
            if float(np.min(cosine)) < .9999:
                raise ValueError("RESIDENT_ENCODER_FAILED_AFTER_ALL_LAYER_READBACK")
            self.runtime.update(resident_encoder_layers=True, resident_encoder_layer_count=len(self.layers),
                                streamed_encoder_layer_count=24-len(self.layers), resident_numeric_reference_cosine=cosine.tolist())
            print(json.dumps(dict(stage="verified_resident_encoder_control", state="PASSED", cosine=cosine.tolist())), flush=True)
        self.runtime.update(parameter_tensors_verified=len(self.parameter_checks), parameter_readback_passed=True)
        write(INDEX / "verified_parameter_readback.json", dict(state="PASSED", checks=self.parameter_checks, at=now(),
              word_embedding_policy="Original FP32 memmap token-row gather; unused giant word-table GPU parameter is deliberately never allocated",
              pooler_policy="Original pooler is not called by BGE CLS last_hidden_state pooling; no pooler parameters needed"))
        write(INDEX / "verified_encoder_runtime.json", self.runtime)

    def mapped(self, name):
        info = self.header[name]
        if info["dtype"] != "F32":
            raise ValueError("ORIGINAL_CHECKPOINT_PARAMETER_NOT_FP32")
        return np.memmap(self.path, mode="r", dtype="<f4", offset=8+self.header_size+info["data_offsets"][0], shape=tuple(info["shape"]))

    def expected_half(self, name):
        return np.array(self.mapped(name), dtype=np.float16, copy=True)

    def verify_parameters(self, module, prefix, skip=frozenset()):
        for name, parameter in module.named_parameters():
            if name in skip:
                continue
            expected = self.expected_half(prefix+name)
            actual = parameter.detach().cpu().numpy()
            if actual.dtype != np.float16 or not np.array_equal(actual, expected):
                raise ValueError("GPU_RESIDENT_PARAMETER_READBACK_MISMATCH:" + prefix+name)
            self.parameter_checks[prefix+name] = dict(shape=list(actual.shape), dtype="float16", full_tensor_values_exact=True,
                    fp16_sha256=hashlib.sha256(actual.tobytes()).hexdigest())
            del actual, expected

    def load_parameters(self, module, prefix, skip=frozenset()):
        torch = self.torch
        for name, parameter in list(module.named_parameters()):
            if name in skip:
                continue
            expected = self.expected_half(prefix+name)
            if tuple(expected.shape) != tuple(parameter.shape):
                raise ValueError("OFFICIAL_PARAMETER_SHAPE_MISMATCH")
            gpu = torch.from_numpy(expected).to(self.device)
            parent, leaf = name.rsplit(".",1)
            module.get_submodule(parent).register_parameter(leaf, torch.nn.Parameter(gpu, requires_grad=False))
            del expected, gpu
        module.eval()
        self.verify_parameters(module, prefix, skip)
        return module

    def load_layer(self, index):
        with self.init_empty_weights():
            layer = self.layer_class(self.config)
        return self.load_parameters(layer, f"encoder.layer.{index}.")

    def encode(self, texts):
        from types import SimpleNamespace
        from transformers.modeling_utils import PreTrainedModel
        from transformers.models.xlm_roberta.modeling_xlm_roberta import create_position_ids_from_input_ids
        torch = self.torch
        with self.lock, torch.no_grad():
            encoded = self.tok(texts, padding=True, truncation=False, add_special_tokens=True, return_tensors="pt")
            ids, masks = encoded["input_ids"], encoded["attention_mask"]
            if ids.shape[1] > 700 or len(texts) > 64:
                raise ValueError("VERIFIED_ENCODER_INPUT_LIMIT_NO_TRUNCATION")
            positions = create_position_ids_from_input_ids(ids, self.config.pad_token_id, 0)
            extended = PreTrainedModel.get_extended_attention_mask(
                SimpleNamespace(dtype=torch.float16, config=self.config), masks, ids.shape, dtype=torch.float16)
            hidden_cpu = np.empty((len(texts), ids.shape[1], 1024), dtype=np.float16)
            micro = self.long_microbatch if ids.shape[1] > 350 else self.short_microbatch
            for offset in range(0, len(texts), micro):
                active_ids = ids[offset:offset+micro]
                words = np.array(self.word_table[active_ids.numpy()], dtype=np.float16, copy=True)
                input_embeds = torch.from_numpy(words).to(self.device)
                active_positions = positions[offset:offset+micro].to(self.device)
                types = torch.zeros_like(active_ids).to(self.device)
                output = self.embeddings(inputs_embeds=input_embeds, position_ids=active_positions, token_type_ids=types)
                hidden_cpu[offset:offset+micro] = output.cpu().numpy()
                del words, input_embeds, active_positions, types, output
            for index in range(24):
                layer = self.layers.get(index)
                if layer is None:
                    layer = self.load_layer(index)
                for offset in range(0, len(texts), micro):
                    inputs = torch.from_numpy(hidden_cpu[offset:offset+micro]).to(self.device)
                    mask = extended[offset:offset+micro].to(self.device)
                    output = layer(inputs, attention_mask=mask, output_attentions=False)[0]
                    hidden_cpu[offset:offset+micro] = output.cpu().numpy()
                    del inputs, mask, output
                if index not in self.layers:
                    del layer
                    self.gc.collect()
            cls = torch.from_numpy(hidden_cpu[:,0,:].astype(np.float32, copy=True))
            values = torch.nn.functional.normalize(cls, p=2, dim=1).numpy().astype(np.float32)
            validate_array(values, len(texts))
            return values


def serve_verified(port, resident=0, long_microbatch=2, short_microbatch=4):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    encoder = VerifiedLayerEncoder(resident=resident, long_microbatch=long_microbatch, short_microbatch=short_microbatch)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def send(self, status, payload):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        def do_GET(self):
            if self.path != "/health":
                return self.send(404, dict(error="NOT_FOUND"))
            return self.send(200, dict(app_id="kepco-hr-full-eval-verified-bge-20261102", ready=True, **encoder.runtime))
        def do_POST(self):
            if self.path not in {"/embed", "/embed_batch"}:
                return self.send(404, dict(error="NOT_FOUND"))
            if self.headers.get("Origin"):
                return self.send(403, dict(error="SERVER_REQUESTS_ONLY"))
            try:
                size = int(self.headers.get("Content-Length",0))
                if not 0 < size < 600000:
                    raise ValueError("REQUEST_SIZE")
                body = json.loads(self.rfile.read(size))
                texts = [body["text"]] if self.path == "/embed" else body["texts"]
                if not isinstance(texts,list) or not 1 <= len(texts) <= 64 or any(not isinstance(text,str) or not 0<len(text)<=6000 for text in texts):
                    raise ValueError("BATCH_OR_TEXT_SIZE")
                started = time.perf_counter()
                values = encoder.encode(texts)
                common = dict(model=MODEL, revision=REVISION, weights_sha256=WEIGHTS, dimension=1024, elapsed_ms=(time.perf_counter()-started)*1000)
                if self.path == "/embed":
                    return self.send(200, dict(common, vector=values[0].tolist(), cached=False))
                return self.send(200, dict(common, vectors=values.tolist(), cached=[False]*len(texts)))
            except Exception as exc:
                return self.send(400, dict(error=type(exc).__name__, code=str(exc) if isinstance(exc,ValueError) else None))
    (INDEX / "verified_encoder.pid").write_text(str(os.getpid()), encoding="ascii")
    print(json.dumps(dict(stage="verified_encoder_ready", port=port, runtime=encoder.runtime)), flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


def build(url, batch_size=4):
    INDEX.mkdir(parents=True, exist_ok=True)
    windows, source_meta = source_windows()
    encoder = health(url)
    long_check = read(INDEX / "long_window_cpu_reference.json")
    long_ids = long_check.get("ids", [])
    source_by_id = {row["id"]:row for row in windows}
    if (long_check.get("weights_sha256") != WEIGHTS or len(long_ids) != 1 or long_ids[0] not in source_by_id
            or source_by_id[long_ids[0]]["bge_tokens"] != 700
            or long_check.get("question_sha256") != [source_by_id[long_ids[0]]["retrieval_text_sha256"]]
            or long_check.get("vectors_sha256") != sha(INDEX / "long_window_cpu_reference.npy")
            or min(long_check.get("compared_encoder_cosine", [-1])) < .9999):
        raise ValueError("LONG_700_TOKEN_INDEPENDENT_NUMERIC_CONTROL_REQUIRED")
    if encoder.get("tokenizer_json_sha256") != source_meta["tokenizer_provenance"]["tokenizer_files_sha256"]["tokenizer.json"]:
        raise ValueError("CANONICAL_TOKENIZER_FILE_MISMATCH")
    write(INDEX / "encoder_health_before.json", encoder)
    reuse_queries(url, encoder)
    prior_pilot_path = INDEX / "dense_pilot.json"
    prior_pilot = read(prior_pilot_path) if prior_pilot_path.is_file() else {}
    expected_pilot_ids = [row["id"] for row in sorted(windows, key=lambda row: (-row["bge_tokens"],row["id"]))[:8]]
    if (prior_pilot.get("state") == "PASSED" and prior_pilot.get("ids") == expected_pilot_ids
            and prior_pilot.get("vectors_sha256") == sha(INDEX / "pilot_vectors.npy")
            and numeric_fingerprint(prior_pilot.get("encoder_runtime",{})) == numeric_fingerprint(encoder)):
        validate_array(np.load(INDEX / "pilot_vectors.npy", allow_pickle=False), 8)
        print(json.dumps(dict(stage="numeric_identical_eight_window_pilot_reused", rows=8)), flush=True)
    else:
        pilot(url, windows, encoder)
    prior_vectors, reuse_info = compatible_document_vectors(windows, encoder, source_meta)
    shards = INDEX / "dense_shards"
    shards.mkdir(exist_ok=True)
    vectors = np.empty((len(windows), 1024), dtype=np.float32)
    # Length sorting reduces padding without changing final source-window order.
    plan = sorted(range(len(windows)), key=lambda index: (-windows[index]["bge_tokens"], windows[index]["id"]))
    started = time.monotonic()
    reused = requested = cache_hits = uncached = batches = prior_reused = 0
    core_runtime = numeric_identity(encoder)
    for offset in range(0, len(plan), 64):
        indices = plan[offset:offset+64]
        items = [windows[index] for index in indices]
        identity = text_sha(json.dumps(dict(ids=[row["id"] for row in items], texts=[row["retrieval_text_sha256"] for row in items], runtime=core_runtime), sort_keys=True, separators=(",", ":")))
        part_path = shards / (identity + ".npy")
        meta_path = part_path.with_suffix(".json")
        part = None
        if part_path.exists() and meta_path.exists():
            meta = read(meta_path)
            if meta.get("identity") != identity or meta.get("vectors_sha256") != sha(part_path):
                raise ValueError("CHECKPOINT_HASH_OR_INPUT_MISMATCH")
            part = np.load(part_path, allow_pickle=False)
            validate_array(part, len(items))
            reused += len(items)
        else:
            part = np.empty((len(items), 1024), dtype=np.float32)
            shard_info = []
            missing, reused_ids = [], []
            for index, item in enumerate(items):
                if item["id"] in prior_vectors:
                    part[index] = prior_vectors[item["id"]]
                    reused_ids.append(item["id"])
                    prior_reused += 1
                else:
                    missing.append(index)
            while missing:
                size = min(64 if encoder.get("api_max_batch") == 64 else 8 if items[missing[0]]["bge_tokens"] <= 350 else batch_size, len(missing))
                active = missing[:size]
                batch = [items[index] for index in active]
                values, info = embed_batch(url, [row["retrieval_text"] for row in batch])
                part[active] = values
                missing = missing[size:]
                requested += size
                cache_hits += sum(info["cached"])
                uncached += sum(not flag for flag in info["cached"])
                batches += 1
                shard_info.append(dict(rows=size, **info))
            validate_array(part, len(items))
            save_array(part_path, part)
            write(meta_path, dict(identity=identity, ids=[row["id"] for row in items], retrieval_text_sha256=[row["retrieval_text_sha256"] for row in items],
                                 vectors_sha256=sha(part_path), runtime=core_runtime, batches=shard_info,
                                 reused_prior_window_ids=reused_ids, prior_reuse_source_meta_sha256=reuse_info.get("source_meta_sha256"), at=now()))
        vectors[indices] = part
        progress = dict(state="RUNNING", stage="REAL_FULL_HR_BGE_EMBEDDINGS", completed=offset+len(items), total=len(windows),
                        model=MODEL, revision=REVISION, dimension=1024, requested_rows=requested, observed_uncached_rows=uncached,
                        encoder_cache_hits=cache_hits, checkpoint_reused_rows=reused, identical_prior_window_reuse_rows=prior_reused, batches=batches,
                        elapsed_seconds=round(time.monotonic()-started, 2), at=now())
        progress["remaining_seconds_linear_estimate"] = round(progress["elapsed_seconds"]/(offset+len(items))*(len(windows)-offset-len(items)),2)
        progress["remaining_estimate_is_not_guarantee"] = True
        write(INDEX / "embedding_progress.json", progress)
        print(json.dumps(progress), flush=True)
    validate_array(vectors, len(windows))
    after = health(url)
    if any(after.get(key) != value for key, value in core_runtime.items()):
        raise ValueError("ENCODER_CORE_RUNTIME_CHANGED")
    if sha(BASE / "indexes/windows.jsonl") != source_meta["windows_sha256"] or sha(BASE / "data/reviewed_units.jsonl") != source_meta["source_sha256"]:
        raise ValueError("SOURCE_CHANGED_DURING_EMBEDDING")
    path = INDEX / "windows.npy"
    save_array(path, vectors)
    meta = dict(**IDENTITY, ids=[row["id"] for row in windows], rows=len(windows), normalized=True,
                source_sha256=source_meta["source_sha256"], windows_sha256=source_meta["windows_sha256"], vectors_sha256=sha(path),
                encoder_runtime=encoder, numeric_storage="float32", max_bge_tokens=700, retrieval_only=True,
                numeric_runtime_identity=core_runtime, numeric_runtime_fingerprint_sha256=numeric_fingerprint(encoder),
                complete_articles_modified=False, golden_used_for_document_inclusion=False, contextual_prefix=False,
                requested_rows_this_run=requested, observed_uncached_rows_this_run=uncached,
                encoder_cache_hits_this_run=cache_hits, checkpoint_reused_rows_this_run=reused,
                identical_prior_window_reuse_rows_this_run=prior_reused,
                compatible_prior_index=dict(source=reuse_info.get("source"), source_meta_sha256=reuse_info.get("source_meta_sha256"), identical_rows=len(prior_vectors)),
                batch_requests=batches, elapsed_seconds=time.monotonic()-started, at=now())
    write(INDEX / "windows_vectors.json", meta)
    write(INDEX / "encoder_health_after.json", after)
    check = dict(state="PASSED", windows=8511, queries=960, searchable_source_units=len({row["unit_record_id"] for row in windows}),
                 all_window_ids_unique=True, all_window_retrieval_text_hashes_match=True, source_hash_unchanged=True,
                 window_order_exact=True, dimension=1024, dtype="float32", normalized=True, finite=True,
                 maximum_window_norm_error=float(np.max(np.abs(np.linalg.norm(vectors, axis=1)-1))),
                 windows_vectors_sha256=sha(path), query_vectors_sha256=sha(INDEX / "queries.npy"),
                 exact_model_runtime=True, source_truncation=False, semantic_quality_evaluated=False, at=now())
    write(INDEX / "validation.json", check)
    failure_path = INDEX / "embedding_failure.json"
    if failure_path.exists():
        original = read(failure_path)
        write(INDEX / "historical_initial_embedding_failure.json", original)
        write(failure_path, dict(state="RESOLVED", initial_failure_preserved="historical_initial_embedding_failure.json",
              resolution="Rejected incompatible prior GPU service; used independently validated original-weight encoder and completed all full-source windows", at=now()))
    write(INDEX / "embedding_progress.json", dict(progress, state="COMPLETED", stage="FULL_HR_DENSE_READY", completed=8511, at=now()))
    print(json.dumps(dict(stage="full_hr_dense_ready", state="COMPLETED", rows=8511, query_rows=960, seconds=meta["elapsed_seconds"])), flush=True)
    return meta


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--encoder-url", default="http://127.0.0.1:8815")
    parser.add_argument("--batch-size", type=int, choices=[1, 2, 4], default=4)
    parser.add_argument("--cpu-reference-only", action="store_true")
    parser.add_argument("--long-window-reference-only", action="store_true")
    parser.add_argument("--serve-verified", action="store_true")
    parser.add_argument("--resident", action="store_true")
    parser.add_argument("--resident-layers", type=int, choices=range(1,25), default=12)
    parser.add_argument("--long-microbatch", type=int, choices=[1,2,4,8], default=2)
    parser.add_argument("--short-microbatch", type=int, choices=[2,4,8,16], default=4)
    parser.add_argument("--port", type=int, default=8815)
    args = parser.parse_args()
    try:
        if args.serve_verified:
            INDEX.mkdir(parents=True, exist_ok=True)
            serve_verified(args.port, resident=args.resident_layers if args.resident else 0,
                           long_microbatch=args.long_microbatch, short_microbatch=args.short_microbatch)
        elif args.cpu_reference_only or args.long_window_reference_only:
            INDEX.mkdir(parents=True, exist_ok=True)
            cpu_reference(args.encoder_url, window_reference=args.long_window_reference_only)
        else:
            build(args.encoder_url, args.batch_size)
    except Exception as exc:
        write(INDEX / "embedding_failure.json", dict(state="FAILED", error=type(exc).__name__,
              code=str(exc) if isinstance(exc, ValueError) else None, at=now(), completed=False))
        raise
