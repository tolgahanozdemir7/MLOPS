"""
Log Tokenizer — Metni Triton için hazırlar.

Öğretici Not:
    Tokenization nasıl çalışır?

    "Payment timeout error"
         ↓ tokenize
    [7187, 28394, 7561, 2023]   ← input_ids (kelime → sayı)
    [1,    1,     1,    1   ]   ← attention_mask (gerçek token)
    [0,    0,     0,    0,  0, ... 0]  ← padding (512'ye tamamla)

    Neden 512? Triton modelimizin max sequence length'i bu.
    Daha uzun loglar kesilir (truncation), kısa olanlar doldurulur (padding).

    sentence-transformers kullanıyoruz çünkü log metinleri için
    iyi kalite embedding üretiyor ve hızlı.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

# Model adı — Triton'daki embedding modeliyle aynı model
_TOKENIZER_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
_MAX_LENGTH = 512


@lru_cache(maxsize=1)
def _get_tokenizer() -> object:
    """
    Tokenizer'ı bir kez yükler, cache'ler.

    lru_cache kritik — her çağrıda model dosyalarını yüklememek için.
    Model yükleme ~500ms sürer. Bir kez yükle, hep kullan.
    """
    try:
        from transformers import AutoTokenizer  # type: ignore[import]

        logger.info("Tokenizer yükleniyor: %s", _TOKENIZER_MODEL)
        tokenizer = AutoTokenizer.from_pretrained(_TOKENIZER_MODEL)
        logger.info("Tokenizer hazır")
        return tokenizer
    except Exception as e:
        logger.error("Tokenizer yükleme hatası: %s", e)
        raise


class LogTokenizer:
    """
    Log metinlerini Triton'a uygun numpy array'lere dönüştürür.
    """

    def __init__(self, max_length: int = _MAX_LENGTH) -> None:
        self.max_length = max_length

    def encode_batch(self, texts: list[str]) -> tuple[np.ndarray, np.ndarray]:
        """
        Metin listesini batch olarak encode eder.

        Args:
            texts: Log mesajları listesi

        Returns:
            (input_ids, attention_mask) — her biri shape: (batch_size, max_length)

        Örnek:
            texts = ["OOM error", "Payment timeout"]
            input_ids, attention_mask = tokenizer.encode_batch(texts)
            # input_ids.shape = (2, 512)
            # attention_mask.shape = (2, 512)
        """
        tokenizer = _get_tokenizer()
        encoded = tokenizer(  # type: ignore[operator]
            texts,
            padding="max_length",      # Hepsini 512'ye tamamla
            truncation=True,           # 512'den uzunları kes
            max_length=self.max_length,
            return_tensors="np",       # numpy array döndür (torch değil)
        )

        input_ids: np.ndarray = encoded["input_ids"].astype(np.int64)
        attention_mask: np.ndarray = encoded["attention_mask"].astype(np.int64)

        return input_ids, attention_mask

    def encode_single(self, text: str) -> tuple[np.ndarray, np.ndarray]:
        """Tek metni encode eder. Batch dim ekler: shape (1, 512)."""
        return self.encode_batch([text])
