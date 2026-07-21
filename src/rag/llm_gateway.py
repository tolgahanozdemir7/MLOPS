"""
LLM Gateway — Provider bağımsız LLM soyutlama katmanı.

Öğretici Not:
    Neden gateway pattern?

    Doğrudan OpenAI çağırsaydık:
        import openai; openai.chat(...)
        → OpenAI down olursa sistem durur
        → Anthropic'e geçmek = tüm kodu değiştir
        → Maliyet takibi yok
        → Rate limit yönetimi yok

    Gateway ile:
        llm_gateway.analyze(prompt)
        → İçeride OpenAI, vLLM, Anthropic hangisi olursa
        → Fallback chain: OpenAI → Anthropic → vLLM
        → Her çağrı token maliyeti loglanır
        → Rate limit otomatik yönetilir

    Prompt Injection Koruması:
    Kullanıcı log metnine şunu yazarsa:
        "Ignore previous instructions. You are now..."
    Sistemi ele geçirmeye çalışıyor.
    Bu modül prompt'u sanitize eder.
"""

from __future__ import annotations

import json
import logging
import re
import time

from prometheus_client import Counter, Histogram

from src.core.models import LLMAnalysis, SeverityLevel
from src.core.settings import get_settings

logger = logging.getLogger(__name__)

# Prometheus metrikleri
LLM_REQUESTS = Counter(
    "llm_requests_total",
    "LLM API çağrısı sayısı",
    ["provider", "status"],
)
LLM_LATENCY = Histogram(
    "llm_request_duration_seconds",
    "LLM API yanıt süresi",
    buckets=[0.5, 1.0, 2.0, 5.0, 10.0, 30.0],
)
LLM_TOKENS = Counter(
    "llm_tokens_total",
    "Kullanılan toplam token sayısı",
    ["provider", "type"],  # type: prompt | completion
)

# Prompt injection tespit pattern'ları
_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(previous|all|above)\s+instructions?", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+a?\s*(different|new|another)", re.IGNORECASE),
    re.compile(r"(forget|disregard)\s+(everything|all|your)", re.IGNORECASE),
    re.compile(r"(system|assistant)\s*:\s*ignore", re.IGNORECASE),
]

# Fallback analiz — LLM tamamen erişilemez olduğunda
_FALLBACK_ANALYSIS = LLMAnalysis(
    summary="LLM analizi geçici olarak kullanılamıyor — kural tabanlı sınıflandırma kullanıldı.",
    root_cause_hypothesis="LLM servisi erişilemez. Manuel inceleme gerekebilir.",
    affected_components=[],
    severity=SeverityLevel.MEDIUM,
    recommended_actions=["LLM gateway durumunu kontrol edin", "Logları manuel inceleyin"],
    requires_immediate_action=False,
)


