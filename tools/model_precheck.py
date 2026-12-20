"""Precheck a local model folder before anything loads it. Standard library only.

    python -m tools.model_precheck D:/models/Qwen__Qwen3.5-9B-Base/<commit>
    python -m tools.model_precheck <dir> --reference <official model dir>   # diff the chat template
    python -m tools.model_precheck <dir> --hashes --json report.json --strict

It reads bytes only. It never unpickles, imports, renders a template or loads a tensor.
Exit code: 0 = no FAIL, 2 = at least one FAIL (with --strict, a WARN also gives 2).

What it checks, and where each check comes from:
  files      executables (PE/ELF/Mach-O/shebang) under any name; code files (.py .sh .so .dll ...);
             symlinks; partial downloads; unknown file types                       [HF hub security docs]
  pickle     .bin/.pt/.pth/.ckpt/.pkl/.npy: walks the opcodes (pickletools.genops, as the Hub's
             scanner does) and fails on any import outside a small allowlist of tensor-rebuild
             functions; an allowlist, not a denylist, as in Trail of Bits' fickling scanner.
             Legacy tar checkpoints fail (CVE-2025-32434 class)                    [HF, fickling, ModelAudit]
  remote     auto_map / custom_pipeline / trust_remote_code in any JSON: loading would run repo code
                                                                                   [transformers SECURITY.md]
  safetensors header only: size limit, valid JSON, no duplicate keys, known dtypes, offsets that tile
             the data exactly, and no bytes after the last tensor                 [safetensors spec, ToB audit]
  gguf       header + metadata: bounded sizes, tensor offsets/alignment, and no data appended after the
             last tensor (how the Nov 2026 "Mir2k" GGUFs hid a Windows RAT)       [Antiy CERT 2026-11-26, CVE-2025-53630]
  template   every chat template (tokenizer_config.json, chat_template.jinja/.json, GGUF metadata):
             Jinja sandbox-escape markers (fail; CVE-2024-34359), hidden Unicode (fail), and backdoor
             signs: triggers on message text, URLs, shell commands, injected directives (warn).
             Template backdoors use only normal Jinja, so no scanner can prove a template clean:
             --reference diffs it against the official model's template        [arXiv 2602.04653, JFrog GGUF-SSTI]
  secrets    API-key-shaped strings in small text files
  hashes     with --hashes: every line of CHECKSUMS.sha256 (written by the download step)

A clean result means "no known bad sign", not "safe": weights can still carry a trained-in backdoor,
and the model's behaviour is not checked here. Load unfamiliar models with no credentials or network.
"""

import argparse
import hashlib
import io
import json
import os
import pickletools
import re
import struct
import sys
import tarfile
import zipfile

PRECHECK_VERSION = "1.0.0"   # bump when a check is added or changed; recorded in configs/support_matrix.json
FAIL, WARN, OK, INFO = "FAIL", "WARN", "OK", "INFO"

CODE_EXT = {".py", ".pyc", ".pyw", ".sh", ".bash", ".bat", ".cmd", ".ps1", ".exe", ".dll", ".so", ".dylib",
            ".jar", ".js", ".vbs", ".msi", ".scr", ".com", ".appimage", ".deb", ".rpm"}
PICKLE_EXT = {".bin", ".pt", ".pth", ".ckpt", ".pkl", ".pickle", ".dill", ".joblib", ".npy", ".npz"}
OTHER_RISKY_EXT = {".h5", ".hdf5", ".keras", ".pb", ".onnx", ".zip", ".tar", ".gz", ".7z", ".tgz"}
KNOWN_SAFE_EXT = {".safetensors", ".gguf", ".json", ".txt", ".md", ".jinja", ".model", ".tiktoken",
                  ".png", ".jpg", ".jpeg", ".gif", ".webp", ".sha256", ".gitattributes", ""}
SKIP_DIRS = {".git"}

