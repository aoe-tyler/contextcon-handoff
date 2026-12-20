"""Real, verifiable tokenizer backends for the Handoff benchmark.

Design rules:
- Model input tokens MUST be counted by a real subword/BPE tokenizer
  (default: ``tiktoken:cl100k_base``) on the exact input text sent to the agent.
- Regex word counts, character-ratio heuristics (e.g. ``len(text) // 4``),
  and server-reported ``token_savings`` are explicitly prohibited.
- Optional local dependency installation MUST NOT mutate system Python; use a
  project-local dependency path (``--deps-dir`` / ``PYTHONPATH``) or a venv.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import importlib
import os
import sys
from typing import Protocol


DEFAULT_TOKENIZER = "tiktoken:cl100k_base"

REPRODUCIBLE_INSTALL_HINT = (
    "Install tiktoken into a project-local dependency directory (without modifying system Python):\n"
    "  python -m pip install --no-cache-dir --target .bench_deps tiktoken\n"
    "Then run with either PYTHONPATH or --deps-dir:\n"
    "  PYTHONPATH=.bench_deps python -m handoff.benchmark --tokenizer tiktoken:cl100k_base\n"
    "  python -m handoff.benchmark --deps-dir .bench_deps --tokenizer tiktoken:cl100k_base"
)


class TokenizerUnavailableError(RuntimeError):
    """Raised when the requested real tokenizer backend cannot be loaded."""


@dataclass(frozen=True)
class TokenizationResult:
    tokenizer_id: str
    tokenizer_library: str
    encoding_name: str
    token_count: int
    input_bytes_utf8: int
    input_sha256: str
    round_trip_verified: bool
    is_real_model_tokenizer: bool = True


class TokenizerProtocol(Protocol):
    tokenizer_id: str
    tokenizer_library: str
    encoding_name: str
    is_real_model_tokenizer: bool

    def encode_ids(self, text: str) -> list[int]:
        ...

    def decode_ids(self, ids: list[int]) -> str:
        ...

    def count(self, text: str) -> TokenizationResult:
        ...


class BaseTokenizer:
    tokenizer_id: str
    tokenizer_library: str
    encoding_name: str
    is_real_model_tokenizer: bool = True

    def encode_ids(self, text: str) -> list[int]:
        raise NotImplementedError

    def decode_ids(self, ids: list[int]) -> str:
        raise NotImplementedError

    def count(self, text: str) -> TokenizationResult:
        encoded_bytes = text.encode("utf-8")
        ids = self.encode_ids(text)
        round_trip_ok = self.decode_ids(ids) == text
        return TokenizationResult(
            tokenizer_id=self.tokenizer_id,
            tokenizer_library=self.tokenizer_library,
            encoding_name=self.encoding_name,
            token_count=len(ids),
            input_bytes_utf8=len(encoded_bytes),
            input_sha256=hashlib.sha256(encoded_bytes).hexdigest(),
            round_trip_verified=round_trip_ok,
            is_real_model_tokenizer=self.is_real_model_tokenizer,
        )


class TiktokenTokenizer(BaseTokenizer):
    """Exact BPE tokenizer backed by local ``tiktoken`` with an explicit encoding."""

    def __init__(self, encoding_name: str = "cl100k_base"):
        try:
            tiktoken = importlib.import_module("tiktoken")
        except ImportError as exc:
            raise TokenizerUnavailableError(
                f"Real tokenizer 'tiktoken:{encoding_name}' is required for model input "
                f"token measurement, but 'tiktoken' is not importable.\n"
                f"Do not substitute regex word counts or character estimates.\n\n"
                f"{REPRODUCIBLE_INSTALL_HINT}"
            ) from exc

        try:
            enc = tiktoken.get_encoding(encoding_name)
        except Exception as exc:
            raise TokenizerUnavailableError(
                f"Failed to load tiktoken encoding '{encoding_name}': {exc}. "
                f"Verify the encoding name (e.g. cl100k_base, o200k_base) and ensure "
                f"the BPE rank file is cached locally (TIKTOKEN_CACHE_DIR if offline)."
            ) from exc

        version = getattr(tiktoken, "__version__", "unknown")
        self._enc = enc
        self.encoding_name = encoding_name
        self.tokenizer_id = f"tiktoken:{encoding_name}"
        self.tokenizer_library = f"tiktoken {version}"
        self.is_real_model_tokenizer = True

    def encode_ids(self, text: str) -> list[int]:
        return list(self._enc.encode(text, disallowed_special=()))

    def decode_ids(self, ids: list[int]) -> str:
        return self._enc.decode(ids)


class HFFileTokenizer(BaseTokenizer):
    """Offline BPE/WordPiece/Unigram tokenizer backed by a local tokenizer.json file."""

    def __init__(self, tokenizer_json_path: str):
        if not os.path.isfile(tokenizer_json_path):
            raise TokenizerUnavailableError(
                f"Local tokenizer file not found: {tokenizer_json_path}"
            )
        try:
            tokenizers_mod = importlib.import_module("tokenizers")
        except ImportError as exc:
            raise TokenizerUnavailableError(
                "Requested 'hf-file:' tokenizer backend, but optional local package "
                "'tokenizers' is not importable.\n"
                "Install into a project-local dependency path:\n"
                "  python -m pip install --no-cache-dir --target .bench_deps tokenizers"
            ) from exc

        try:
            tok = tokenizers_mod.Tokenizer.from_file(tokenizer_json_path)
        except Exception as exc:
            raise TokenizerUnavailableError(
                f"Failed to load HuggingFace tokenizer file '{tokenizer_json_path}': {exc}"
            ) from exc

        version = getattr(tokenizers_mod, "__version__", "unknown")
        self._tok = tok
        self.encoding_name = os.path.basename(tokenizer_json_path)
        self.tokenizer_id = f"hf-file:{self.encoding_name}"
        self.tokenizer_library = f"tokenizers {version}"
        self.is_real_model_tokenizer = True

    def encode_ids(self, text: str) -> list[int]:
        return list(self._tok.encode(text, add_special_tokens=False).ids)

    def decode_ids(self, ids: list[int]) -> str:
        return self._tok.decode(ids, skip_special_tokens=False)


def _attach_deps_dir(deps_dir: str | None) -> None:
    candidate = deps_dir or os.environ.get("HANDOFF_BENCH_DEPS")
    if candidate:
        abs_path = os.path.abspath(os.path.expanduser(candidate))
        if not os.path.isdir(abs_path):
            raise TokenizerUnavailableError(
                f"Specified --deps-dir / HANDOFF_BENCH_DEPS directory does not exist: {abs_path}"
            )
        if abs_path not in sys.path:
            sys.path.insert(0, abs_path)
        return

    # Convenience for project-local temporary dependency path (without modifying system Python):
    # if .bench_deps exists in cwd or repo root, attach it automatically.
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for base in (os.getcwd(), repo_root):
        local_deps = os.path.join(base, ".bench_deps")
        if os.path.isdir(local_deps) and local_deps not in sys.path:
            sys.path.insert(0, local_deps)


def load_tokenizer(
    spec: str = DEFAULT_TOKENIZER,
    deps_dir: str | None = None,
) -> BaseTokenizer:
    """Load an explicit, real subword tokenizer backend.

    Accepted specs:
    - ``tiktoken:<encoding>`` (e.g. ``tiktoken:cl100k_base``, ``tiktoken:o200k_base``)
    - ``hf-file:<path/to/tokenizer.json>``
    """
    _attach_deps_dir(deps_dir)

    if spec.startswith("tiktoken:"):
        encoding = spec.split(":", 1)[1].strip()
        if not encoding:
            raise ValueError("tiktoken spec must name an explicit encoding, e.g. tiktoken:cl100k_base")
        return TiktokenTokenizer(encoding_name=encoding)

    if spec.startswith("hf-file:"):
        path = spec.split(":", 1)[1].strip()
        if not path:
            raise ValueError("hf-file spec must point to a local tokenizer.json path")
        return HFFileTokenizer(tokenizer_json_path=path)

    raise ValueError(
        f"Unsupported tokenizer spec '{spec}'. Only real subword tokenizers are permitted "
        f"('tiktoken:<encoding>' or 'hf-file:<path>'); regex word counts and character "
        f"estimates are forbidden."
    )
