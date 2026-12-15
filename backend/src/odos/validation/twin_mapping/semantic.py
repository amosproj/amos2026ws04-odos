"""Optional multilingual semantic similarity for mapping proposals (the recommended model is used when installed).

The generator works without this module's models: it then ranks by lexical, type, unit, structural and instance
evidence only (the deterministic fallback, used when no model is installed or `semantic=off` is requested). When a
model is available, cosine similarity of sentence embeddings is one more ranking feature. It ranks candidates and
nothing else: a similarity is not a probability that a mapping is right, it is never calibrated against correctness,
and it decides nothing. A proposal stays `proposed` until a person confirms it, and compliance is only ever decided
by confirmed mappings.

Models are pinned: `MODELS` names each supported model by repository, revision (a commit hash) and the SHA-256 of
its weights file. A model is loaded only from local files (an `ODOS_TWIN_MAPPING_MODEL_DIR` directory, or the local
Hugging Face cache), never downloaded at run time, only from `safetensors` weights whose hash matches, and with
remote code disabled. The weights are not part of the repository or of the default Docker image.

Configuration (environment):
* `ODOS_TWIN_MAPPING_MODEL`: a key of `MODELS`; unset or empty: the recommended model (`RECOMMENDED`) if its pinned
  files are installed, else the deterministic fallback without any error; `off` (or `none`): never a model;
* `ODOS_TWIN_MAPPING_MODEL_DIR`: optional directory holding that model's files (else the Hugging Face cache).

Two model kinds are supported, both without new Python dependencies:
* `transformer`: a sentence-transformers style encoder, run with `transformers` + `torch` (already installed as
  dependencies of docling), mean pooling over the attention mask, L2-normalised;
* `static`: a static-embedding model (model2vec format: `tokenizer.json` + an `embeddings` matrix), run with
  `tokenizers` + `safetensors` + `numpy`: the mean of the token vectors, L2-normalised."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

ENV_MODEL = "ODOS_TWIN_MAPPING_MODEL"
RECOMMENDED = "potion-multilingual-128M"  # best top-1 of the three pinned models in the benchmarks; loads in ~1.4 s
OFF_VALUES = ("off", "none")
ENV_MODEL_DIR = "ODOS_TWIN_MAPPING_MODEL_DIR"
WEIGHTS = "model.safetensors"
# the files a model is loaded from (nothing else of a repository is needed or read)
FILES = ["config.json", "tokenizer.json", "tokenizer_config.json", "special_tokens_map.json", WEIGHTS, "modules.json",
         "1_Pooling/config.json", "sentence_bert_config.json"]


@dataclass(frozen=True)
class ModelSpec:
    key: str
    repo: str
    revision: str
    weights_sha256: str
    kind: str  # transformer | static
    licence: str
    prefix: str = ""  # text prefix the model was trained with (e5: "query: ")
    max_length: int = 128

    def as_json(self) -> dict:
        return {"key": self.key, "repo": self.repo, "revision": self.revision, "weightsSha256": self.weights_sha256,
                "kind": self.kind, "licence": self.licence}


MODELS: dict[str, ModelSpec] = {s.key: s for s in (
    ModelSpec("paraphrase-multilingual-MiniLM-L12-v2", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
              "e8f8c211226b894fcb81acc59f3b34ba3efd5f42", "eaa086f0ffee582aeb45b36e34cdd1fe2d6de2bef61f8a559a1bbc9bd955917b",
              "transformer", "Apache-2.0"),
    ModelSpec("multilingual-e5-small", "intfloat/multilingual-e5-small",
              "614241f622f53c4eeff9890bdc4f31cfecc418b3", "1a55775f53449dac10a2bcbc312469fac40b96d53198c407081a831f81c98477",
              "transformer", "MIT", prefix="query: "),
    ModelSpec("potion-multilingual-128M", "minishlab/potion-multilingual-128M",
              "73908c3438cf03b6a01bcb9611d62b23d0726f08", "14b5eb39cb4ce5666da8ad1f3dc6be4346e9b2d601c073302fa0a31bf7943397",
              "static", "MIT"),
)}


class ModelUnavailable(Exception):
    """The configured model cannot be used (unknown key, files missing, hash mismatch, loading failed)."""


class Embedder(Protocol):
    spec: ModelSpec

    def embed(self, texts: list[str]):  # -> numpy array (n, d), rows L2-normalised
        ...


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def model_dir(spec: ModelSpec, directory: str | None = None) -> Path:
    """The local directory with the pinned revision's files; never downloads."""
    if directory:
        path = Path(directory)
    else:
        try:
            from huggingface_hub import snapshot_download
        except ImportError as exc:  # pragma: no cover - huggingface_hub comes with docling
            raise ModelUnavailable("huggingface_hub is not installed; set ODOS_TWIN_MAPPING_MODEL_DIR") from exc
        try:
            path = Path(snapshot_download(spec.repo, revision=spec.revision, local_files_only=True, allow_patterns=FILES))
        except Exception as exc:  # noqa: BLE001 -- any failure means: not available locally
            raise ModelUnavailable(f"{spec.repo}@{spec.revision[:10]} is not in the local Hugging Face cache "
                                   f"(it is never downloaded at run time): {type(exc).__name__}") from exc
    if not (path / WEIGHTS).is_file() or not (path / "tokenizer.json").is_file():
        raise ModelUnavailable(f"{path} lacks {WEIGHTS} or tokenizer.json (only safetensors weights are loaded)")
    return path