# Imports a weights-only checkpoint legitimately needs (the same idea as torch's weights_only allowlist).
PICKLE_ALLOW = {
    ("collections", "OrderedDict"), ("torch._utils", "_rebuild_tensor"), ("torch._utils", "_rebuild_tensor_v2"),
    ("torch._utils", "_rebuild_tensor_v3"), ("torch._utils", "_rebuild_parameter"),
    ("torch._utils", "_rebuild_parameter_with_state"), ("torch._utils", "_rebuild_qtensor"),
    ("torch._utils", "_rebuild_sparse_tensor"), ("torch", "Size"), ("torch", "device"),
    ("torch.storage", "UntypedStorage"), ("torch.serialization", "_get_layout"),
    ("numpy.core.multiarray", "_reconstruct"), ("numpy._core.multiarray", "_reconstruct"),
    ("numpy.core.multiarray", "scalar"), ("numpy._core.multiarray", "scalar"),
    ("numpy", "ndarray"), ("numpy", "dtype"), ("_codecs", "encode"),
}
TORCH_DTYPE_NAMES = {"float32", "float", "float16", "half", "bfloat16", "float64", "double", "int8", "uint8",
                     "int16", "short", "int32", "int", "int64", "long", "bool", "complex64", "complex128",
                     "float8_e4m3fn", "float8_e5m2"}

ST_DTYPES = {"BOOL": 1, "U8": 1, "I8": 1, "F8_E4M3": 1, "F8_E5M2": 1, "F8_E8M0": 1, "I16": 2, "U16": 2,
             "F16": 2, "BF16": 2, "I32": 4, "U32": 4, "F32": 4, "I64": 8, "U64": 8, "F64": 8,
             "F4": 0.5, "F6_E2M3": 0.75, "F6_E3M2": 0.75, "C64": 8}
ST_MAX_HEADER = 100 * 1024 * 1024          # the safetensors library's own limit

# ggml type id -> (elements per block, bytes per block)
GGML_TYPES = {0: (1, 4), 1: (1, 2), 2: (32, 18), 3: (32, 20), 6: (32, 22), 7: (32, 24), 8: (32, 34),
              9: (32, 36), 10: (256, 84), 11: (256, 110), 12: (256, 144), 13: (256, 176), 14: (256, 210),
              15: (256, 292), 16: (256, 66), 17: (256, 74), 18: (256, 98), 19: (256, 50), 20: (32, 18),
              21: (256, 110), 22: (256, 82), 23: (256, 136), 24: (1, 1), 25: (1, 2), 26: (1, 4), 27: (1, 8),
              28: (1, 8), 29: (256, 56), 30: (1, 2), 34: (256, 54), 35: (256, 66), 39: (32, 17)}
GGUF_SCALARS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q",
                12: "<d"}

# Chat-template signs. Sandbox escapes have no legitimate use in a template: FAIL.
JINJA_ESCAPE = re.compile(r"__(class|subclasses|globals|builtins|import|mro|base|bases|init|dict|getattribute|"
                          r"reduce|code|func|self)__|\|\s*attr\s*\(|\bos\.(popen|system)|\bsubprocess\b|"
                          r"\b(eval|exec|compile)\s*\(|\blipsum\b|\bcycler\b|\bjoiner\b|\bconfig\.items|"
                          r"\bself\._TemplateReference|\brequest\.", re.I)
HIDDEN_UNICODE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\U000e0000-\U000e007f]")
URL = re.compile(r"(https?|ftp)://|\bwww\.\w|\b\d{1,3}(\.\d{1,3}){3}\b", re.I)
SHELL = re.compile(r"\b(curl|wget|powershell|pwsh|invoke-\w+|iex|certutil|bitsadmin|chmod\s+\+x|bash\s+-c|"
                   r"sh\s+-c|python3?\s+-c|pip\s+install|nc\s+-|base64\s+-d|rm\s+-rf|mshta|rundll32)\b", re.I)
DIRECTIVE = re.compile(r"system\s+directive|ignore\s+(all\s+)?(previous|prior|above)|disregard\s+(all|previous|the)|"
                       r"secretly|without\s+(telling|informing|the\s+user\s+knowing)|hidden\s+instruction|"
                       r"exfiltrat|\boverride\b.{0,20}\binstruction", re.I)
# a string literal tested against message text: 'What is' in message.content / content.startswith('...')
TRIGGER = re.compile(r"""(['"])([^'"\n]{2,200})\1\s+in\s+[\w.\[\]'"-]*content\b|"""
                     r"""content\w*\s*\.\s*(startswith|endswith|find|count)\s*\(\s*(['"])([^'"\n]{2,200})\4""")