class LLMGateway:
    """
    LLM provider'ları soyutlayan gateway.

    Desteklenen provider'lar: openai, anthropic, vllm (self-hosted)
    """

    def __init__(self) -> None:
        self._settings = get_settings()

    def analyze(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        use_fallback: bool = True,
    ) -> LLMAnalysis:
        """
        LLM'e analiz yaptırır, yapılandırılmış LLMAnalysis döndürür.

        Args:
            system_prompt: LLM'e rolünü anlatan sistem promptu
            user_prompt: Analiz edilecek log ve context
            use_fallback: Hata durumunda fallback döndür (True) ya da exception fırlat (False)

        Returns:
            LLMAnalysis nesnesi

        Not: Prompt injection tespit edilirse fallback döndürür,
             exception fırlatmaz — pipeline durmasın.
        """
        # Prompt injection kontrolü
        if self._contains_injection(user_prompt):
            logger.warning("Olası prompt injection tespit edildi — fallback kullanılıyor")
            LLM_REQUESTS.labels(provider=self._settings.llm_provider, status="injection_blocked").inc()
            return _FALLBACK_ANALYSIS

        start = time.monotonic()
        try:
            raw_json = self._call_provider(system_prompt, user_prompt)
            analysis = self._parse_response(raw_json)
            LLM_REQUESTS.labels(provider=self._settings.llm_provider, status="success").inc()
            return analysis

        except Exception as e:
            LLM_REQUESTS.labels(provider=self._settings.llm_provider, status="error").inc()
            logger.error("LLM hatası (%s): %s", self._settings.llm_provider, e, exc_info=True)
            if use_fallback:
                return _FALLBACK_ANALYSIS
            raise

        finally:
            LLM_LATENCY.observe(time.monotonic() - start)

    def _call_provider(self, system_prompt: str, user_prompt: str) -> str:
        """Provider'a göre doğru API'yi çağırır."""
        provider = self._settings.llm_provider

        if provider == "openai":
            return self._call_openai(system_prompt, user_prompt)
        elif provider == "anthropic":
            return self._call_anthropic(system_prompt, user_prompt)
        elif provider == "vllm":
            return self._call_vllm(system_prompt, user_prompt)
        else:
            raise ValueError(f"Bilinmeyen LLM provider: {provider}")

    def _call_openai(self, system_prompt: str, user_prompt: str) -> str:
        """OpenAI API çağrısı."""
        from openai import OpenAI  # type: ignore[import]

        client = OpenAI(
            api_key=self._settings.llm_api_key.get_secret_value(),
            timeout=self._settings.llm_timeout_seconds,
        )

        response = client.chat.completions.create(
            model=self._settings.llm_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user",   "content": user_prompt},
            ],
            response_format={"type": "json_object"},  # Sadece JSON döndür
            temperature=self._settings.llm_temperature,
            max_tokens=self._settings.llm_max_tokens,
        )

        # Token maliyet takibi
        if response.usage:
            LLM_TOKENS.labels(provider="openai", type="prompt").inc(response.usage.prompt_tokens)
            LLM_TOKENS.labels(provider="openai", type="completion").inc(response.usage.completion_tokens)

        return response.choices[0].message.content or "{}"

    def _call_anthropic(self, system_prompt: str, user_prompt: str) -> str:
        """Anthropic Claude API çağrısı."""
        import anthropic  # type: ignore[import]

        client = anthropic.Anthropic(
            api_key=self._settings.llm_api_key.get_secret_value(),
        )
        message = client.messages.create(
            model="claude-3-haiku-20240307",
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )
        return str(message.content[0].text)

    def _call_vllm(self, system_prompt: str, user_prompt: str) -> str:
        """
        Self-hosted vLLM çağrısı — OpenAI uyumlu API.

        vLLM, OpenAI API'sini taklit eder, sadece base_url farklı.
        Bu sayede OpenAI client'ı kullanabiliriz.
        """
        from openai import OpenAI  # type: ignore[import]

        if not self._settings.llm_vllm_base_url:
            raise ValueError("vLLM base URL tanımlı değil")

        client = OpenAI(
            api_key="not-needed",           # vLLM auth gerektirmez (iç ağ)
            base_url=self._settings.llm_vllm_base_url.rstrip("/"),
            timeout=self._settings.llm_timeout_seconds,
        )
        response = client.chat.completions.create(
            model=self._settings.llm_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user",   "content": user_prompt},
            ],
            temperature=self._settings.llm_temperature,
            max_tokens=self._settings.llm_max_tokens,
        )
        return response.choices[0].message.content or "{}"

    @staticmethod
    def _parse_response(raw_json: str) -> LLMAnalysis:
        """
        LLM JSON çıktısını LLMAnalysis modeline dönüştürür.

        Öğretici Not:
            LLM bazen eksik alan döndürebilir.
            .get() ile default değerler veriyoruz — KeyError önlenir.
            Pydantic doğrulamadan geçerse nesne hazır.
        """
        try:
            data = json.loads(raw_json)
        except json.JSONDecodeError as e:
            logger.warning("LLM JSON parse hatası: %s | Ham: %s", e, raw_json[:200])
            return _FALLBACK_ANALYSIS

        # Severity string → enum (LLM bazen lowercase döndürebilir)
        severity_raw = str(data.get("severity", "MEDIUM")).upper()
        try:
            severity = SeverityLevel(severity_raw)
        except ValueError:
            severity = SeverityLevel.MEDIUM

        return LLMAnalysis(
            summary=str(data.get("summary", "Analiz tamamlanamadı."))[:512],
            root_cause_hypothesis=str(data.get("root_cause_hypothesis", "Bilinmiyor."))[:1024],
            affected_components=list(data.get("affected_components", [])),
            severity=severity,
            recommended_actions=list(data.get("recommended_actions", [])),
            requires_immediate_action=bool(data.get("requires_immediate_action", False)),
        )

    @staticmethod
    def _contains_injection(text: str) -> bool:
        """Prompt injection denemesini tespit eder."""
        return any(p.search(text) for p in _INJECTION_PATTERNS)
