"""The single, shared Quality Gate.

Runs once per decoded segment, for both tiers, and once per translation, BEFORE any event is created.
A rejected segment never reaches the GUI, translation or files; it is logged to rejected_segments.jsonl.
Language-specific knowledge (artifact phrases) comes only from the language registry.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from src import languages
from src.engine import text as T

# reason codes
NO_SPEECH = "no_speech"
COMPRESSION = "compression"
LOGPROB = "logprob"
REPETITION = "repetition"
ARTIFACT = "artifact_phrase"
TOO_SHORT = "too_short"
RATE = "implausible_rate"
EMPTY = "empty"
EDGE_WORD = "edge_word_no_vad"
TR_EMPTY = "translation_empty"
TR_REPETITION = "translation_repetition"
TR_LENGTH = "translation_length"
TR_MARKUP = "translation_markup"
# wiki / web markup the translator learned from its training data (measured: "==References==" from Opus-MT)
_MARKUP = re.compile(r"={2,}|\[\[|\]\]|\{\{|\}\}|</?[a-zA-Z][^>]*>|https?://|www\.|&[a-z]+;|#{2,}")


@dataclass
class GateConfig:
    no_speech_prob: float = 0.6
    log_prob: float = -1.0
    compression_ratio: float = 2.2
    max_repeats: int = 3                 # an n-gram repeated MORE than this (consecutively) -> reject
    min_speech_ms: float = 250.0
    single_word_min_vad: float = 0.5     # single-word output needs speech-like audio (0.8 rejected real
                                         # telephone speech; measured on CALLHOME German)
    speech_frame_vad: float = 0.3        # a frame counts as speech for plausibility checks (8 kHz telephone
                                         # speech sits at VAD 0.35-0.5; 0.5 rejected real sentences)
    no_speech_vad_mean: float = 0.5      # high no_speech_prob + weak VAD -> reject even with ok logprob
    no_speech_short_words: int = 3       # high no_speech_prob + <= N words -> reject (stock-phrase hallucinations)
    artifact_min_vad: float = 0.85       # artifact phrase accepted only if VAD AND model are both confident
    artifact_min_logprob: float = -0.35
    artifact_max_no_speech: float = 0.2
    max_words_per_speech_s: float = 7.0
    edge_word_min_vad: float = 0.3       # TRAILING words whose PEAK VAD is below this are dropped
                                         # (measured: Whisper "completes" a sentence cut at the end of speech)
    lead_word_min_vad: float = 0.1       # leading words: lower bar (0.3 dropped real leading "Ich" on telephone audio)
    tr_max_len_ratio: float = 4.0


@dataclass
class Candidate:
    text: str
    language: str
    stage: str                       # tier1 | tier2
    mic_id: int
    start: float
    end: float
    avg_logprob: float
    no_speech_prob: float
    compression_ratio: float
    speech_ms: float                 # VAD speech duration inside the segment
    vad_mean: float
    n_words: int


class QualityGate:
    def __init__(self, cfg: GateConfig | None = None, rejected_log=None):
        self.cfg = cfg or GateConfig()
        self.rejected = rejected_log

    def _reason(self, c: Candidate) -> str | None:
        g = self.cfg
        toks = T.tokens(c.text)
        if not toks:
            return EMPTY
        if c.compression_ratio > g.compression_ratio:
            return COMPRESSION
        reps, _ = T.max_consecutive_repeat(toks)
        if reps > g.max_repeats or T.has_char_loop(c.text):
            return REPETITION
        if c.no_speech_prob > g.no_speech_prob and (c.avg_logprob < g.log_prob or c.vad_mean < g.no_speech_vad_mean
                                                    or len(toks) <= g.no_speech_short_words):
            return NO_SPEECH
        if c.avg_logprob < g.log_prob:
            return LOGPROB
        if c.speech_ms < g.min_speech_ms:
            return TOO_SHORT
        if len(toks) == 1 and c.vad_mean < g.single_word_min_vad:
            return TOO_SHORT
        if len(toks) / max(c.end - c.start, 0.25) > g.max_words_per_speech_s:
            return RATE
        norm = T.normalize(c.text)
        try:
            phrases = languages.get(c.language).artifact_phrases
        except KeyError:
            phrases = ()
        for p in phrases:
            # "=phrase": the whole segment must equal the phrase; otherwise substring match
            hit = (norm == T.normalize(p[1:])) if p.startswith("=") else (T.normalize(p) in norm)
            if hit:
                confident = (c.vad_mean >= g.artifact_min_vad and c.avg_logprob >= g.artifact_min_logprob
                             and c.no_speech_prob <= g.artifact_max_no_speech)
                if not confident:
                    return ARTIFACT
        return None

    def check(self, c: Candidate) -> str | None:
        """Returns None if accepted, else the reason code (already logged)."""
        reason = self._reason(c)
        if reason and self.rejected is not None:
            self.rejected.log(reason, stage=c.stage, text=c.text, audio_s=c.end - c.start, mic_id=c.mic_id,
                              language=c.language, stream_start=round(c.start, 3),
                              avg_logprob=c.avg_logprob, no_speech_prob=c.no_speech_prob,
                              compression_ratio=c.compression_ratio, speech_ms=c.speech_ms, vad_mean=c.vad_mean)
        return reason

    def trim_edge_words(self, words: list, vad_of, stage: str, mic_id: int, language: str) -> list:
        """Drop leading/trailing words whose own span has (almost) no VAD speech support.
        `vad_of(word) -> mean VAD prob over the word`. Dropped words are logged (reason edge_word_no_vad)."""
        thr, lead_thr = self.cfg.edge_word_min_vad, self.cfg.lead_word_min_vad
        a, b = 0, len(words)
        while a < b and vad_of(words[a]) < lead_thr:
            a += 1
        while b > a and vad_of(words[b - 1]) < thr:
            b -= 1
        dropped = words[:a] + words[b:]
        if dropped and self.rejected is not None:
            self.rejected.log(EDGE_WORD, stage=stage, text="".join(w.text for w in dropped).strip(),
                              audio_s=sum(w.end - w.start for w in dropped), mic_id=mic_id, language=language,
                              stream_start=round(dropped[0].start, 3),
                              word_vad=[round(vad_of(w), 3) for w in dropped])
        return words[a:b]

    def check_translation(self, source: str, output: str, src_lang: str, tgt_lang: str, mic_id: int = 0,
                          stream_start: float | None = None) -> str | None:
        g = self.cfg
        reason = None
        out_toks, src_toks = T.tokens(output), T.tokens(source)
        if _MARKUP.search(output) and not _MARKUP.search(source):
            reason = TR_MARKUP
        elif src_toks and not out_toks:
            reason = TR_EMPTY
        elif out_toks:
            reps, _ = T.max_consecutive_repeat(out_toks)
            src_reps, _ = T.max_consecutive_repeat(src_toks)
            if (reps > g.max_repeats and reps > src_reps) or (T.has_char_loop(output) and not T.has_char_loop(source)):
                reason = TR_REPETITION
            elif len(out_toks) > g.tr_max_len_ratio * max(len(src_toks), 2):
                reason = TR_LENGTH
        if reason and self.rejected is not None:
            self.rejected.log(reason, stage="translation", text=output, audio_s=0.0, mic_id=mic_id,
                              language=f"{src_lang}>{tgt_lang}", stream_start=stream_start, source_text=source)
        return reason