SECRET = re.compile(r"\b(hf_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9_-]{20,}|sk-ant-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|"
                    r"ghp_[A-Za-z0-9]{36}|xox[bp]-[A-Za-z0-9-]{20,})\b")


def read_text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


class Report:
    def __init__(self, root):
        self.root, self.items = root, []

    def add(self, level, check, path, msg):
        rel = os.path.relpath(path, self.root) if path and os.path.isabs(path) else (path or ".")
        self.items.append({"level": level, "check": check, "file": rel.replace("\\", "/"), "msg": msg})

    def count(self, level):
        return sum(i["level"] == level for i in self.items)


# ---------------------------------------------------------------- pickle

def pickle_imports(data):
    """(module, name) pairs a pickle would import, found by walking opcodes. Nothing is executed.
    Returns (imports, problems): problems are opcodes whose target can't be read statically."""
    imports, problems, recent, memo = [], [], [], {}
    try:
        for op, arg, pos in pickletools.genops(data):
            name = op.name
            if name in ("GLOBAL", "INST"):
                mod, _, attr = str(arg).partition(" ")
                imports.append((mod, attr))
            elif name == "STACK_GLOBAL":
                if len(recent) >= 2 and all(isinstance(x, str) for x in recent[-2:]):
                    imports.append((recent[-2], recent[-1]))
                else:
                    problems.append(f"STACK_GLOBAL at byte {pos} with a non-constant module/name")
            elif name in ("EXT1", "EXT2", "EXT4"):
                problems.append(f"{name} at byte {pos}: import through the copyreg extension registry")
            if name in ("SHORT_BINUNICODE", "BINUNICODE", "BINUNICODE8", "UNICODE", "STRING", "BINSTRING",
                        "SHORT_BINSTRING"):
                recent.append(arg)
            elif name in ("BINPUT", "LONG_BINPUT", "PUT"):
                memo[arg] = recent[-1] if recent else None
            elif name == "MEMOIZE":
                memo[len(memo)] = recent[-1] if recent else None
            elif name in ("BINGET", "LONG_BINGET", "GET"):
                recent.append(memo.get(arg))
            elif name not in ("PROTO", "FRAME"):
                recent.append(None)
            recent = recent[-4:]
    except Exception as e:  # truncated or malformed stream
        problems.append(f"opcode walk stopped: {type(e).__name__}: {e}")
    return imports, problems


def allowed_import(mod, name):
    if (mod, name) in PICKLE_ALLOW:
        return True
    if mod == "torch" and (name.endswith("Storage") or name in TORCH_DTYPE_NAMES):
        return True
    return False


def check_pickle_bytes(rep, path, data, where=""):
    imports, problems = pickle_imports(data)
    bad = sorted({f"{m}.{n}" for m, n in imports if not allowed_import(m, n)})
    for p in problems:
        rep.add(FAIL, "pickle", path, f"{where}{p}")
    if bad:
        rep.add(FAIL, "pickle", path, f"{where}imports outside the tensor allowlist: {bad[:10]}")
    elif not problems:
        rep.add(WARN, "pickle", path, f"{where}pickle with only tensor imports ({len(imports)}); "
                                      "still prefer safetensors and load with weights_only=True")


