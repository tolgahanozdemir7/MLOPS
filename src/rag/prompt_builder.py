"""
Prompt Builder — LLM için zenginleştirilmiş prompt oluşturur.

Öğretici Not:
    Prompt mühendisliği neden önemli?

    KÖTÜ prompt:
        "Bu logu analiz et: ERROR payment timeout"
        → LLM: "Bu bir hata mesajıdır."  ← Yararsız

    İYİ prompt:
        System: Sen deneyimli bir SRE uzmanısın...
        Context: Geçen hafta benzer hata → disk doluydu
        Query: Bu logu analiz et, JSON döndür
        → LLM: { "root_cause": "disk doldu", "action": [...] }  ← Kullanışlı

    temperature=0.1 neden?
    Yüksek temperature → yaratıcı ama tutarsız
    Düşük temperature → deterministik, tekrar üretilebilir
    Analiz için düşük temperature doğru seçim.

    JSON mode (response_format):
    LLM bazen Markdown içinde JSON veya açıklama ekler.
    json_object modu sadece geçerli JSON döndürür.
"""

from __future__ import annotations

from src.core.models import SimilarIncident

# =============================================================
# System Prompt — LLM'e rolünü anlatır
# =============================================================
SYSTEM_PROMPT = """Sen üst düzey bir Site Reliability Engineer (SRE) ve güvenlik uzmanısın.
Sana production sistemlerinden gelen log analizleri yapman için yardımcı oluyorsun.

KURALLARIN:
1. Sadece log kanıtına dayalı analiz yap — spekülatif olma.
2. Kök neden hipotezi için benzer geçmiş olayları dikkate al.
3. Önerilen aksiyonlar somut ve uygulanabilir olsun.
4. Güvenlik bulgularını açıkça belirt.
5. YANITI SADECE GEÇERLİ JSON OLARAK DÖNDÜR — başka metin ekleme.

ÇIKTI FORMATI (kesinlikle bu schema):
{
  "summary": "string (max 200 karakter — ne oldu?)",
  "root_cause_hypothesis": "string (max 500 karakter — neden oldu?)",
  "affected_components": ["string", ...],
  "severity": "LOW | MEDIUM | HIGH | CRITICAL",
  "recommended_actions": ["string", ...],
  "requires_immediate_action": boolean
}"""


def build_analysis_prompt(
    current_log: str,
    service: str,
    level: str,
    context_chunks: list[SimilarIncident],
) -> str:
    """
    LLM analizi için zenginleştirilmiş prompt oluşturur.

    Args:
        current_log: Analiz edilecek log mesajı
        service: Log'un geldiği servis
        level: Log seviyesi (ERROR, CRITICAL vb.)
        context_chunks: Milvus'tan bulunan benzer geçmiş olaylar

    Returns:
        LLM'e gönderilecek prompt string'i
    """
    # Benzer olayları formatla
    if context_chunks:
        context_lines = []
        for i, chunk in enumerate(context_chunks, 1):
            context_lines.append(
                f"[Olay {i}] Servis: {chunk.service} | "
                f"Zaman: {chunk.timestamp} | "
                f"Severity: {chunk.severity_max} | "
                f"Benzerlik: {chunk.similarity_score:.2f}\n"
                f"{chunk.text_preview}"
            )
        context_section = "\n---\n".join(context_lines)
    else:
        context_section = "Benzer geçmiş olay bulunamadı."

    return f"""## Analiz Edilecek Log

Servis   : {service}
Seviye   : {level}
Mesaj    : {current_log}

## Benzer Geçmiş Olaylar (Semantik Arama ile Bulunanlar)

{context_section}

## Görev

Yukarıdaki logu analiz et.
Geçmiş benzer olayları dikkate alarak kök neden hipotezi kur.
Tanımlı JSON formatında döndür."""