_VERIFIED: dict[str, str] = {}


def verify(spec: ModelSpec, path: Path) -> None:
    key = str((path / WEIGHTS).resolve())
    if _VERIFIED.get(key) == spec.weights_sha256:
        return
    digest = _sha256(path / WEIGHTS)
    if digest != spec.weights_sha256:
        raise ModelUnavailable(f"{spec.key}: {WEIGHTS} has SHA-256 {digest[:16]}…, the pinned one is {spec.weights_sha256[:16]}…")
    _VERIFIED[key] = digest


def _mapped_tensor(file: Path, prefer: str = "embeddings"):
    """The tensor of a safetensors file as a read-only memory map (only the rows used are read), or None when its
    dtype has no numpy equivalent. Format: 8-byte little-endian header length, JSON header, raw little-endian data."""
    import numpy as np

    with open(file, "rb") as fh:
        size = int.from_bytes(fh.read(8), "little")
        header = json.loads(fh.read(size))
    header.pop("__metadata__", None)
    name = prefer if prefer in header else next(iter(header))
    info = header[name]
    dtype = {"F32": "<f4", "F16": "<f2", "F64": "<f8"}.get(info["dtype"])
    if dtype is None or len(info["shape"]) != 2:
        return None
    start, end = info["data_offsets"]
    rows, cols = info["shape"]
    if end - start != rows * cols * np.dtype(dtype).itemsize:
        raise ModelUnavailable(f"{file.name}: the tensor {name!r} does not match its declared shape")
    return np.memmap(file, dtype=dtype, mode="r", offset=8 + size + start, shape=(rows, cols))


class StaticEmbedder:
    """model2vec-format static embeddings: mean of token vectors (no special tokens, unknown token dropped). The
    weights are memory-mapped read-only: a process holds only the rows of the tokens it meets."""

    def __init__(self, spec: ModelSpec, path: Path):
        import numpy as np
        from safetensors.numpy import load_file
        from tokenizers import Tokenizer

        self.spec = spec
        self._np = np
        self.tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
        mapped = _mapped_tensor(path / WEIGHTS)
        if mapped is None:
            tensors = load_file(str(path / WEIGHTS))
            mapped = tensors.get("embeddings", next(iter(tensors.values()))).astype("float32")
        self.vectors = mapped
        unk = self.tokenizer.token_to_id("[UNK]")
        self.unk = unk if unk is not None else self.tokenizer.token_to_id("<unk>")

    def is_word(self, text: str) -> bool:
        """The model's vocabulary holds `text` as one token: it has a vector of its own, not one averaged from pieces."""
        ids = self.tokenizer.encode(text, add_special_tokens=False).ids
        return len(ids) == 1 and ids[0] != self.unk

    def embed(self, texts: list[str]):
        np = self._np
        out = np.zeros((len(texts), self.vectors.shape[1]), dtype="float32")
        for i, enc in enumerate(self.tokenizer.encode_batch([self.spec.prefix + t for t in texts], add_special_tokens=False)):
            ids = [t for t in enc.ids if t != self.unk and t < len(self.vectors)]
            if ids:
                v = np.asarray(self.vectors[ids], dtype="float32").mean(axis=0)
                n = float(np.linalg.norm(v))
                out[i] = v / n if n else v
        return out