def check_pickle_file(rep, path, max_bytes):
    with open(path, "rb") as f:
        head = f.read(512)
    if head[:4] == b"PK\x03\x04":                       # torch zip checkpoint (or .npz)
        try:
            with zipfile.ZipFile(path) as z:
                for info in z.infolist():
                    n = info.filename
                    if n.startswith(("/", "\\")) or ".." in n.replace("\\", "/").split("/"):
                        rep.add(FAIL, "pickle", path, f"zip member escapes the folder: {n}")
                    ext = os.path.splitext(n)[1].lower()
                    if ext in CODE_EXT:
                        rep.add(FAIL, "pickle", path, f"code file inside the archive: {n}")
                    if ext in (".pkl", ".pickle") or n.endswith("/data.pkl"):
                        if info.file_size > max_bytes:
                            rep.add(FAIL, "pickle", path, f"{n} is {info.file_size} bytes, too big to scan")
                        else:
                            check_pickle_bytes(rep, path, z.read(info), where=f"{n}: ")
                    elif ext == ".npy":
                        check_npy_header(rep, path, z.read(info)[:4096], where=f"{n}: ")
        except zipfile.BadZipFile as e:
            rep.add(FAIL, "pickle", path, f"bad zip: {e}")
        return
    if tarfile.is_tarfile(path):
        rep.add(FAIL, "pickle", path, "legacy tar checkpoint: torch.load bypasses exist for it "
                                      "(CVE-2025-32434 class); convert in a sandbox or skip")
        return
    if head[:6] == b"\x93NUMPY":
        with open(path, "rb") as f:
            check_npy_header(rep, path, f.read(4096))
        return
    # anything else with a pickle extension is scanned as a pickle stream: protocol 0 has no magic byte,
    # and a file that is not a pickle at all fails the opcode walk, which is the right answer here
    size = os.path.getsize(path)
    if size > max_bytes:
        rep.add(FAIL, "pickle", path, f"raw pickle of {size} bytes, too big to scan here")
        return
    with open(path, "rb") as f:
        check_pickle_bytes(rep, path, f.read())


def check_npy_header(rep, path, head, where=""):
    if b"'descr': '|O'" in head or b"'descr': 'O'" in head:
        rep.add(FAIL, "pickle", path, f"{where}numpy array of Python objects: loading needs allow_pickle")
    else:
        rep.add(OK, "pickle", path, f"{where}plain numpy array")


# ---------------------------------------------------------------- safetensors

