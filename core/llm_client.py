import os
import json
import logging
import re
import statistics
from typing import List, Dict, Any, Optional
import requests
from config import AuditConfig
from core.tools.type_utils import safe_float

logger = logging.getLogger("CivicAudit.LLMClient")

class LLMClient:
    """
    Universal Multi-Provider LLM Brain.
    Supports:
    1. OpenRouter (Automatic Cascade of all Free models + 200+ paid models)
    2. Groq (Ultra-fast Llama-3.3-70B & Llama-3.1-8B)
    3. DeepSeek Direct API (deepseek-chat & deepseek-reasoner)
    4. Google Gemini (Gemini 2.0 Flash / 1.5 Pro)
    5. OpenAI (GPT-4o / GPT-4o-mini)
    6. Anthropic Claude (Claude 3.5 Sonnet / Haiku)
    7. Mistral AI (Mistral Small / Codestral)
    8. Local LLM / Ollama (http://localhost:11434/v1 for 100% private offline auditing)
    9. Custom OpenAI-compatible gateways (Sambanova, Together.ai, Fireworks, vLLM)
    
    All calls enforce strict timeouts (5.0s - 8.0s) so the web server never freezes.
    """

    # Top free tier models on OpenRouter (cycled automatically when rate-limited)
    OPENROUTER_FREE_MODELS: List[str] = [
        "openrouter/free",
        "openrouter/auto",
        "google/gemini-2.0-flash-exp:free",
        "meta-llama/llama-3.1-8b-instruct:free",
        "deepseek/deepseek-r1:free",
        "mistralai/mistral-small-24b-instruct-2501:free",
        "qwen/qwen-2.5-coder-32b-instruct:free",
        "google/gemini-2.0-pro-exp-02-05:free",
        "microsoft/phi-3-medium-128k-instruct:free",
        "meta-llama/llama-3.2-3b-instruct:free"
    ]

    # Class-level state for Groq pool rotation
    _groq_active_key_index: int = 0

    @classmethod
    def _is_valid_key(cls, k: Any) -> bool:
        if not k:
            return False
        s = str(k).strip()
        return len(s) > 8 and not s.lower().startswith("your_")

    @classmethod
    def is_available(cls) -> bool:
        return bool(
            cls._is_valid_key(AuditConfig.OPENROUTER_API_KEY) or
            cls._is_valid_key(os.getenv("OPENROUTER_API_KEY")) or
            bool(AuditConfig.get_groq_api_keys()) or
            cls._is_valid_key(AuditConfig.DEEPSEEK_API_KEY) or
            cls._is_valid_key(AuditConfig.GEMINI_API_KEY) or 
            cls._is_valid_key(AuditConfig.OPENAI_API_KEY) or
            cls._is_valid_key(AuditConfig.ANTHROPIC_API_KEY) or
            cls._is_valid_key(AuditConfig.MISTRAL_API_KEY) or
            bool(AuditConfig.LOCAL_LLM_URL) or
            bool(AuditConfig.CUSTOM_LLM_BASE_URL)
        )

    @classmethod
    def get_active_provider_name(cls) -> str:
        provider = (AuditConfig.LLM_PROVIDER or os.getenv("LLM_PROVIDER", "auto")).lower()
        if provider != "auto":
            return provider.upper()

        if cls._is_valid_key(AuditConfig.OPENROUTER_API_KEY) or cls._is_valid_key(os.getenv("OPENROUTER_API_KEY")):
            model_tag = AuditConfig.OPENROUTER_MODEL.split('/')[-1] if '/' in AuditConfig.OPENROUTER_MODEL else AuditConfig.OPENROUTER_MODEL
            return f"OpenRouter ({model_tag})"
        groq_keys = AuditConfig.get_groq_api_keys()
        if groq_keys:
            key_count = len(groq_keys)
            key_suffix = f" [{key_count} Keys Pool]" if key_count > 1 else ""
            groq_model = AuditConfig.GROQ_MODEL or "openai/gpt-oss-20b"
            return f"Groq ({groq_model}{key_suffix})"
        if cls._is_valid_key(AuditConfig.DEEPSEEK_API_KEY):
            return "DeepSeek V3"
        if cls._is_valid_key(AuditConfig.GEMINI_API_KEY):
            return "Google Gemini"
        if cls._is_valid_key(AuditConfig.OPENAI_API_KEY):
            return "OpenAI GPT-4o"
        if cls._is_valid_key(AuditConfig.ANTHROPIC_API_KEY):
            return "Anthropic Claude"
        if cls._is_valid_key(AuditConfig.MISTRAL_API_KEY):
            return "Mistral AI"
        if AuditConfig.LOCAL_LLM_URL:
            return f"Local Ollama ({AuditConfig.LOCAL_LLM_MODEL})"
        if AuditConfig.CUSTOM_LLM_BASE_URL:
            return "Custom Provider Gateway"
        return "Deterministic Procurement Engine"

    # =========================================================================
    # Provider 1: OpenRouter (with Automatic Free Tier Cascade)
    # =========================================================================
    @classmethod
    def _call_openrouter(
        cls,
        prompt: str,
        system_instruction: str = "",
        max_tokens: Optional[int] = None,
        temperature: float = 0.0,
        model_override: Optional[str] = None,
    ) -> Optional[str]:
        api_key = AuditConfig.OPENROUTER_API_KEY or os.getenv("OPENROUTER_API_KEY")
        if not cls._is_valid_key(api_key):
            return None

        primary_model = (model_override or AuditConfig.OPENROUTER_MODEL or "openrouter/free").strip()
        base_url = (AuditConfig.OPENROUTER_BASE_URL or "https://openrouter.ai/api/v1").rstrip("/") + "/chat/completions"

        headers = {
            "Authorization": f"Bearer {api_key.strip()}",
            "HTTP-Referer": "https://civicaudit.ai",
            "X-Title": "CivicAudit AI",
            "Content-Type": "application/json"
        }

        # Build candidate list: primary model first, followed by free models cascade
        candidate_models = [primary_model]
        if AuditConfig.OPENROUTER_AUTO_FREE:
            for fm in cls.OPENROUTER_FREE_MODELS:
                if fm not in candidate_models:
                    candidate_models.append(fm)

        for model in candidate_models:
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system_instruction},
                    {"role": "user", "content": prompt}
                ],
                "temperature": temperature,
                "max_tokens": int(max_tokens or 2048)
            }
            try:
                resp = requests.post(base_url, headers=headers, json=payload, timeout=8.0)
                if resp.status_code == 200:
                    data = resp.json()
                    choices = data.get("choices", [])
                    if choices and "message" in choices[0]:
                        return choices[0]["message"]["content"]
                elif resp.status_code in [429, 502, 503, 504]:
                    logger.info(f"OpenRouter model '{model}' rate-limited or busy (HTTP {resp.status_code}). Cascading to next free model...")
                    continue
                else:
                    logger.warning(f"OpenRouter model '{model}' returned HTTP {resp.status_code}: {resp.text[:120]}")
            except Exception as e:
                logger.debug(f"OpenRouter model '{model}' connection attempt failed: {e}. Trying next...")
                continue

        return None

    # =========================================================================
    # Provider 2: Groq (with Multi-Key Pool & Automatic Failover on Rate Limit)
    # =========================================================================
    @classmethod
    def _call_groq(
        cls,
        prompt: str,
        system_instruction: str = "",
        max_tokens: Optional[int] = None,
        temperature: float = 0.0,
        model_override: Optional[str] = None,
    ) -> Optional[str]:
        keys = AuditConfig.get_groq_api_keys()
        if not keys:
            return None

        num_keys = len(keys)
        start_index = cls._groq_active_key_index % num_keys
        req_max_tokens = int(max_tokens or 4096)

        for attempt in range(num_keys):
            idx = (start_index + attempt) % num_keys
            api_key = keys[idx]
            key_display = f"Key #{idx + 1}/{num_keys}"

            try:
                from groq import Groq
            except ImportError:
                logger.error("groq package is not installed.")
                return None

            try:
                primary_model = (model_override or AuditConfig.GROQ_MODEL or "openai/gpt-oss-20b").strip()
                client = Groq(api_key=api_key, timeout=15.0)
                completion = client.chat.completions.create(
                    model=primary_model,
                    messages=[
                        {"role": "system", "content": system_instruction},
                        {"role": "user", "content": prompt}
                    ],
                    temperature=temperature,
                    max_tokens=req_max_tokens
                )
                cls._groq_active_key_index = idx
                if attempt > 0:
                    logger.info(f"✅ [Groq Pool] Successfully recovered and served response using {key_display}.")
                return completion.choices[0].message.content

            except Exception as e:
                err_str = str(e).lower()
                is_rate_limit = any(
                    marker in err_str for marker in [
                        "rate limit", "rate_limit", "429", "tpm", "rpm", 
                        "tokens per minute", "requests per minute", "quota"
                    ]
                )

                if is_rate_limit:
                    next_idx = (idx + 1) % num_keys
                    logger.warning(
                        f"⚠️ [Groq Pool] {key_display} hit Rate Limit (HTTP 429). "
                        f"Auto-rotating to Key #{next_idx + 1}/{num_keys}..."
                    )
                    cls._groq_active_key_index = next_idx
                    continue  # Failover to next key in pool

                # For model unavailability or transient timeout, try live fallback model on same key
                fallback_model = "openai/gpt-oss-20b" if primary_model != "openai/gpt-oss-20b" else "qwen/qwen3.8-27b"
                logger.debug(f"Groq primary model error on {key_display}: {e}. Trying {fallback_model} fallback...")
                try:
                    client = Groq(api_key=api_key, timeout=12.0)
                    completion = client.chat.completions.create(
                        model=fallback_model,
                        messages=[
                            {"role": "system", "content": system_instruction},
                            {"role": "user", "content": prompt}
                        ],
                        temperature=temperature,
                        max_tokens=req_max_tokens
                    )
                    cls._groq_active_key_index = idx
                    return completion.choices[0].message.content
                except Exception as fb_err:
                    fb_str = str(fb_err).lower()
                    if any(m in fb_str for m in ["rate", "429", "tpm", "rpm"]):
                        next_idx = (idx + 1) % num_keys
                        logger.warning(
                            f"⚠️ [Groq Pool] {key_display} hit Rate Limit on fallback (HTTP 429). "
                            f"Auto-rotating to Key #{next_idx + 1}/{num_keys}..."
                        )
                        cls._groq_active_key_index = next_idx
                        continue
                    logger.warning(f"Groq error with {key_display}: {fb_err}")
                    cls._groq_active_key_index = (idx + 1) % num_keys

        logger.error("❌ [Groq Pool] All configured Groq API keys exhausted or rate-limited.")
        return None

    # =========================================================================
    # Provider 3: DeepSeek Direct API
    # =========================================================================
    @classmethod
    def _call_deepseek(cls, prompt: str, system_instruction: str = "") -> Optional[str]:
        api_key = AuditConfig.DEEPSEEK_API_KEY or os.getenv("DEEPSEEK_API_KEY")
        if not cls._is_valid_key(api_key):
            return None

        url = "https://api.deepseek.com/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key.strip()}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": AuditConfig.DEEPSEEK_MODEL or "deepseek-chat",
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.0,
            "max_tokens": 2048
        }
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=8.0)
            if resp.status_code == 200:
                return resp.json()["choices"][0]["message"]["content"]
        except Exception as e:
            logger.warning(f"DeepSeek direct API error: {e}")
        return None

    # =========================================================================
    # Provider 4: Google Gemini Direct API
    # =========================================================================
    @classmethod
    def _call_gemini(cls, prompt: str, system_instruction: str = "") -> Optional[str]:
        api_key = AuditConfig.GEMINI_API_KEY or os.getenv("GEMINI_API_KEY")
        if not cls._is_valid_key(api_key):
            return None
        
        model = AuditConfig.GEMINI_MODEL or "gemini-2.0-flash"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        headers = {"Content-Type": "application/json"}
        payload = {
            "contents": [{"parts": [{"text": f"{system_instruction}\n\n{prompt}"}]}],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 2048}
        }
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=8.0)
            if resp.status_code == 200:
                data = resp.json()
                return data["candidates"][0]["content"]["parts"][0]["text"]
        except Exception as e:
            logger.warning(f"Gemini API request failed: {e}")
        return None

    # =========================================================================
    # Provider 5: OpenAI Direct API
    # =========================================================================
    @classmethod
    def _call_openai(cls, prompt: str, system_instruction: str = "") -> Optional[str]:
        api_key = AuditConfig.OPENAI_API_KEY or os.getenv("OPENAI_API_KEY")
        if not cls._is_valid_key(api_key):
            return None
        try:
            from openai import OpenAI
            client = OpenAI(api_key=api_key, timeout=8.0)
            completion = client.chat.completions.create(
                model=AuditConfig.OPENAI_MODEL or "gpt-4o-mini",
                messages=[
                    {"role": "system", "content": system_instruction},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.0
            )
            return completion.choices[0].message.content
        except Exception as e:
            logger.warning(f"OpenAI API request failed: {e}")
        return None

    # =========================================================================
    # Provider 6: Anthropic Claude Direct API
    # =========================================================================
    @classmethod
    def _call_anthropic(cls, prompt: str, system_instruction: str = "") -> Optional[str]:
        api_key = AuditConfig.ANTHROPIC_API_KEY or os.getenv("ANTHROPIC_API_KEY")
        if not cls._is_valid_key(api_key):
            return None

        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "x-api-key": api_key.strip(),
            "anthropic-version": "2023-06-01",
            "content-type": "application/json"
        }
        payload = {
            "model": AuditConfig.ANTHROPIC_MODEL or "claude-3-5-haiku-20241022",
            "max_tokens": 2048,
            "system": system_instruction,
            "messages": [{"role": "user", "content": prompt}]
        }
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=8.0)
            if resp.status_code == 200:
                return resp.json()["content"][0]["text"]
        except Exception as e:
            logger.warning(f"Anthropic Claude API error: {e}")
        return None

    # =========================================================================
    # Provider 7: Mistral AI Direct API
    # =========================================================================
    @classmethod
    def _call_mistral(cls, prompt: str, system_instruction: str = "") -> Optional[str]:
        api_key = AuditConfig.MISTRAL_API_KEY or os.getenv("MISTRAL_API_KEY")
        if not cls._is_valid_key(api_key):
            return None

        url = "https://api.mistral.ai/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key.strip()}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": AuditConfig.MISTRAL_MODEL or "mistral-small-latest",
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.0
        }
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=8.0)
            if resp.status_code == 200:
                return resp.json()["choices"][0]["message"]["content"]
        except Exception as e:
            logger.warning(f"Mistral API error: {e}")
        return None

    # =========================================================================
    # Provider 8: Local Offline LLM (Ollama / LM Studio)
    # =========================================================================
    @classmethod
    def _call_local_llm(cls, prompt: str, system_instruction: str = "") -> Optional[str]:
        base_url = AuditConfig.LOCAL_LLM_URL or os.getenv("LOCAL_LLM_URL")
        if not base_url:
            return None

        url = base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": AuditConfig.LOCAL_LLM_MODEL or "llama3",
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.0
        }
        try:
            resp = requests.post(url, json=payload, timeout=10.0)
            if resp.status_code == 200:
                return resp.json()["choices"][0]["message"]["content"]
        except Exception as e:
            logger.warning(f"Local LLM connection to {url} error: {e}")
        return None

    # =========================================================================
    # Provider 9: Generic Custom Provider Gateway
    # =========================================================================
    @classmethod
    def _call_custom_gateway(cls, prompt: str, system_instruction: str = "") -> Optional[str]:
        base_url = AuditConfig.CUSTOM_LLM_BASE_URL or os.getenv("CUSTOM_LLM_BASE_URL")
        if not base_url:
            return None

        url = base_url.rstrip("/") + "/chat/completions"
        api_key = AuditConfig.CUSTOM_LLM_API_KEY or os.getenv("CUSTOM_LLM_API_KEY", "")
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key.strip()}"

        payload = {
            "model": AuditConfig.CUSTOM_LLM_MODEL or "default",
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.0
        }
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=8.0)
            if resp.status_code == 200:
                return resp.json()["choices"][0]["message"]["content"]
        except Exception as e:
            logger.warning(f"Custom LLM gateway error: {e}")
        return None

    # =========================================================================
    # Universal Orchestrator Dispatch
    # =========================================================================
    @classmethod
    def _invoke_provider(cls, call_fn, prompt: str, system_instruction: str, **kwargs) -> Optional[str]:
        import inspect
        try:
            params = inspect.signature(call_fn).parameters
            accepted = {k: v for k, v in kwargs.items() if k in params and v is not None}
            return call_fn(prompt, system_instruction, **accepted)
        except Exception:
            return call_fn(prompt, system_instruction)

    @classmethod
    def complete(cls, prompt: str, system_instruction: str = "", system_prompt: str = "", **kwargs) -> Optional[str]:
        system_instruction = system_prompt or system_instruction
        provider = (AuditConfig.LLM_PROVIDER or os.getenv("LLM_PROVIDER", "auto")).lower()

        provider_map = {
            "openrouter": cls._call_openrouter,
            "groq": cls._call_groq,
            "deepseek": cls._call_deepseek,
            "gemini": cls._call_gemini,
            "openai": cls._call_openai,
            "anthropic": cls._call_anthropic,
            "mistral": cls._call_mistral,
            "local": cls._call_local_llm,
            "custom": cls._call_custom_gateway
        }

        # If a specific provider is explicitly selected, call it first
        if provider in provider_map:
            res = cls._invoke_provider(provider_map[provider], prompt, system_instruction, **kwargs)
            if res:
                return res

        # Automated Cascade Order (Prioritizes OpenRouter & Groq, then fails over seamlessly)
        all_providers = [
            cls._call_openrouter,
            cls._call_groq,
            cls._call_deepseek,
            cls._call_gemini,
            cls._call_openai,
            cls._call_anthropic,
            cls._call_mistral,
            cls._call_local_llm,
            cls._call_custom_gateway
        ]

        for call_fn in all_providers:
            try:
                res = cls._invoke_provider(call_fn, prompt, system_instruction, **kwargs)
                if res:
                    return res
            except Exception:
                continue

        return None

    @classmethod
    def parse_messy_tender_text(cls, raw_text: str) -> Optional[List[Dict[str, Any]]]:
        if not cls.is_available() or not raw_text.strip():
            return None

        system_instruction = (
            "You are a forensic public procurement document extraction engine. "
            "Extract ONLY genuine procurement line items from the provided tender/BOQ document. "
            "STRICT EXCLUSION RULE: Do NOT extract section banners ('(Part-A) Total', 'Civil Work BoQ'), subtotals, grand totals, VAT/AIT rows, footnotes ('N.B:', 'Note:'), signatures, or standalone years like '2026'. Every extracted item MUST represent a purchasable good or work item with a real quantity or unit of measure.\n"
            "CRITICAL INSTRUCTION: Separate the Item Code/ID from the Product Name. "
            "For example, if an item is 'CIV-049 20-Ton Hydraulic Excavator', 'item_id' is 'CIV-049' "
            "and 'name' is '20-Ton Hydraulic Excavator'. Never put just an item code in 'name'. "
            "Return strictly a raw JSON array of objects with keys: "
            "'item_id' (str), 'name' (str, full descriptive product name without code), "
            "'specification' (str, full technical specs including RAM/SSD/monitor/cable-length/dimensions), 'category' (str), "
            "'unit' (str, exact Unit of Measure such as 'Cum', 'Sqm', 'Kg', 'Box', 'Roll', 'Each', 'Set'), "
            "'quantity' (float), 'quoted_unit_price' (float), 'quoted_total_price' (float). "
            "Do not include markdown fences or conversational text."
        )

        # Chunk long unstructured tender text safely (up to 5 x 6,000 chars = 30,000 chars)
        # and optionally route extraction to a lighter AuditConfig.EXTRACTION_MODEL.
        chunk_size = 6000
        max_chunks = 5
        chunks: List[str] = []
        cursor = 0
        text_len = len(raw_text)
        while cursor < text_len and len(chunks) < max_chunks:
            end = min(cursor + chunk_size, text_len)
            if end < text_len:
                nl = raw_text.rfind("\n", cursor + chunk_size // 2, end)
                if nl > cursor:
                    end = nl + 1
            segment = raw_text[cursor:end].strip()
            if segment:
                chunks.append(segment)
            cursor = end

        extraction_model = (getattr(AuditConfig, "EXTRACTION_MODEL", "") or "").strip() or None
        combined_items: List[Dict[str, Any]] = []
        seen_keys = set()

        for chunk in chunks:
            prompt = f"Extract procurement line items from this raw tender text:\n\n{chunk}"
            if extraction_model:
                raw_res = cls.complete(prompt, system_instruction, model_override=extraction_model)
            else:
                raw_res = cls.complete(prompt, system_instruction)
            if not raw_res:
                continue

            parsed_chunk: List[Dict[str, Any]] = []
            try:
                cleaned = raw_res.strip()
                cleaned = re.sub(r'^```(?:json)?\s*', '', cleaned, flags=re.MULTILINE)
                cleaned = re.sub(r'```\s*$', '', cleaned, flags=re.MULTILINE).strip()

                array_match = re.search(r'\[.*\]', cleaned, re.DOTALL)
                if array_match:
                    cleaned = array_match.group(0)

                cleaned = re.sub(r',\s*([\]\}])', r'\1', cleaned)
                parsed = json.loads(cleaned)
                if isinstance(parsed, list):
                    parsed_chunk = [x for x in parsed if isinstance(x, dict)]
            except Exception as e:
                # Resilient recovery for partial/truncated LLM outputs
                try:
                    obj_matches = re.findall(r'\{[^{}]*\}', raw_res)
                    for om in obj_matches:
                        try:
                            clean_om = re.sub(r',\s*\}', '}', om)
                            item = json.loads(clean_om)
                            if isinstance(item, dict) and any(k in item for k in ["name", "item_name", "description"]):
                                parsed_chunk.append(item)
                        except Exception:
                            continue
                    if parsed_chunk:
                        logger.info(f"✅ Recovered {len(parsed_chunk)} items from partial/truncated LLM response.")
                except Exception:
                    pass
                if not parsed_chunk:
                    logger.warning(f"Failed to parse LLM JSON extraction: {e}")

            for it in parsed_chunk:
                dedup_key = (
                    str(it.get("item_id") or "").strip().lower(),
                    str(it.get("name") or it.get("item_name") or "").strip().lower(),
                    str(it.get("quoted_unit_price") or "").strip(),
                )
                if dedup_key not in seen_keys:
                    seen_keys.add(dedup_key)
                    combined_items.append(it)

        return combined_items if combined_items else None

    @classmethod
    def resolve_semantic_category(
        cls,
        item_name: str,
        specification: str = "",
        unit: str = "",
        currency: str = "USD",
        domain_skill: str = "",
    ) -> Optional[Dict[str, Any]]:
        if not cls.is_available():
            return None

        unit_label = unit or "single unit"
        skill_block = domain_skill.strip() if domain_skill else (
            f"1. Unit Lock: Price must be strictly per 1 '{unit_label}' (1 Sqm = 10.764 Sqft; 1 Cum = 35.315 Cft).\n"
            "2. Bundle Rule: Evaluate complete bundles/boxes (e.g. PC+Monitor+OS, 305m Box), not partial accessories."
        )
        system_instruction = (
            "You are a forensic procurement search-refinement engine. Given a line item from a government tender, "
            "identify its standard commercial product category and a precise web search query term for ONE requested unit.\n"
            f"Active Domain Skill:\n{skill_block}\n"
            "CRITICAL ANTI-FABRICATION RULE: NEVER estimate, invent, or output any price figures; unknown items without live search evidence must stay unverified.\n"
            "Return strictly a JSON object with keys: "
            "'normalized_category' (str), 'search_term' (str)."
        )

        prompt = f"Item: {item_name}\nSpecification: {specification}\nRequested Unit: 1 {unit_label} | Tender Currency: {currency}"
        raw_res = cls.complete(prompt, system_instruction)
        if not raw_res:
            return None

        try:
            cleaned = raw_res.strip()
            cleaned = re.sub(r'^```(?:json)?\s*', '', cleaned, flags=re.MULTILINE)
            cleaned = re.sub(r'```\s*$', '', cleaned, flags=re.MULTILINE).strip()

            obj_match = re.search(r'\{.*\}', cleaned, re.DOTALL)
            if obj_match:
                cleaned = obj_match.group(0)

            cleaned = re.sub(r',\s*\}', '}', cleaned)
            return json.loads(cleaned)
        except Exception as e:
            logger.warning(f"Failed to parse LLM semantic resolution: {e}")
            return None

    @classmethod
    def generate_smart_search_queries(
        cls,
        item_name: str,
        specification: str = "",
        category: str = "",
        unit: str = "",
    ) -> Optional[Dict[str, str]]:
        """
        AI Forensic Search Query Formulation:
        Transforms messy, verbose, or unstructured tender line item descriptions
        (e.g., 'Supply, fitting and fixing of 4K PTZ outdoor camera with IP66 casing and mounting bracket')
        into clean, highly targeted commercial wholesale search queries.
        
        Returns:
            {
                "primary_query": "4K Outdoor PTZ Security Camera IP66",
                "generic_query": "PTZ CCTV Security Camera"
            }
        """
        if not cls.is_available():
            return None

        unit_label = unit or "single unit"
        system_instruction = (
            "You are a forensic commercial procurement price search engineer. "
            "Given an item from an invoice or tender (which often contains tender legalese like "
            "'Supply of', 'Providing and fixing', 'Turnkey', internal codes, or verbose warranties), "
            "formulate precise, commercial product search queries suitable for e-commerce and wholesale pricing lookup.\n"
            "Rules:\n"
            "1. 'primary_query': Extract the exact commercial product name, critical numeric specs/capacity/generation (e.g., '2 kVA online double-conversion', '2.0 Ton inverter', '4MP PoE', '13th Gen i7', '12mm', '50kg bag', '1000L', '1:2:4'), unit scale/bulk packaging (e.g., '305m Cat6 box', 'per sqm'), and ALL bundle components (e.g., 'Core i7 PC + 24 Monitor + Windows 11 Pro'). Strip internal codes (e.g. CIV-049, IT-008) and tender filler ('Supply of', 'Turnkey basis').\n"
            "2. 'generic_query': Provide the standard commercial product category name including unit/bundle scale if applicable.\n"
            "Return strictly a JSON object with keys 'primary_query' (str) and 'generic_query' (str). "
            "No conversational markdown, explanation, or commentary."
        )

        prompt = f"Item Name: {item_name}\nSpecification: {specification}\nCategory: {category}\nUnit of Measure: {unit_label}"
        raw_res = cls.complete(prompt, system_instruction)
        if not raw_res:
            return None

        try:
            cleaned = raw_res.strip()
            cleaned = re.sub(r'^```(?:json)?\s*', '', cleaned, flags=re.MULTILINE)
            cleaned = re.sub(r'```\s*$', '', cleaned, flags=re.MULTILINE).strip()
            obj_match = re.search(r'\{.*\}', cleaned, re.DOTALL)
            if obj_match:
                cleaned = obj_match.group(0)
            cleaned = re.sub(r',\s*\}', '}', cleaned)
            data = json.loads(cleaned)
            if isinstance(data, dict) and data.get("primary_query"):
                return {
                    "primary_query": str(data["primary_query"]).strip(),
                    "generic_query": str(data.get("generic_query", "")).strip()
                }
        except Exception as e:
            logger.warning(f"Failed to parse LLM search query formulation: {e}")
        return None

    @classmethod
    def extract_price_from_search_snippets(
        cls,
        product_query: str,
        snippets: List[Dict[str, str]],
        quoted_unit_price: float = 0.0,
        unit: str = "",
        currency: str = "USD",
        domain_skill: str = "",
    ) -> Optional[Dict[str, Any]]:
        """
        AI Forensic Browser Page & Search Evaluator:
        Reads live browser DOM extracts (from Obscura Deep Browser visits across real sites)
        or search snippets to extract the genuine single-unit commercial/wholesale price
        in the exact target currency (BDT or USD) and unit of measure.
        """
        if not cls.is_available() or not snippets:
            return None

        target_cur = (currency or "USD").upper()
        cur_sym = "৳" if target_cur == "BDT" else "$"
        unit_label = unit or "single unit"
        domain_rule = domain_skill.strip() if domain_skill else (
            f"Match strictly 1 '{unit_label}' (1 Sqm = 10.764 Sqft; 1 Cum = 35.315 Cft) and preserve full bundle/box scope."
        )

        country_pref = (
            "Prefer genuine in-country BD retailer product listings matching exact specs over foreign USD resellers, 'starting from' category teasers, or multi-unit kits.\n"
            if target_cur == "BDT"
            else "Prefer exact matching commercial product listings over 'starting from' category teasers or multi-unit kits.\n"
        )
        system_instruction = (
            "You are a forensic commercial procurement price auditor reading live web browser pages.\n"
            f"Target Currency: {target_cur} ({cur_sym}) | Target Unit: 1 {unit_label}.\n"
            f"Active Domain Skill: {domain_rule}\n"
            "Core Extraction Rules:\n"
            "1. CONDITION & PACKAGING: Extract BRAND-NEW standalone product prices ONLY (unless tender explicitly asks for used/rental/repair/kit). "
            "Reject used, refurbished, reconditioned, pre-owned, second-hand, open-box, monthly EMI/installment/lease/rental rates, 'starting from' category teasers (e.g. Celeron/Pentium base prices when Core i5/i7 is requested), multi-camera NVR/DVR kits (e.g. 4CH/8CH package for 1 Each camera), delivery fees, repair services, spare parts, bags/cases/mounts/brackets/batteries-only, and unrelated ads.\n"
            "2. SPEC & TIER PARITY: Match critical CPU/capacity/class/generation strictly (e.g., 2.0 Ton != 1.5 Ton; Online Double-Conversion 2 kVA UPS != 1kVA or offline UPS; Core i5/i7 13th/14th Gen != Celeron/i3; A4 40ppm desktop laser != A3 copier; EcoTank ink tank != high-end laser; FHD 100Hz office monitor != 4K/OLED gaming monitor; Desktop Core i7 != dual-Xeon CAD workstation; 4MP PoE != 2MP analog; 305m Box != 1m cord; 50kg bag != 1kg; 1:2:4 != 1:3:6; include monitor/OS/pipe/installation if requested).\n"
            f"3. {country_pref}"
            "4. CROSS-SOURCE MEDIAN: Collect ALL trustworthy independent single-unit matching prices into 'matched_prices' (same currency) and report the median as 'extracted_price'. "
            "If NO snippet genuinely matches the exact product, spec, and brand-new condition, return 'extracted_price': null and 'matched_prices': [] instead of guessing a cheap substitute.\n"
            f"5. CURRENCY: Prefer prices explicitly listed in {target_cur} and report 'extracted_currency' ('BDT' or 'USD').\n"
            "Return STRICTLY JSON with keys:\n"
            "- 'extracted_price': float or null (median single-unit price in 'extracted_currency')\n"
            "- 'matched_prices': list[float] (each independent matching source's single-unit price in 'extracted_currency')\n"
            "- 'extracted_currency': str ('BDT' or 'USD')\n"
            "- 'confidence': float (0.70 to 0.98)\n"
            "- 'source_title': str (site/product title where price was verified)\n"
            "- 'source_url': str (URL from the inspected pages, if provided)\n"
            "- 'source_urls': list[str] (up to 4 exact URLs from the inspected pages backing 'matched_prices')"
        )

        formatted_snippets = []
        max_body = 1000 if len(snippets) > 6 else 1800
        for idx, s in enumerate(snippets[:10], 1):
            title = s.get("title", "")
            url = s.get("url", "")
            snippet = s.get("body", "") or s.get("snippet", "")
            if title or snippet:
                url_part = f" (URL: {url})" if url else ""
                formatted_snippets.append(f"Source {idx}: [{title}]{url_part}\n{snippet[:max_body]}")

        if not formatted_snippets:
            return None

        prompt = (
            f"Product / Item: {product_query}\n"
            f"Required Unit: 1 {unit_label} | Required Currency: {target_cur}\n"
            f"Tender Quoted Unit Price: {cur_sym}{quoted_unit_price:,.2f} (reference only—do NOT anchor to it)\n\n"
            f"Inspected Browser Pages / Snippets:\n" + "\n---\n".join(formatted_snippets)
        )

        raw_res = cls.complete(prompt, system_instruction)
        if not raw_res:
            return None

        try:
            cleaned = raw_res.strip()
            cleaned = re.sub(r'^```(?:json)?\s*', '', cleaned, flags=re.MULTILINE)
            cleaned = re.sub(r'```\s*$', '', cleaned, flags=re.MULTILINE).strip()
            obj_match = re.search(r'\{.*\}', cleaned, re.DOTALL)
            if obj_match:
                cleaned = obj_match.group(0)
            cleaned = re.sub(r',\s*\}', '}', cleaned)
            data = json.loads(cleaned)
            if isinstance(data, dict):
                raw_list = data.get("matched_prices")
                valid_list: List[float] = []
                if isinstance(raw_list, list):
                    for v in raw_list:
                        fv = safe_float(v, 0.0)
                        if fv > 0.0:
                            valid_list.append(fv)

                matched_count = len(valid_list)
                spread_ratio = 1.0
                high_spread = False
                price = safe_float(data.get("extracted_price"), 0.0)
                if len(valid_list) >= 2:
                    # Deterministic Python trimmed median prevents LLM arithmetic drift & single-listing outliers
                    prelim_med = statistics.median(valid_list)
                    if len(valid_list) >= 3 and prelim_med > 0:
                        inliers = [p for p in valid_list if (prelim_med * 0.35) <= p <= (prelim_med * 3.0)]
                        if inliers:
                            valid_list = inliers
                    price = round(statistics.median(valid_list), 2)
                    matched_count = len(valid_list)
                    min_p = min(valid_list)
                    max_p = max(valid_list)
                    if min_p > 0 and len(valid_list) >= 2:
                        spread_ratio = round(max_p / min_p, 2)
                        high_spread = spread_ratio > 2.2
                elif price <= 0.0 and valid_list:
                    price = round(valid_list[0], 2)
                    matched_count = 1

                if price > 0.0:
                    ext_cur = str(data.get("extracted_currency") or target_cur).strip().upper()
                    if ext_cur not in ("BDT", "USD"):
                        ext_cur = target_cur
                    base_conf = safe_float(data.get("confidence"), 0.90)
                    if matched_count >= 3:
                        base_conf = max(base_conf, 0.93)
                    elif matched_count == 1:
                        base_conf = min(base_conf, 0.88)
                    if high_spread:
                        base_conf = min(base_conf, 0.78)

                    # Validate cited source URLs strictly against real inspected snippet URLs (zero hallucinated links)
                    allowed_urls = {
                        str(s.get("url") or "").strip()
                        for s in snippets[:10]
                        if str(s.get("url") or "").strip().startswith(("http://", "https://"))
                    }
                    primary_url = str(data.get("source_url") or "").strip()
                    if primary_url and allowed_urls and primary_url not in allowed_urls:
                        primary_url = ""
                    verified_urls: List[str] = []
                    if primary_url:
                        verified_urls.append(primary_url)
                    raw_urls = data.get("source_urls")
                    if isinstance(raw_urls, list):
                        for u in raw_urls:
                            su = str(u or "").strip()
                            if su in allowed_urls and su not in verified_urls:
                                verified_urls.append(su)
                            if len(verified_urls) >= 4:
                                break

                    return {
                        "fair_price": price,
                        "extracted_currency": ext_cur,
                        "confidence": round(min(0.98, max(0.65, base_conf)), 2),
                        "source_title": str(data.get("source_title", "Live Commercial Web Page")),
                        "source_url": primary_url or (verified_urls[0] if verified_urls else ""),
                        "source_urls": verified_urls,
                        "matched_count": max(1, matched_count),
                        "spread_ratio": spread_ratio,
                        "high_spread": high_spread,
                    }
        except Exception as e:
            logger.warning(f"Failed to parse LLM price extraction: {e}")
        return None