class TransformerEmbedder:
    """A sentence encoder run with transformers/torch on the CPU: mean pooling, L2-normalised, deterministic."""

    BATCH = 64

    def __init__(self, spec: ModelSpec, path: Path):
        import numpy as np
        import torch
        from transformers import AutoModel, AutoTokenizer

        self.spec = spec
        self._np, self._torch = np, torch
        self.tokenizer = AutoTokenizer.from_pretrained(str(path), local_files_only=True, trust_remote_code=False)
        self.model = AutoModel.from_pretrained(str(path), local_files_only=True, trust_remote_code=False, use_safetensors=True)
        self.model.eval()

    def embed(self, texts: list[str]):
        np, torch = self._np, self._torch
        rows = []
        with torch.no_grad():
            for start in range(0, len(texts), self.BATCH):
                batch = [self.spec.prefix + t for t in texts[start:start + self.BATCH]]
                enc = self.tokenizer(batch, padding=True, truncation=True, max_length=self.spec.max_length, return_tensors="pt")
                hidden = self.model(**enc).last_hidden_state
                mask = enc["attention_mask"].unsqueeze(-1).to(hidden.dtype)
                pooled = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
                rows.append(torch.nn.functional.normalize(pooled, p=2, dim=1).cpu().numpy())
        return np.concatenate(rows) if rows else np.zeros((0, 1), dtype="float32")


_LOCK = threading.Lock()
_LOADED: dict[tuple[str, str], Embedder] = {}


def load(key: str, directory: str | None = None) -> Embedder:
    """The pinned model `key`, loaded once per process. Raises ModelUnavailable."""
    spec = MODELS.get(key)
    if spec is None:
        raise ModelUnavailable(f"unknown model {key!r}; supported: {', '.join(MODELS)}")
    with _LOCK:
        cache_key = (key, directory or "")
        if cache_key not in _LOADED:
            path = model_dir(spec, directory)
            verify(spec, path)
            try:
                _LOADED[cache_key] = StaticEmbedder(spec, path) if spec.kind == "static" else TransformerEmbedder(spec, path)
            except ModelUnavailable:
                raise
            except Exception as exc:  # noqa: BLE001
                raise ModelUnavailable(f"{key} could not be loaded: {type(exc).__name__}: {exc}") from exc
        return _LOADED[cache_key]


def configured() -> tuple[str | None, str | None]:
    """(model key, directory) from the environment: the configured key, the recommended model when none is set,
    (None, directory) when it is switched off. Whether the files are installed is `load`'s question."""
    raw = (os.environ.get(ENV_MODEL) or "").strip()
    directory = (os.environ.get(ENV_MODEL_DIR) or "").strip() or None
    if raw.lower() in OFF_VALUES:
        return None, directory
    return raw or RECOMMENDED, directory


def is_default() -> bool:
    """True when no model was named: the recommended one is only tried, and its absence is not an error."""
    return not (os.environ.get(ENV_MODEL) or "").strip()


def state() -> dict:
    """What the API reports: off, available (with the pinned model) or unavailable (with the reason). A recommended
    model that is simply not installed is `off` with the reason: the deterministic fallback is the normal case."""
    key, directory = configured()
    if key is None:
        return {"state": "off", "reason": f"switched off ({ENV_MODEL}={os.environ.get(ENV_MODEL)})", "model": None,
                "recommended": RECOMMENDED}
    spec = MODELS.get(key)
    if spec is None:
        return {"state": "unavailable", "reason": f"unknown model {key!r}", "model": None, "recommended": RECOMMENDED}
    try:
        load(key, directory)
    except ModelUnavailable as exc:
        if is_default():
            return {"state": "off", "model": spec.as_json(), "recommended": RECOMMENDED,
                    "reason": f"the recommended model {key} is not installed ({exc}): lexical, type, unit and structural "
                              "evidence only"}
        return {"state": "unavailable", "reason": str(exc), "model": spec.as_json(), "recommended": RECOMMENDED}
    return {"state": "available", "reason": None, "model": spec.as_json(), "recommended": RECOMMENDED}


# Generic, domain-neutral words and phrases (English, German, French) used to calibrate a model's cosine scale:
# translations of one entry are "related", entries of different rows "unrelated". Not taken from any benchmark.
CALIBRATION: tuple[tuple[str, str, str], ...] = (
    ("dog", "Hund", "chien"), ("tree", "Baum", "arbre"), ("book", "Buch", "livre"), ("car", "Auto", "voiture"),
    ("chair", "Stuhl", "chaise"), ("bread", "Brot", "pain"), ("mountain", "Berg", "montagne"), ("child", "Kind", "enfant"),
    ("music", "Musik", "musique"), ("money", "Geld", "argent"), ("sun", "Sonne", "soleil"), ("garden", "Garten", "jardin"),
    ("city", "Stadt", "ville"), ("teacher", "Lehrer", "enseignant"), ("shoe", "Schuh", "chaussure"),
    ("apple", "Apfel", "pomme"), ("bridge", "Brücke", "pont"), ("flower", "Blume", "fleur"), ("clock", "Uhr", "horloge"),
    ("cheese", "Käse", "fromage"), ("birthday", "Geburtstag", "anniversaire"), ("weather", "Wetter", "météo"),
    ("holiday", "Urlaub", "vacances"), ("price", "Preis", "prix"), ("colour", "Farbe", "couleur"),
    ("opening date", "Eröffnungsdatum", "date d'ouverture"), ("number of pages", "Seitenzahl", "nombre de pages"),
    ("phone number", "Telefonnummer", "numéro de téléphone"), ("train station", "Bahnhof", "gare"),
    ("date of birth", "Geburtsdatum", "date de naissance"),
)