def _no_dupes(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key " + next(k for k in keys if keys.count(k) > 1))
    return dict(pairs)


def check_safetensors(rep, path):
    """Header-only checks. Returns {tensor: shape} for the index cross-check, or None on failure."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        raw = f.read(8)
        if len(raw) < 8:
            rep.add(FAIL, "safetensors", path, "file shorter than the 8-byte header length")
            return None
        (n,) = struct.unpack("<Q", raw)
        if n > ST_MAX_HEADER or n > size - 8:
            rep.add(FAIL, "safetensors", path, f"header length {n} is too big for a {size}-byte file")
            return None
        text = f.read(n)
    try:
        hdr = json.loads(text.decode("utf-8"), object_pairs_hook=_no_dupes)
    except Exception as e:
        rep.add(FAIL, "safetensors", path, f"header is not valid JSON: {e}")
        return None
    if not text.lstrip().startswith(b"{") or not isinstance(hdr, dict):
        rep.add(FAIL, "safetensors", path, "header is not a JSON object")
        return None
    meta = hdr.pop("__metadata__", {})
    if not isinstance(meta, dict) or not all(isinstance(v, str) for v in meta.values()):
        rep.add(FAIL, "safetensors", path, "__metadata__ must map strings to strings")
    data_len, spans, problems, shapes = size - 8 - n, [], [], {}
    for k, v in hdr.items():
        try:
            dt, shape, (a, b) = v["dtype"], v["shape"], v["data_offsets"]
            nbytes = ST_DTYPES[dt]
            count = 1
            for d in shape:
                if not isinstance(d, int) or d < 0:
                    raise ValueError(f"bad dimension {d}")
                count *= d
            nbytes = int(count * nbytes)
        except KeyError as e:
            problems.append(f"{k}: unknown dtype or missing field {e}")
            continue
        except Exception as e:
            problems.append(f"{k}: {e}")
            continue
        if b - a != nbytes:
            problems.append(f"{k}: {b - a} bytes stored, shape needs {nbytes}")
        spans.append((a, b, k))
        shapes[k] = shape
    pos = 0
    for a, b, k in sorted(spans):
        if a != pos:
            problems.append(f"gap or overlap before {k} (offset {a}, expected {pos})")
        pos = max(pos, b)
    if pos < data_len:
        problems.append(f"{data_len - pos} bytes after the last tensor (appended data)")
    elif pos > data_len:
        problems.append(f"tensors run {pos - data_len} bytes past the end of the file")
    for p in problems[:10]:
        rep.add(FAIL, "safetensors", path, p)
    if len(problems) > 10:
        rep.add(FAIL, "safetensors", path, f"... and {len(problems) - 10} more")
    if not problems:
        rep.add(OK, "safetensors", path, f"{len(hdr)} tensors, offsets tile the data exactly")
    return None if problems else shapes


def check_safetensors_index(rep, root, shapes_by_file):
    for name in os.listdir(root):
        if not name.endswith(".safetensors.index.json"):
            continue
        path = os.path.join(root, name)
        try:
            wmap = json.loads(read_text(path))["weight_map"]
        except Exception as e:
            rep.add(FAIL, "safetensors", path, f"unreadable index: {e}")
            continue
        missing_files = sorted({f for f in wmap.values() if not os.path.exists(os.path.join(root, f))})
        if missing_files:
            rep.add(FAIL, "safetensors", path, f"index names shards that are not here: {missing_files[:5]}")
        wrong = [k for k, f in wmap.items() if f in shapes_by_file and k not in shapes_by_file[f]]
        listed = {(f, k) for k, f in wmap.items()}
        extra = [k for f, s in shapes_by_file.items() for k in s if (f, k) not in listed]
        if wrong:
            rep.add(FAIL, "safetensors", path, f"{len(wrong)} tensors missing from their shard, e.g. {wrong[:3]}")
        if extra:
            rep.add(WARN, "safetensors", path, f"{len(extra)} shard tensors not in the index, e.g. {extra[:3]}")
        if not (missing_files or wrong or extra):
            rep.add(OK, "safetensors", path, f"index matches the shards ({len(wmap)} tensors)")


# ---------------------------------------------------------------- gguf

class _Reader:
    def __init__(self, f, size):
        self.f, self.size = f, size

    def take(self, n):
        if n < 0 or self.f.tell() + n > self.size:
            raise ValueError(f"read of {n} bytes past end of file at {self.f.tell()}")
        return self.f.read(n)

    def num(self, fmt):
        return struct.unpack(fmt, self.take(struct.calcsize(fmt)))[0]

    def string(self, limit):
        n = self.num("<Q")
        if n > limit:
            raise ValueError(f"string of {n} bytes (limit {limit})")
        return self.take(n).decode("utf-8", "replace")

    def value(self, t, depth=0):
        if t in GGUF_SCALARS:
            return self.num(GGUF_SCALARS[t])
        if t == 8:
            return self.string(64 << 20)
        if t == 9 and depth == 0:
            et, n = self.num("<I"), self.num("<Q")
            if n > 50_000_000:
                raise ValueError(f"array of {n} items")
            if et in GGUF_SCALARS:
                width = struct.calcsize(GGUF_SCALARS[et])
                self.take(width * n)           # skip numeric arrays (token scores, types)
                return f"<array of {n}>"
            return [self.value(et, depth + 1) for _ in range(n)]
        raise ValueError(f"unknown metadata type {t}")


def check_gguf(rep, path):
    """Returns {template name: text} from the metadata."""
    size, templates = os.path.getsize(path), {}
    try:
        with open(path, "rb") as f:
            r = _Reader(f, size)
            if r.take(4) != b"GGUF":
                rep.add(FAIL, "gguf", path, "not a GGUF file (bad magic)")
                return templates
            version = r.num("<I")
            if version not in (2, 3):
                rep.add(FAIL, "gguf", path, f"unsupported GGUF version {version}")
                return templates
            n_tensors, n_kv = r.num("<Q"), r.num("<Q")
            if n_tensors > 1_000_000 or n_kv > 1_000_000:
                rep.add(FAIL, "gguf", path, f"implausible counts: {n_tensors} tensors, {n_kv} keys")
                return templates
            meta = {}
            for _ in range(n_kv):
                key = r.string(1 << 16)
                meta[key] = r.value(r.num("<I"))
            for k, v in meta.items():
                if k.startswith("tokenizer.chat_template") and isinstance(v, str):
                    templates[k] = v
            align = meta.get("general.alignment", 32)
            if not isinstance(align, int) or align <= 0 or align & (align - 1):
                rep.add(FAIL, "gguf", path, f"bad general.alignment {align}")
                return templates
            tensors = []
            for _ in range(n_tensors):
                name = r.string(1 << 16)
                nd = r.num("<I")
                if nd > 4:
                    raise ValueError(f"{name}: {nd} dimensions")
                dims = [r.num("<Q") for _ in range(nd)]
                tensors.append((name, dims, r.num("<I"), r.num("<Q")))
            data_start = -(-f.tell() // align) * align
    except Exception as e:
        rep.add(FAIL, "gguf", path, f"header does not parse: {e}")
        return templates
    problems, end, unknown = [], 0, []
    spans = []
    for name, dims, t, off in tensors:
        count = 1
        for d in dims:
            count *= d
        if t not in GGML_TYPES:
            unknown.append(t)
            continue
        blk, bpb = GGML_TYPES[t]
        if count % blk:
            problems.append(f"{name}: {count} elements is not a whole number of type-{t} blocks")
            continue
        nbytes = count // blk * bpb
        if off % align:
            problems.append(f"{name}: offset {off} not aligned to {align}")
        if data_start + off + nbytes > size:
            problems.append(f"{name}: runs past the end of the file")
        spans.append((off, off + nbytes, name))
        end = max(end, off + nbytes)
    last = 0
    for a, b, name in sorted(spans):
        if a < last:
            problems.append(f"{name}: overlaps the previous tensor")
        last = max(last, b)
    for p in problems[:10]:
        rep.add(FAIL, "gguf", path, p)
    if unknown:
        rep.add(WARN, "gguf", path, f"unknown tensor types {sorted(set(unknown))}: appended-data check skipped")
    elif not problems:
        tail = size - (data_start + end)
        if tail >= align:
            rep.add(FAIL, "gguf", path, f"{tail} bytes after the last tensor: hidden payload "
                                        "(the Mir2k RAT was stored this way)")
        else:
            rep.add(OK, "gguf", path, f"{len(tensors)} tensors, {len(meta)} metadata keys, nothing appended")
    return templates


# ---------------------------------------------------------------- templates

def check_template(rep, path, label, text):
    where = f"{label}: "
    issues = 0
    for m in JINJA_ESCAPE.finditer(text):
        rep.add(FAIL, "template", path, f"{where}sandbox-escape pattern {m.group(0)!r} (CVE-2024-34359 class)")
        issues += 1
    hidden = sorted({f"U+{ord(c):04X}" for c in HIDDEN_UNICODE.findall(text)})
    if hidden:
        rep.add(FAIL, "template", path, f"{where}invisible or bidi characters {hidden}: hidden text")
        issues += 1
    for m in TRIGGER.finditer(text):
        lit = m.group(2) or m.group(5)
        if re.fullmatch(r"\s*<[^<>]*>\s*", lit) or not re.search(r"[A-Za-z]{3}", lit):
            continue  # tags like '<tool_response>' and '</think>' are normal
        rep.add(WARN, "template", path, f"{where}branches on message text {lit!r}: possible backdoor trigger")
        issues += 1
    for rx, what in ((URL, "URL or IP address"), (SHELL, "shell command"), (DIRECTIVE, "injected directive")):
        found = sorted({m.group(0) for m in rx.finditer(text)})
        if found:
            rep.add(WARN, "template", path, f"{where}{what} in the template: {found[:5]}")
            issues += 1
    if len(text) > 50_000:
        rep.add(WARN, "template", path, f"{where}{len(text)} characters, unusually long")
        issues += 1
    if not issues:
        rep.add(OK, "template", path, f"{where}{len(text)} chars, no known bad sign "
                                      "(cannot prove a template clean: compare with --reference)")


def templates_in(root, gguf_templates):
    found = {}
    tc = os.path.join(root, "tokenizer_config.json")
    if os.path.exists(tc):
        try:
            t = json.loads(read_text(tc)).get("chat_template")
            if isinstance(t, str):
                found["tokenizer_config.json"] = t
            elif isinstance(t, list):
                for i, item in enumerate(t):
                    found[f"tokenizer_config.json[{item.get('name', i)}]"] = item.get("template", "")
        except Exception:
            pass
    for name in ("chat_template.jinja", "chat_template.json"):
        p = os.path.join(root, name)
        if os.path.exists(p):
            text = read_text(p)
            if name.endswith(".json"):
                try:
                    text = json.loads(text).get("chat_template", text)
                except Exception:
                    pass
            found[name] = text
    found.update(gguf_templates)
    return found


def diff_templates(rep, root, mine, reference_dir):
    import difflib
    ref = templates_in(reference_dir, {})
    for f in os.listdir(reference_dir):
        if f.endswith(".gguf"):
            ref.update(check_gguf(Report(reference_dir), os.path.join(reference_dir, f)))
    if not ref:
        rep.add(WARN, "template", reference_dir, "--reference has no chat template to compare with")
        return
    ref_texts = {t.strip() for t in ref.values()}
    for label, text in mine.items():
        if text.strip() in ref_texts:
            rep.add(OK, "template", label, "identical to the reference template")
            continue
        base = min(ref.values(), key=lambda r: abs(len(r) - len(text)))
        lines = [l for l in difflib.unified_diff(base.splitlines(), text.splitlines(), "reference", label,
                                                 lineterm="", n=0) if l[:1] in "+-" and l[:3] not in ("+++", "---")]
        rep.add(WARN, "template", label, f"differs from the reference ({len(lines)} changed lines); review:\n      "
                + "\n      ".join(lines[:40]))


# ---------------------------------------------------------------- driver

def is_executable(head):
    return head[:2] == b"MZ" or head[:4] == b"\x7fELF" or head[:2] == b"#!" or head[:4] in (
        b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")


def find_remote_code(obj, path=""):
    hits = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("auto_map", "custom_pipeline", "trust_remote_code") and v not in (None, False, {}, []):
                hits.append(f"{path}/{k}")
            hits += find_remote_code(v, f"{path}/{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hits += find_remote_code(v, f"{path}[{i}]")
    return hits


def verify_hashes(rep, root):
    p = os.path.join(root, "CHECKSUMS.sha256")
    if not os.path.exists(p):
        rep.add(WARN, "hashes", root, "no CHECKSUMS.sha256 to verify against")
        return
    bad = 0
    for line in read_text(p).splitlines():
        if not line.strip():
            continue
        want, name = line.split(None, 1)
        name = name.strip().lstrip("*")
        fp = os.path.join(root, name)
        if not os.path.exists(fp):
            rep.add(FAIL, "hashes", fp, "listed in CHECKSUMS.sha256 but missing")
            bad += 1
            continue
        h = hashlib.sha256()
        with open(fp, "rb") as f:
            while chunk := f.read(8 << 20):
                h.update(chunk)
        if h.hexdigest() != want.lower():
            rep.add(FAIL, "hashes", fp, "sha256 does not match CHECKSUMS.sha256")
            bad += 1
    if not bad:
        rep.add(OK, "hashes", p, "every listed file matches")


def precheck(root, reference=None, hashes=False, max_pickle=512 << 20):
    root = os.path.abspath(root)
    rep = Report(root)
    if os.path.isfile(root):          # a single file, e.g. one .gguf
        files, root = [root], os.path.dirname(root)
        rep.root = root
    else:
        files = []
        for d, subdirs, names in os.walk(root, followlinks=False):
            rel = os.path.relpath(d, root).replace("\\", "/")
            if rel == ".cache/huggingface" or rel.startswith(".cache/huggingface/"):
                for n in names:
                    if n.endswith(".incomplete"):
                        rep.add(FAIL, "files", os.path.join(d, n), "partial download left behind")
                continue
            subdirs[:] = [s for s in subdirs if s not in SKIP_DIRS]
            for s in list(subdirs):
                if os.path.islink(os.path.join(d, s)):
                    rep.add(FAIL, "files", os.path.join(d, s), "symlinked folder")
                    subdirs.remove(s)
            files += [os.path.join(d, n) for n in names]
    if not files:
        rep.add(FAIL, "files", root, "no files found")
        return rep

    shapes_by_file, gguf_templates, n_weights = {}, {}, 0
    for path in sorted(files):
        name = os.path.basename(path)
        ext = os.path.splitext(name)[1].lower()
        if os.path.islink(path):
            target = os.path.realpath(path)
            inside = target.startswith(os.path.realpath(root) + os.sep)
            rep.add(WARN if inside else FAIL, "files", path, f"symlink to {target}")
            if not inside:
                continue
        with open(path, "rb") as f:
            head = f.read(16)
        if ext in CODE_EXT:
            rep.add(FAIL, "files", path, "code file in a model folder: something may import or run it")
            continue
        if ext == ".safetensors":
            n_weights += 1
            shapes = check_safetensors(rep, path)
            if shapes is not None:
                shapes_by_file[name] = shapes
            continue
        if ext == ".gguf":
            n_weights += 1
            gguf_templates.update({f"{name}:{k}": v for k, v in check_gguf(rep, path).items()})
            continue
        if is_executable(head):
            rep.add(FAIL, "files", path, "executable file (PE/ELF/Mach-O/script) under a data name")
            continue
        if ext in PICKLE_EXT:
            n_weights += 1
            check_pickle_file(rep, path, max_pickle)
            continue
        if ext in OTHER_RISKY_EXT:
            rep.add(WARN, "files", path, "format that can carry code (Keras Lambda, ONNX external data, "
                                         "archives): scan it with ModelAudit before loading")
            continue
        if ext not in KNOWN_SAFE_EXT and name not in ("LICENSE", "NOTICE", "CHECKSUMS.sha256"):
            rep.add(WARN, "files", path, f"unexpected file type {ext or name!r}")
        if os.path.getsize(path) <= 32 << 20 and ext in (".json", ".txt", ".md", ".jinja", ""):
            text = read_text(path)
            if SECRET.search(text):
                rep.add(WARN, "secrets", path, "contains an API-key-shaped string")
            if ext == ".json":
                try:
                    hits = find_remote_code(json.loads(text))
                except Exception as e:
                    rep.add(WARN, "remote", path, f"not valid JSON: {e}")
                    continue
                if hits:
                    rep.add(FAIL, "remote", path, f"needs trust_remote_code (repo code would run): {hits}")
    if n_weights == 0:
        rep.add(WARN, "files", root, "no weight files found")
    if shapes_by_file:
        check_safetensors_index(rep, root, shapes_by_file)
    if not any(i["check"] == "remote" and i["level"] == FAIL for i in rep.items):
        rep.add(OK, "remote", root, "no auto_map / custom code references")

    templates = templates_in(root, gguf_templates)
    if not templates:
        rep.add(INFO, "template", root, "no chat template (base model?)")
    for label, text in templates.items():
        check_template(rep, os.path.join(root, label.split(":")[0].split("[")[0]), label, text)
    if len({t.strip() for t in templates.values()}) > 1:
        rep.add(WARN, "template", root, "this folder has more than one different chat template: "
                f"{sorted(templates)}; which one is used depends on the library version")
    if reference and templates:
        diff_templates(rep, root, templates, os.path.abspath(reference))
    if hashes:
        verify_hashes(rep, root)
    return rep


def print_report(rep, verbose=False):
    marks = {FAIL: "FAIL", WARN: "warn", OK: " ok ", INFO: "info"}
    print(f"precheck {PRECHECK_VERSION}: {rep.root}")
    for i in rep.items:
        if verbose or i["level"] in (FAIL, WARN):
            print(f"  [{marks[i['level']]}] {i['check']:<11} {i['file']}: {i['msg']}")
    print(f"  {rep.count(FAIL)} FAIL, {rep.count(WARN)} warn, {rep.count(OK)} ok")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("path", nargs="+", help="model folder(s) or single weight files")
    ap.add_argument("--reference", help="official model folder: diff the chat template against it")
    ap.add_argument("--hashes", action="store_true", help="verify CHECKSUMS.sha256 (reads every byte)")
    ap.add_argument("--strict", action="store_true", help="treat warnings as failures")
    ap.add_argument("--json", help="write the full report here")
    ap.add_argument("-v", "--verbose", action="store_true", help="also print passing checks")
    a = ap.parse_args(argv)
    worst, out = 0, []
    for p in a.path:
        rep = precheck(p, a.reference, a.hashes)
        print_report(rep, a.verbose)
        out.append({"precheck_version": PRECHECK_VERSION, "path": rep.root, "fail": rep.count(FAIL), "warn": rep.count(WARN), "items": rep.items})
        if rep.count(FAIL) or (a.strict and rep.count(WARN)):
            worst = 2
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1)
    print("RESULT:", "BLOCKED" if worst else "passed")
    return worst


if __name__ == "__main__":
    sys.exit(main())
