# MT benchmark set

`pairs.tsv`: 30 German/English sentence pairs (tab-separated), written for this project by the
assistant to cover normal speech, technical terms, numbers, long sentences and conversational speech.
Used in both directions (de→en: column 1 → column 2; en→de: column 2 → column 1).

Limitations: one reference per sentence, written by the same author for both sides; chrF scores
are for **comparing engines on this set**, not absolute translation-quality claims. Replace or extend
with professionally translated references for a stronger benchmark.