@dataclass(frozen=True)
class Calibration:
    unrelated: float  # 90th percentile cosine of unrelated calibration pairs
    related: float  # median cosine of translations in the calibration set

    def as_json(self) -> dict:
        return {"unrelated": round(self.unrelated, 4), "related": round(self.related, 4)}


def calibrate(embedder: Embedder) -> Calibration:
    import itertools
    import statistics

    texts = [t for row in CALIBRATION for t in row]
    vec = dict(zip(texts, embedder.embed(texts)))

    def cos(a: str, b: str) -> float:
        return float((vec[a] * vec[b]).sum())

    related = [cos(a, b) for row in CALIBRATION for a, b in itertools.combinations(row, 2)]
    unrelated = [cos(a, b) for r1, r2 in itertools.combinations(CALIBRATION, 2) for a in r1 for b in r2]
    return Calibration(statistics.quantiles(unrelated, n=10)[-1], statistics.median(related))


_WORD = re.compile(r"[^\W\d_]+")
_LINKING = ("", "s", "n", "en", "es", "e")  # letters that join the parts of a compound ("Sicherheit-s-beleuchtung")
MIN_COMPOUND, MIN_PART = 8, 4


class Similarity:
    """Cosine similarities of texts under one embedder, with an embedding cache (texts are embedded once), and
    `evidence`: the similarity rescaled to the model's own scale (see `evidence`). `aligned` compares two texts word by
    word, with compounds also read as their parts: a phrase vector of a compound term of one language is often far
    from the phrase of another language that means the same, while its words are close to that phrase's words."""

    def __init__(self, embedder: Embedder):
        self.embedder = embedder
        self._cache: dict[str, object] = {}
        self._baseline: dict[str, float] = {}
        self._cal: Calibration | None = None
        self._aligned_cal: Calibration | None = None
        self._parts: dict[str, tuple[str, ...]] = {}
        self._units: dict[str, list] = {}
        self._unit_words: dict[str, list[str]] = {}

    @property
    def aligned_calibration(self) -> Calibration:
        """The scale of `aligned` on the calibration set, as `calibration` is the scale of the phrase cosine."""
        if self._aligned_cal is None:
            import itertools
            import statistics

            related = [self.aligned(a, b) for row in CALIBRATION for a, b in itertools.combinations(row, 2)]
            unrelated = [self.aligned(a, b) for r1, r2 in itertools.combinations(CALIBRATION, 2) for a in r1 for b in r2]
            self._aligned_cal = Calibration(statistics.quantiles(unrelated, n=10)[-1], statistics.median(related))
        return self._aligned_cal

    def parts(self, word: str) -> tuple[str, ...]:
        """The words a compound is made of, when the model's vocabulary knows each of them as a word ("durchgangsbreite"
        -> "durchgang", "breite"); else the word itself. The split with the fewest parts is taken. Models that cannot
        say what a word is (no `is_word`) split nothing."""
        if word not in self._parts:
            is_word = getattr(self.embedder, "is_word", None)
            found: tuple[str, ...] = (word,)
            if is_word is not None and len(word) >= MIN_COMPOUND and not is_word(word):
                best: tuple[str, ...] | None = None
                for i in range(MIN_PART, len(word) - MIN_PART + 1):
                    if not is_word(word[i:]):
                        continue
                    for link in _LINKING:
                        left = word[:i - len(link)] if link and word[:i].endswith(link) else (word[:i] if not link else "")
                        if len(left) < MIN_PART:
                            continue
                        head = (left,) if is_word(left) else self.parts(left)
                        if (len(head) > 1 or is_word(left)) and (best is None or len(head) + 1 < len(best)):
                            best = (*head, word[i:])
                found = best or found
            self._parts[word] = found
        return self._parts[word]

    def _text_units(self, text: str) -> list:
        """Per content word of a text: (vector of the word, matrix of the vectors of its parts)."""
        if text not in self._units:
            import numpy as np

            from odos.validation.twin_mapping.text import FUNCTION_WORDS, fold

            words = [w for w in _WORD.findall(text.replace("_", " ").lower()) if len(w) >= 3 and fold(w) not in FUNCTION_WORDS]
            split = [self.parts(w) for w in words]
            self.prepare([*words, *(p for ps in split for p in ps)])
            self._units[text] = [(self.vector(w), np.stack([self.vector(p) for p in ps])) for w, ps in zip(words, split)]
            self._unit_words[text] = [p for ps in split for p in ps]
        return self._units[text]

    def word_cover(self, a: str, b: str) -> list[tuple[str, float]]:
        """Per content word of a (the parts of a compound one by one): the cosine of its closest word of b."""
        import numpy as np

        ua, ub = self._text_units(a), self._text_units(b)
        words = self._unit_words[a]
        if not ub:
            return [(w, 0.0) for w in words]
        other = np.concatenate([np.concatenate([w[None, :], ps]) for w, ps in ub])
        return list(zip(words, (float(x) for _, ps in ua for x in (other @ ps.T).max(axis=0))))

    def aligned(self, a: str, b: str) -> float:
        """How well the words of a and b pair up, 0..1 on the cosine scale: each word counts with its closest word of
        the other text (a compound with the better of itself and the mean of its parts), averaged over the words of a
        and over the words of b, and the two averages combined as their harmonic mean. A text that only shares one
        word with a longer one scores low; word order does not count."""
        import numpy as np

        ua, ub = self._text_units(a), self._text_units(b)
        if not ua or not ub:
            return 0.0

        def side(left: list, right: list) -> float:
            other = np.concatenate([np.concatenate([w[None, :], ps]) for w, ps in right])
            return float(np.mean([max(float((other @ w).max()), float((other @ ps.T).max(axis=0).mean())) for w, ps in left]))

        x, y = max(side(ua, ub), 0.0), max(side(ub, ua), 0.0)
        return 2 * x * y / (x + y) if x + y > 0 else 0.0

    def aligned_evidence(self, a: str, b: str, pool: list[str], pool_id: str | None = None) -> float:
        """`evidence` on the word-by-word comparison: 0 at the larger of the unrelated level and the median of a over
        the pool, 1 at a typical translation. Ranks candidates; decides nothing on its own."""
        key = f"aligned\x00{pool_id or self.pool_id(pool)}\x00{a}"
        if key not in self._baseline:
            import statistics

            self._baseline[key] = statistics.median([self.aligned(a, t) for t in pool]) if pool else -1.0
        cal = self.aligned_calibration
        base = max(cal.unrelated, self._baseline[key])
        span = cal.related - base
        if span <= 0.02:
            return 0.0
        return max(0.0, min(1.0, (self.aligned(a, b) - base) / span))

    @property
    def calibration(self) -> Calibration:
        if self._cal is None:
            self._cal = calibrate(self.embedder)
        return self._cal

    @staticmethod
    def pool_id(pool: list[str]) -> str:
        """Identity of a pool of texts by content (a median does not depend on order, so the pool is sorted)."""
        return hashlib.sha256("\x1f".join(sorted(pool)).encode()).hexdigest()[:20]

    def evidence(self, a: str, b: str, pool: list[str], pool_id: str | None = None) -> float:
        """0..1: how much closer b is to a than unrelated texts are. 0 at or below the larger of the model's unrelated
        level (calibration) and the median similarity of a to `pool` (what this query's other candidates look like),
        1 at the similarity of a typical translation. Ranks candidates; decides nothing on its own. It is not a
        probability. The median is cached by the content of the pool, never by a caller's name for it, so the result
        depends only on (a, b, pool) and not on what this object has scored before. `pool_id` is `pool_id(pool)`,
        passed when the caller scores many texts against one pool."""
        key = f"{pool_id or self.pool_id(pool)}\x00{a}"
        if key not in self._baseline:
            import statistics

            self.prepare([a, *pool])
            self._baseline[key] = statistics.median([self.cosine(a, t) for t in pool]) if pool else -1.0
        cal = self.calibration
        base = max(cal.unrelated, self._baseline[key])
        span = cal.related - base
        if span <= 0.02:
            return 0.0
        return max(0.0, min(1.0, (self.cosine(a, b) - base) / span))

    def prepare(self, texts: list[str]) -> None:
        todo = sorted({t for t in texts if t not in self._cache})
        if todo:
            for t, v in zip(todo, self.embedder.embed(todo)):
                self._cache[t] = v

    def vector(self, text: str):
        if text not in self._cache:
            self.prepare([text])
        return self._cache[text]

    def cosine(self, a: str, b: str) -> float:
        return float((self.vector(a) * self.vector(b)).sum())
