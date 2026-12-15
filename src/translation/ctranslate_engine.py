"""CTranslate2-backed engines: per-pair Opus-MT and multilingual NLLB-200."""
from __future__ import annotations

import time

from src import languages
from src.languages import TranslationModelSpec
from src.translation.base import TranslationEngine, TranslationError, TranslationResult


class CTranslateEngine(TranslationEngine):
    def __init__(self, spec: TranslationModelSpec, device: str = "cuda", compute_type: str = "float16"):
        import ctranslate2
        from transformers import AutoTokenizer

        if not spec.is_installed():
            raise TranslationError(f"Translation model not installed: {spec.path}")
        self.spec = spec
        self.name = f"{spec.engine}:{spec.dir_name}"
        self.device = device
        # No CPU fallback: if CUDA fails this raises and the caller must surface it.
        self._translator = ctranslate2.Translator(str(spec.path), device=device, compute_type=compute_type)
        self._tokenizer = AutoTokenizer.from_pretrained(str(spec.path), local_files_only=True)

    def supports(self, src: str, tgt: str) -> bool:
        return self.spec.serves(src, tgt)

    def translate(self, texts: list[str], src: str, tgt: str) -> list[TranslationResult]:
        if not self.supports(src, tgt):
            raise TranslationError(f"{self.name} does not support {src}->{tgt}")
        if not texts:
            return []
        t0 = time.perf_counter()
        tok = self._tokenizer
        target_prefix = None
        if self.spec.engine == "nllb":
            tok.src_lang = languages.get(src).nllb_code
            tgt_code = languages.get(tgt).nllb_code
            target_prefix = [[tgt_code]] * len(texts)
        batch = [tok.convert_ids_to_tokens(tok.encode(t)) for t in texts]
        results = self._translator.translate_batch(
            batch, target_prefix=target_prefix, beam_size=4, max_decoding_length=512)
        out: list[str] = []
        for r in results:
            toks = r.hypotheses[0]
            if target_prefix is not None and toks and toks[0] == target_prefix[0][0]:
                toks = toks[1:]
            out.append(tok.decode(tok.convert_tokens_to_ids(toks), skip_special_tokens=True).strip())
        dt = time.perf_counter() - t0
        for s, o in zip(texts, out):
            if s.strip() and not o:
                raise TranslationError(f"{self.name} returned empty output for non-empty input")
        return [TranslationResult(o, src, tgt, self.name, dt / len(texts)) for o in out]

    def close(self) -> None:
        self._translator = None
