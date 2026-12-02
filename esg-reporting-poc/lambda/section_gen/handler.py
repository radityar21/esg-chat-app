"""
=============================================================================
Lambda #3: SectionGenFn
=============================================================================
Spec Reference: §5.4, §6, REQ-PROMPT-12 to REQ-PROMPT-17, REQ-KB-06 to REQ-KB-09

Purpose:
    Generates a single report section using Bedrock Claude 3.5 Sonnet.
    Composes prompt from: base_prompt + framework_overlay + section_template
    with DATA INPUT from Athena and RAG CONTEXT from Knowledge Base.

Input:
    {
        "section_id": "scope1",
        "framework": "GRI_305",
        "reporting_year": 2024,
        "metrics_json": {...},
        "kb_id": "XXXXXXXX",
        "execution_id": "arn:aws:states:..."
    }

Output:
    {
        "section_id": "GRI_305_S1_2024",
        "content_json": {...},
        "model_id": "anthropic.claude-3-5-sonnet-20241022-v2:0",
        "token_usage": {"input": 3200, "output": 2100}
    }

Deployment:
    Runtime: Python 3.11, Memory: 1024 MB, Timeout: 180s
    Role: ESG-SectionGen-ExecutionRole

Raises:
    UnresolvedPlaceholderError: If {placeholder} strings remain after resolution.
    JSONDecodeError: If LLM response is not valid JSON.
=============================================================================
"""

from __future__ import annotations

import json
import re
import hashlib
import logging
from datetime import datetime, timezone
from typing import Any

import os
import time

import boto3
from botocore.config import Config as BotoConfig

# Shared modules are packaged next to this file (see scripts/package_lambdas.sh).
# If an older deployment package lacks them, fall back to the previous behaviour.
try:
    from model_routing import MODELS as _MODELS, resolve as _resolve_model, task_for_section as _task_for_section
    from model_routing import response_text as _response_text, thinking_fields as _thinking_fields
    from pii_guard import mask_payload as _mask_payload
    from usage_meter import record as _record_usage
    import report_catalog as _catalog
except ImportError:  # pragma: no cover
    _MODELS = None
    _response_text = None
    _thinking_fields = None
    _resolve_model = None
    _task_for_section = None
    _mask_payload = None
    _record_usage = None
    _catalog = None

try:
    from data_boundary import assert_llm_data_boundary as _assert_llm_data_boundary
except ImportError:  # pragma: no cover - the deployment package must include the shared guard
    _assert_llm_data_boundary = None

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# =============================================================================
# CONFIGURATION
# =============================================================================

ACCOUNT_ID: str = "061039769766"
KB_BUCKET: str = f"esg-kb-documents-{ACCOUNT_ID}"
SECTION_OUTPUT_BUCKET: str = f"esg-output-reports-{ACCOUNT_ID}"
MODEL_ID: str = os.environ.get("SONNET_MODEL_ID", "us.anthropic.claude-sonnet-5-5")
BEDROCK_REGION: str = "us-east-1"
MAX_TOKENS: int = 12000
TEMPERATURE: float = 0.0
MIN_RELEVANCE_SCORE: float = 0.40

# REQ-PROMPT-13: Framework → overlay filename (one per invocation)
OVERLAY_MAP: dict[str, str | None] = {
    "GRI_305": "overlay_gri305.txt",
    "IFRS_S2": "overlay_ifrs_s2.txt",
    "CSRD_ESRS_E1": "overlay_esrs_e1.txt",  # Fixed: was overlay_csrd_e1.txt
    "OJK_PSPK": "overlay_ojk_pspk.txt",
    "NONE": None,
}

# REQ-TMPL-11: Template file naming convention. The file names are those in the repository's templates/ folder
# (uploaded to prompts/templates/). They come from _shared/report_catalog.py; this literal is the fallback for packages
# without the shared modules and is kept identical by tests/test_report_catalog.py.
TEMPLATE_MAP: dict[str, str] = {
    "scope1": "templates/section_scope1.txt",
    "scope2": "templates/section_scope2.txt",
    "scope3_pcaf": "templates/section_scope3_pcaf.txt",
    "intensity": "templates/section_intensity.txt",
    "social": "templates/section_social.txt",
    "reduction": "templates/section_reduction.txt",
    "governance": "templates/section_governance.txt",
    "targets": "templates/section_targets.txt",
    "summary": "templates/section_summary.txt",
    "double_materiality": "templates/section_double_materiality.txt",
    # Unified (multi-framework) templates
    "scope1_unified": "templates/section_unified_scope1.txt",
    "scope2_unified": "templates/section_unified_scope2.txt",
    "scope3_pcaf_unified": "templates/section_unified_scope3_pcaf.txt",
    "intensity_unified": "templates/section_unified_intensity.txt",
    "reduction_unified": "templates/section_unified_reduction.txt",
    "social_unified": "templates/section_unified_social.txt",
    "governance_unified": "templates/section_unified_governance.txt",
    "targets_unified": "templates/section_unified_targets.txt",
    "scenario_unified": "templates/section_unified_scenario.txt",
}

# REQ-KB-07: RAG queries per section (exact spec wording)
RAG_QUERIES: dict[str, str | None] = {
    "scope1": "GRI 305-1 disclosure requirements direct emissions consolidation approach",
    "scope2": "GHG Protocol Scope 2 Guidance dual reporting location-based market-based contractual instruments",
    "scope3_pcaf": "PCAF Global Standard financed emissions attribution factor data quality score methodology",
    "intensity": "GRI 305-4 GHG emissions intensity ratio denominator definition",
    "social": "GRI 2-7 401-1 404-1 405-1 406-1 workforce employment training diversity non-discrimination disclosure requirements",
    "reduction": "GRI 305-5 reduction GHG emissions initiatives targets base year methodology",
    "governance": "IFRS S2 governance climate oversight board management responsibilities",
    "targets": "IFRS S2 strategy scenario analysis transition plan 1.5 degrees",
    "summary": None,  # REQ-PROMPT-15: No RAG for executive summary
    # Unified (multi-framework) — NO framework filter, query all
    "scope1_unified": "direct GHG emissions Scope 1 disclosure requirements GRI IFRS ESRS OJK methodology consolidation",
    "scope2_unified": "energy indirect Scope 2 emissions dual reporting location market based GRI IFRS ESRS",
    "scope3_pcaf_unified": "financed emissions Scope 3 PCAF attribution data quality GRI IFRS ESRS OJK",
    "intensity_unified": "emissions intensity ratio per revenue per employee GRI IFRS ESRS OJK",
    "reduction_unified": "GHG emission reduction initiatives targets transition plan GRI IFRS ESRS OJK",
    "social_unified": "workforce employment training diversity human capital GRI ESRS OJK social",
    "governance_unified": "climate governance board oversight ESG committee remuneration IFRS ESRS OJK",
    "targets_unified": "climate targets net zero SBTi transition plan scenario IFRS ESRS OJK",
    "scenario_unified": "climate scenario analysis 1.5 degrees 2 degrees physical transition risk resilience IFRS S2 ESRS E1 OJK PSPK",
}

# Benchmark RAG queries — pulls peer comparison data from benchmark KB docs
RAG_QUERIES_BENCHMARK: dict[str, str | None] = {
    "scope1": "GHG Scope 1 emissions benchmark Indonesian banking best practice reduction initiatives",
    "scope2": "Scope 2 energy electricity renewable energy benchmark banking Indonesia DBS RE100",
    "scope3_pcaf": "PCAF financed emissions data quality score benchmark banking peer SBTi NZBA",
    "intensity": "emissions intensity ratio benchmark financial institution per revenue per employee banking",
    "social": "training hours gender diversity turnover benchmark Indonesian banking BCA DBS OCBC BRI peer comparison",
    "reduction": "GHG emissions reduction initiatives best practice banking Indonesia RE100 green building EV fleet solar",
    "governance": "ESG governance structure board committee anti-corruption benchmark banking Indonesia BRI BCA DBS",
    "targets": "net zero target climate strategy SBTi benchmark banking NZBA reduction initiatives",
    "summary": None,
    # Unified (multi-framework) benchmark queries
    "scope1_unified": "GHG Scope 1 emissions benchmark Indonesian banking best practice reduction",
    "scope2_unified": "Scope 2 energy renewable benchmark banking Indonesia DBS RE100 green building",
    "scope3_pcaf_unified": "PCAF financed emissions benchmark banking SBTi NZBA data quality peer",
    "intensity_unified": "emissions intensity benchmark financial institution per revenue banking",
    "reduction_unified": "GHG reduction initiatives benchmark banking RE100 green building EV solar",
    "social_unified": "training hours gender diversity turnover benchmark Indonesian banking peer",
    "governance_unified": "ESG governance structure board committee benchmark banking BRI BCA DBS",
    "targets_unified": "net zero SBTi climate target benchmark banking NZBA transition",
    "scenario_unified": "climate scenario analysis stress test benchmark banking Indonesia NGFS",
    "double_materiality": "climate risk assessment double materiality physical risk transition risk financial impact banking Indonesia",
}

# Hybrid RAG: framework-specific queries (aggressive lookup)
# Key: (section_id, framework) → query text optimized for that framework's KB docs
RAG_QUERIES_BY_FRAMEWORK: dict[tuple[str, str], str] = {
    # GRI 305 (primary — most KB docs are GRI-tagged)
    ("scope1", "GRI_305"): "GRI 305-1 disclosure requirements direct emissions consolidation approach",
    ("scope2", "GRI_305"): "GHG Protocol Scope 2 Guidance dual reporting location-based market-based",
    ("scope3_pcaf", "GRI_305"): "PCAF Global Standard financed emissions attribution factor data quality",
    ("intensity", "GRI_305"): "GRI 305-4 GHG emissions intensity ratio denominator definition",
    ("reduction", "GRI_305"): "GRI 305-5 reduction GHG emissions initiatives targets base year",
    ("social", "GRI_305"): "GRI 2-7 401-1 404-1 405-1 406-1 workforce employment training diversity",
    # IFRS S2
    ("scope1", "IFRS_S2"): "IFRS S2 Scope 1 direct GHG emissions climate-related disclosures metrics",
    ("scope3_pcaf", "IFRS_S2"): "IFRS S2 financed emissions Scope 3 category 15 climate metrics",
    ("governance", "IFRS_S2"): "IFRS S2 governance climate oversight board management responsibilities paragraph 5-7",
    ("targets", "IFRS_S2"): "IFRS S2 climate targets transition plan scenario analysis 1.5 degrees paragraph 33-37",
    # CSRD ESRS E1
    ("scope1", "CSRD_ESRS_E1"): "ESRS E1-6 gross Scope 1 GHG emissions disclosure requirements",
    ("scope3_pcaf", "CSRD_ESRS_E1"): "ESRS E1-6 Scope 3 financed emissions total GHG indirect",
    # OJK PSPK
    ("scope1", "OJK_PSPK"): "OJK PSPK emisi gas rumah kaca langsung Scope 1 pelaporan keberlanjutan",
    ("scope3_pcaf", "OJK_PSPK"): "OJK PSPK emisi pembiayaan PCAF Scope 3 kategori 15",
    ("intensity", "OJK_PSPK"): "OJK PSPK intensitas emisi GRK per pendapatan lembaga jasa keuangan",
}

# REQ-PROMPT-15: RAG token caps per section
RAG_TOKEN_CAP: dict[str, int] = {
    # Legacy (single-framework)
    "scope1": 500,
    "scope2": 500,
    "scope3_pcaf": 700,
    "intensity": 400,
    "social": 500,
    "reduction": 600,
    "governance": 600,
    "targets": 700,
    "summary": 0,
    # Unified (multi-framework) — higher caps
    "scope1_unified": 1500,
    "scope2_unified": 1200,
    "scope3_pcaf_unified": 2000,
    "intensity_unified": 1000,
    "reduction_unified": 1500,
    "social_unified": 1200,
    "governance_unified": 1500,
    "targets_unified": 1500,
    "scenario_unified": 1500,
    "double_materiality": 1500,
}

BENCHMARK_TOKEN_CAP: dict[str, int] = {
    "scope1": 500,
    "scope2": 500,
    "scope3_pcaf": 700,
    "intensity": 400,
    "social": 500,
    "reduction": 600,
    "governance": 600,
    "targets": 700,
    "summary": 0,
    "scope1_unified": 2000,
    "scope2_unified": 1500,
    "scope3_pcaf_unified": 2500,
    "intensity_unified": 1500,
    "reduction_unified": 2000,
    "social_unified": 2000,
    "governance_unified": 2000,
    "targets_unified": 2000,
    "scenario_unified": 1500,
    "double_materiality": 2000,
}

s3_client = boto3.client("s3")
bedrock_client = boto3.client("bedrock-runtime", region_name=BEDROCK_REGION, config=BotoConfig(read_timeout=300, connect_timeout=10, retries={"max_attempts": 2}))
bedrock_agent_client = boto3.client("bedrock-agent-runtime", region_name=BEDROCK_REGION)

# =============================================================================
# FRAMEWORK FILTER MAPPING (REQ-KB-06)
# Some sections reference multiple frameworks in KB
# =============================================================================

# Sections that need cross-framework RAG retrieval
CROSS_FRAMEWORK_FILTERS: dict[str, list[str]] = {
    "scope3_pcaf": ["GRI_305", "PCAF"],
    "targets": ["IFRS_S2", "TCFD"],
    "governance": ["IFRS_S2", "TCFD"],
}


# =============================================================================
# TEMPLATE KEY RESOLUTION
# =============================================================================

def _resolve_template_key(section_id: str) -> str:
    """Resolve full section_id (e.g. 'GRI_305_SCOPE1_2024') to TEMPLATE_MAP key (e.g. 'scope1').

    Handles both short keys (already in TEMPLATE_MAP) and full section IDs from Step Functions.

    Args:
        section_id: Full section ID or short template key.

    Returns:
        Valid TEMPLATE_MAP key.

    Raises:
        ValueError: If section_id cannot be resolved.
    """
    # Direct match — already a valid key
    if section_id in TEMPLATE_MAP:
        return section_id

    # Pattern-based extraction from full section_id
    sid = section_id.lower()
    if "scope1" in sid or "_s1_" in sid:
        return "scope1"
    if "scope2" in sid or "_s2_" in sid:
        return "scope2"
    if "pcaf" in sid or "scope3" in sid or "_s3_" in sid:
        return "scope3_pcaf"
    if "intensity" in sid:
        return "intensity"
    if "social" in sid:
        return "social"
    if "reduction" in sid or "305-5" in sid or "reduce" in sid:
        return "reduction"
    if "summary" in sid:
        return "summary"
    if "gov" in sid:
        return "governance"
    if "target" in sid:
        return "targets"
    if "materiality" in sid or "double_material" in sid:
        return "double_materiality"
    if "scenario" in sid:
        return "scenario_unified"

    raise ValueError(
        f"No template for section_id '{section_id}'. "
        f"Valid: {list(TEMPLATE_MAP.keys())}"
    )


def _build_kb_filter(section_id: str, framework: str) -> dict[str, Any]:
    """Build metadata filter for KB retrieval.

    Args:
        section_id: Section being generated.
        framework: Primary framework.

    Returns:
        Filter dict for Bedrock KB retrievalConfiguration.
    """
    # Check if section needs cross-framework retrieval
    additional_frameworks = CROSS_FRAMEWORK_FILTERS.get(section_id)

    if additional_frameworks:
        # Combine primary framework + additional
        all_frameworks = list(set([framework] + additional_frameworks))
        return {
            "orAll": [
                {"equals": {"key": "framework", "value": fw}}
                for fw in all_frameworks
            ]
        }
    else:
        # Single framework filter
        return {"equals": {"key": "framework", "value": framework}}


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Generate a single report section via Bedrock.

    Args:
        event: Input with section_id, framework, reporting_year, metrics_json, kb_id.
        context: Lambda context.

    Returns:
        Dict with section_id, content_json, model_id, token_usage.

    Raises:
        ValueError: If section_id not found in TEMPLATE_MAP.
        RuntimeError: If placeholder resolution fails or LLM returns invalid JSON.
    """
    logger.info(f"SectionGenFn invoked: section={event.get('section_id')}, framework={event.get('framework')}")

    section_id: str = event["section_id"]
    framework: str = event["framework"]
    reporting_year: int = event["reporting_year"]
    metrics_json: dict = event["metrics_json"]
    kb_id: str | None = event.get("kb_id")
    execution_id: str = event.get("execution_id", "local-test")
    correction: dict | None = event.get("correction")  # set by the AgentCore self-correction loop
    # language: from the Step Functions item (template_config) or directly (self-correction loop). Default English.
    language: str = str(event.get("language") or (event.get("template_config") or {}).get("language") or "en").lower()
    if language not in ("en", "id"):
        language = "en"

    # LLM data boundary (fail closed): only the aggregated zone may reach the model
    if _assert_llm_data_boundary is None:
        raise RuntimeError("LLM data-boundary guard is not packaged")
    _assert_llm_data_boundary(str(metrics_json.get("source_database") or event.get("source_database") or "esg_aggregated"), metrics_json)

    # Defence in depth: nothing that looks like personal data may reach the model (UU PDP).
    pii_report: dict = {}
    if _mask_payload and os.environ.get("PII_MASKING", "on").lower() != "off":
        metrics_json, pii_report = _mask_payload(metrics_json)
        if pii_report:
            logger.warning(f"PII guard masked fields before generation: {json.dumps(pii_report)}")

    # Targeted repair (AgentCore loop): change only the flagged fragments, or scrub them without a model
    if correction and correction.get("mode") in ("patch", "scrub") and correction.get("content_s3_key"):
        done = _repair_in_place(section_id, framework, reporting_year, execution_id, metrics_json, correction, language)
        if done is not None:
            return done
        logger.info("Targeted repair found nothing to change: falling back to a full regeneration")

    # =========================================================================
    # STEP 1: Load prompts from S3
    # =========================================================================
    base_prompt = _load_prompt_from_s3("base_prompt.txt")

    # REQ-PROMPT-13: One overlay per invocation
    overlay_file = OVERLAY_MAP.get(framework)
    overlay_prompt = _load_prompt_from_s3(overlay_file) if overlay_file else ""

    # REQ-TMPL-11: Template file naming
    template_key = _resolve_template_key(section_id)
    logger.info(f"Resolved section_id '{section_id}' -> template_key '{template_key}'")
    template_path = (f"templates/{_catalog.template_file(template_key)}" if _catalog and template_key in _catalog.SECTIONS
                     else TEMPLATE_MAP.get(template_key))
    if not template_path:
        raise ValueError(f"No template for template_key '{template_key}'. Valid: {list(TEMPLATE_MAP.keys())}")
    section_template = _load_prompt_from_s3(template_path)
    section_template = section_template.replace("{reporting_year}", str(reporting_year))
    section_template = section_template.replace("{section_id}", section_id)

    # =========================================================================
    # STEP 2: Query Knowledge Base (REQ-KB-06, REQ-KB-07, REQ-KB-08, REQ-KB-09)
    # =========================================================================
    rag_context: str = ""
    rag_metadata: dict[str, Any] = {}
    rag_query = RAG_QUERIES.get(template_key)
    benchmark_query = RAG_QUERIES_BENCHMARK.get(template_key)

    # Unified sections: don't filter by framework (covers all)
    use_framework_filter = not template_key.endswith("_unified")

    if rag_query and kb_id:
        try:
            rag_context, rag_metadata = _query_knowledge_base(
                kb_id=kb_id,
                query=rag_query,
                framework=framework,
                section_id=template_key,
                max_tokens=RAG_TOKEN_CAP.get(template_key, 500),
                skip_framework_filter=not use_framework_filter,
            )
        except Exception as e:
            logger.warning(f"KB query failed (non-blocking): {str(e)}")
            rag_context = "RAG context unavailable for this section."
            rag_metadata = {"error": str(e), "results_count": 0, "results_used": 0}
    else:
        rag_metadata = {"results_count": 0, "results_used": 0, "skipped_reason": "no_rag_for_section"}

    # Benchmark RAG query (separate, no framework filter — uses BENCHMARK tag)
    benchmark_context: str = ""
    if benchmark_query and kb_id:
        try:
            benchmark_context, benchmark_meta = _query_knowledge_base_benchmark(
                kb_id=kb_id,
                query=benchmark_query,
                max_tokens=BENCHMARK_TOKEN_CAP.get(template_key, 500),
            )
            rag_metadata["benchmark_results_count"] = benchmark_meta.get("results_count", 0)
            rag_metadata["benchmark_results_used"] = benchmark_meta.get("results_used", 0)
        except Exception as e:
            logger.warning(f"Benchmark KB query failed (non-blocking): {str(e)}")
            benchmark_context = ""

    # Merge framework RAG + benchmark RAG
    if benchmark_context:
        rag_context = rag_context + "\n\n---\n\n## PEER BENCHMARKS (Indonesian Banking Sector)\n" + benchmark_context

    # REQ-KB-09: Log retrieval metadata
    logger.info(f"RAG retrieval: {json.dumps(rag_metadata)}")

    # =========================================================================
    # STEP 3: Compose prompt (REQ-PROMPT-12 composition order)
    # =========================================================================
    # [1] SYSTEM MESSAGE = base + "\n---\n" + overlay
    system_message: str = base_prompt
    if overlay_prompt:
        system_message += "\n\n---\n\n" + overlay_prompt

    # [2] USER MESSAGE = DATA INPUT + RAG CONTEXT + SECTION TEMPLATE
    user_message: str = f"""## DATA INPUT
{json.dumps(metrics_json, indent=2)}

## RAG CONTEXT
{rag_context if rag_context else "No RAG context available for this section."}

## SECTION TEMPLATE
{section_template}

## ADDITIONAL INSTRUCTIONS
{_load_insight_instructions(template_key)}
{_summary_contract_block(template_key)}
{_data_rules_block(metrics_json)}
{_build_correction_block(correction)}
{_language_block(language)}
{_dates_block(metrics_json)}
Generate the section for reporting_year={reporting_year}, framework={framework}, section_id={section_id}.
Return ONLY valid JSON per the output contract.
"""

    # =========================================================================
    # REQ-TMPL-05: Placeholder Resolution Enforcement
    # Verify zero {placeholder} strings remain
    # =========================================================================
    unresolved = re.findall(r"\{[a-z_]+\}", user_message)
    # Filter out JSON braces (only flag template-style placeholders)
    template_placeholders = [p for p in unresolved if p not in ("{", "}") and "_" in p]
    if template_placeholders:
        logger.warning(f"REQ-TMPL-05: Unresolved placeholders detected (non-blocking for POC): {template_placeholders[:5]}")
        # In production: raise RuntimeError(f"UnresolvedPlaceholderError: {template_placeholders}")

    # =========================================================================
    # STEP 4: Invoke Bedrock
    # =========================================================================
    model_id = MODEL_ID
    routed_task = "section_complex"
    if _resolve_model and _task_for_section:
        routed_task = "corrector" if correction else _task_for_section(template_key)
        _alias, model_id = _resolve_model(routed_task)
        # The adaptive self-correction loop may pick the model explicitly (cheap for format fixes, strong for numeric ones)
        _forced = (correction or {}).get("model")
        if _forced and _MODELS and _forced in _MODELS:
            model_id = _MODELS[_forced]["id"]
    logger.info(f"Invoking model: {model_id} (task={routed_task}, correction={bool(correction)})")

    _t0 = time.time()
    response_body = _invoke(model_id, system_message, user_message, MAX_TOKENS)
    generated_text: str = _text_of(response_body)
    stop_reason: str = str(response_body.get("stop_reason") or "")
    input_tokens: int = response_body["usage"]["input_tokens"]
    output_tokens: int = response_body["usage"]["output_tokens"]
    if _record_usage:
        try:
            _record_usage(routed_task, model_id, input_tokens, output_tokens, execution_id=execution_id,
                          section_id=section_id, source="section_gen", latency_ms=int((time.time() - _t0) * 1000))
        except Exception as exc:  # metering must never break generation
            logger.warning(f"usage metering failed: {exc}")

    # =========================================================================
    # STEP 5: Parse response as JSON
    # =========================================================================
    try:
        content_json = _extract_json(generated_text)
    except json.JSONDecodeError as e:
        truncated = stop_reason == "max_tokens"
        logger.error(f"JSON parse failed (stop_reason={stop_reason}, output_tokens={output_tokens}): {str(e)}")
        return {
            "error": "LLM response was cut off at the output limit" if truncated else "LLM response is not valid JSON",
            "stop_reason": stop_reason,
            "truncated": truncated,
            "raw_response": generated_text[:500],
            "section_id": section_id,
            "model_id": model_id,
            "token_usage": {"input": input_tokens, "output": output_tokens},
        }

    # =========================================================================
    # REQ-TMPL-07: Section Metadata
    # =========================================================================
    content_json["metadata"] = {
        "section_id": f"{framework}_{section_id.upper()}_{reporting_year}",
        "framework": framework,
        "reporting_year": reporting_year,
        "model_id": model_id,
        "routing_task": routed_task,
        "correction_attempt": (correction or {}).get("attempt", 0),
        "language": language,
        "pii_masked_fields": pii_report,
        "prompt_version": "1.0.0",
        "generation_timestamp": datetime.now(timezone.utc).isoformat(),
        "data_input_hash": hashlib.sha256(json.dumps(metrics_json).encode()).hexdigest()[:16],
        "rag_context_hash": hashlib.sha256(rag_context.encode()).hexdigest()[:16],
        "execution_id": execution_id,
    }

    # =========================================================================
    # Write content_json to S3 (avoid Step Functions 256KB payload limit)
    # =========================================================================
    full_section_id = f"{framework}_{section_id.upper()}_{reporting_year}"
    execution_id_short = execution_id.split(":")[-1] if ":" in execution_id else execution_id
    s3_key = f"sections/{execution_id_short}/{full_section_id}.json"

    try:
        s3_client.put_object(
            Bucket=SECTION_OUTPUT_BUCKET,
            Key=s3_key,
            Body=json.dumps(content_json, ensure_ascii=False),
            ContentType="application/json",
        )
        logger.info(f"Section JSON written to s3://{SECTION_OUTPUT_BUCKET}/{s3_key}")
    except Exception as e:
        logger.error(f"Failed to write section to S3: {str(e)}")
        # Fallback: return inline (may hit payload limit for large sections)
        return {
            "section_id": full_section_id,
            "content_json": content_json,
            "model_id": model_id,
            "token_usage": {"input": input_tokens, "output": output_tokens},
            "rag_metadata": rag_metadata,
        }

    return {
        "section_id": full_section_id,
        "content_s3_key": s3_key,
        "content_s3_bucket": SECTION_OUTPUT_BUCKET,
        "model_id": model_id,
        "token_usage": {"input": input_tokens, "output": output_tokens},
        "rag_metadata": rag_metadata,
    }


# =============================================================================
# KNOWLEDGE BASE RETRIEVAL (REQ-KB-06, REQ-KB-08, REQ-KB-09)
# =============================================================================

PATCH_SYSTEM = ("You correct fragments of an ESG report section that failed automated validation. Each fragment is JSON with a path and "
                "a value (a string, or a small record such as a KPI card). Return ONLY a JSON object {\"fragments\": [{\"path\": [...], "
                "\"value\": ...}]} with the same paths and corrected values of the same type. Keep the tone and length of each "
                "fragment and write it in the REPORT LANGUAGE given below: if a fragment mixes languages, rewrite it fully in that "
                "language. Use ONLY numbers that appear in DATA INPUT, copied exactly; never calculate. If a figure is not in DATA INPUT, "
                "remove it from the sentence or say it is not yet captured. A negative year-over-year value is a decrease, a positive one an "
                "increase. Third person only, no marketing language, no estimating words (approximately, roughly).")


def _repair_in_place(section_id: str, framework: str, reporting_year: int, execution_id: str, metrics: dict,
                     correction: dict, language: str) -> dict | None:
    """Patch (model rewrites only the flagged fragments) or scrub (no model). None when there is nothing to change."""
    try:
        from section_patch import apply_fragments, find_fragments, scrub
    except ImportError:  # pragma: no cover
        return None
    bucket = correction.get("content_s3_bucket") or SECTION_OUTPUT_BUCKET
    try:
        content = json.loads(s3_client.get_object(Bucket=bucket, Key=correction["content_s3_key"])["Body"].read())
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"targeted repair: cannot read the current section ({exc})")
        return None
    values = correction.get("offending_values") or []
    rules = correction.get("rules") or []
    usage = {"input": 0, "output": 0}
    model_id = "none"

    if correction["mode"] == "scrub":
        new, changes = scrub(content, values, rules, language)
        if not changes:  # never fall through to a (paid) full regeneration from the free scrub step
            return {"error": "scrub found nothing to remove", "section_id": section_id, "model_id": "none", "token_usage": usage}
    else:
        frags = find_fragments(content, values, rules, snippets=correction.get("snippets"))
        if not frags:
            return None
        forced = correction.get("model")
        model_id = _MODELS[forced]["id"] if _MODELS and forced in _MODELS else MODEL_ID
        lang_name = "Bahasa Indonesia (formal)" if language == "id" else "English"
        user = (f"## REPORT LANGUAGE\n{lang_name}\n\n## DATA INPUT\n{json.dumps(metrics)}\n\n## WHAT FAILED\n"
                + "\n".join(f"- {i}" for i in (correction.get("instructions") or [])[:10])
                + (f"\n- Figures not traceable to DATA INPUT: {', '.join(str(v) for v in values[:12])}" if values else "")
                + f"\n\n## FRAGMENTS\n{json.dumps(frags, ensure_ascii=False)}\n\nReturn the corrected fragments as JSON.")
        t0 = time.time()
        body = _invoke(model_id, PATCH_SYSTEM, user, 4000)
        usage = {"input": body["usage"]["input_tokens"], "output": body["usage"]["output_tokens"]}
        if _record_usage:
            try:
                _record_usage("corrector", model_id, usage["input"], usage["output"], execution_id=execution_id, section_id=section_id,
                              source="section_patch", latency_ms=int((time.time() - t0) * 1000))
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"usage metering failed: {exc}")
        try:
            out = _extract_json(_text_of(body))
        except json.JSONDecodeError:
            return {"error": "patch response is not valid JSON", "section_id": section_id, "model_id": model_id, "token_usage": usage}
        new, changes = apply_fragments(content, out.get("fragments") or [], [f["path"] for f in frags])
        if not changes:
            return {"error": "patch changed nothing", "section_id": section_id, "model_id": model_id, "token_usage": usage}

    meta = new.setdefault("metadata", {}) if isinstance(new, dict) else {}
    meta.update({"correction_attempt": correction.get("attempt", 0), "repair_mode": correction["mode"],
                 "generation_timestamp": datetime.now(timezone.utc).isoformat()})
    full_section_id = f"{framework}_{section_id.upper()}_{reporting_year}"
    eid = execution_id.split(":")[-1] if ":" in execution_id else execution_id
    key = f"sections/{eid}/{full_section_id}.json"
    s3_client.put_object(Bucket=SECTION_OUTPUT_BUCKET, Key=key, Body=json.dumps(new, ensure_ascii=False), ContentType="application/json")
    logger.info(f"targeted repair ({correction['mode']}) changed {changes} fragment(s) of {full_section_id}")
    return {"section_id": full_section_id, "content_s3_key": key, "content_s3_bucket": SECTION_OUTPUT_BUCKET, "model_id": model_id,
            "token_usage": usage, "repair_mode": correction["mode"], "fragments_changed": changes}


def _invoke(model_id: str, system: str, user: str, max_tokens: int) -> dict:
    """One Messages call. Claude 5.x: up-front thinking off. If the model rejects temperature, retry once without it."""
    body: dict[str, Any] = {"anthropic_version": "bedrock-2023-05-31", "max_tokens": max_tokens, "temperature": TEMPERATURE,
                            "system": system, "messages": [{"role": "user", "content": user}]}
    if _thinking_fields:
        body.update(_thinking_fields(model_id))
    try:
        resp = bedrock_client.invoke_model(modelId=model_id, contentType="application/json", accept="application/json", body=json.dumps(body))
    except Exception as exc:  # noqa: BLE001
        if "temperature" not in str(exc).lower():
            raise
        logger.warning(f"{model_id} rejected temperature, retrying without it")
        body.pop("temperature", None)
        resp = bedrock_client.invoke_model(modelId=model_id, contentType="application/json", accept="application/json", body=json.dumps(body))
    return json.loads(resp["body"].read())


def _text_of(response_body: dict) -> str:
    if _response_text:
        return _response_text(response_body)
    return response_body["content"][0]["text"]


def _data_rules_block(metrics: dict) -> str:
    """Fixed rules for numbers. They apply to every template, so they live here and not in the S3 templates."""
    if not isinstance(metrics, dict) or "derived_metrics" not in metrics:
        return ""
    return ("\n## NUMBER RULES (apply to every field, including key_metrics, kpi_highlights, insight_box, charts and actions)\n"
            "- Copy numbers from DATA INPUT. Never add, subtract, multiply, divide, round to new values or estimate. "
            "If a figure you want is not in DATA INPUT, write that it is not yet captured.\n"
            "- The total of all scopes is derived_metrics.total_tco2e (Scope 1 + Scope 2 market-based + Scope 3 Cat 15 gross). "
            "Scope 3 Cat 15 alone is never the total. Use derived_metrics.total_location_based_tco2e only when labelled location-based.\n"
            "- Year-over-year changes come from derived_metrics.yoy_pct (one value per metric). ghg_summary.yoy_change_pct is the "
            "change of the TOTAL, not of intensity. Use derived_metrics.yoy_direction for the direction word: a negative value is a "
            "decrease, a positive value an increase, also in KPI cards and insight boxes.\n"
            "- Shares and totals beyond the top-10 lists come from derived_metrics.sectors, derived_metrics.facilities and derived_metrics.energy.\n"
            "- avg_pcaf_data_quality is on a scale of 1 (best) to 5 (lowest). Facility data_quality_score is a different 1-4 tier.\n"
            "- field_guide explains each field; follow it.\n"
            "- Keep the whole JSON compact (at most about 12 paragraphs, 4 tables and 4 charts) so it is never cut off.\n")


def _quarter_after(today: "datetime.date") -> tuple[int, int]:
    q = (today.month - 1) // 3 + 1
    return (q + 1, today.year) if q < 4 else (1, today.year + 1)


def _dates_block(metrics: dict) -> str:
    """Today's date for the model: action timelines are relative to the report date, never a past quarter (it used to
    copy 'Q3 2025' from the examples), and the provenance footnote uses the data date instead of an invented one."""
    from datetime import datetime as _dt, timezone as _tz
    today = _dt.now(_tz.utc).date()
    nq, ny = _quarter_after(today)
    as_of = (metrics or {}).get("data_as_of") if isinstance(metrics, dict) else None
    return ("\n## DATES\n"
            f"The report is generated on {today.isoformat()} (Q{(today.month - 1) // 3 + 1} {today.year}). Every timeline in "
            f"priority_actions, top_recommendations and advisory text must be Q{nq} {ny} or later; never a quarter or year that "
            "has already passed. Examples in these instructions show the format only.\n"
            + (f"In the DATA PROVENANCE footnote write 'Validated: {as_of}' (the date the figures were read); do not invent a date.\n"
               if as_of else "In the DATA PROVENANCE footnote leave out the 'Validated' date.\n"))


def _summary_contract_block(template_key: str) -> str:
    """The executive-summary instructions list their own JSON layout; the validator also needs the base-contract keys."""
    if "summary" not in template_key:
        return ""
    return ("\n## REQUIRED KEYS (in addition to the layout above)\n"
            "The JSON MUST also contain \"key_metrics\" (a non-empty list: the headline figures of the summary, each "
            "{\"label\", \"value\", \"unit\", \"source_column\"} with the value copied from DATA INPUT as a number) and \"data_sources_used\" (the DATA INPUT "
            "fields you used). Keep at least one table. A summary without key_metrics fails validation.\n")


def _language_block(language: str) -> str:
    """Language of the narrative. Numbers keep the DATA INPUT format so the numeric validation still matches them."""
    if language != "id":
        return ("\n## LANGUAGE\n"
                "Write EVERYTHING in English: titles, paragraphs, insight headlines and bodies, KPI labels, table headers, "
                "recommendations and footnotes. Do not use Indonesian words (for example naik, turun, sementara, didukung), even "
                "if an example in these instructions mixes languages; examples show the structure only. Write numbers exactly as in "
                "DATA INPUT (a period as the decimal separator, no thousands separators); the document applies the display format.\n")
    return ("\n## LANGUAGE\n"
            "Write every title, paragraph, table header and footnote in formal Bahasa Indonesia (the register used in OJK sustainability reports). "
            "Keep these in English: tCO2e, MWh, PCAF, GHG Protocol, Scope 1/2/3, framework names and paragraph references. "
            "Write numbers EXACTLY as in DATA INPUT: a period as the decimal separator and no thousands separators changes "
            "(for example 12480.5, not 12.480,5); the document applies the Indonesian display format. Insight headlines, KPI "
            "labels and recommendations are in Bahasa Indonesia too; examples in these instructions show the structure only. "
            "Use 'Bank' or 'institusi', never 'kami' (no first person).\n")


def _build_correction_block(correction: dict | None) -> str:
    """Render the corrective instructions produced by the AgentCore validation loop.

    The block lists the exact validation rules that the previous attempt violated, the concrete fix for each,
    and (optionally) the offending snippets, so the model repairs the section instead of re-rolling it.
    """
    if not correction:
        return ""
    lines = [
        "",
        "## CORRECTION REQUIRED (attempt %s)" % correction.get("attempt", 1),
        "A previous version of this section failed automated validation. Regenerate the COMPLETE section and fix every item below.",
        "Do not remove accurate content; only change what is needed to satisfy the rules.",
    ]
    for item in correction.get("instructions", [])[:15]:
        lines.append(f"- {item}")
    allowed = correction.get("allowed_values") or []
    if allowed:
        lines.append("- The ONLY numbers you may write are these values from DATA INPUT (copy them exactly, never derive new ones): "
                     + ", ".join(str(v) for v in allowed[:160]))
    if correction.get("minimal"):
        lines.append("- SAFE MODE: write at most 3 short paragraphs. Put every figure in the tables and key_metrics, and do not repeat figures in the narrative text.")
    offending = correction.get("offending_values") or []
    if offending:
        lines.append("- These numbers could not be traced to DATA INPUT and must be removed or replaced by values that exist in DATA INPUT: "
                     + ", ".join(str(v) for v in offending[:12]))
    lines.append("")
    return "\n".join(lines)


def _query_knowledge_base(
    kb_id: str,
    query: str,
    framework: str,
    section_id: str,
    max_tokens: int,
    skip_framework_filter: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Query Bedrock Knowledge Base with SEMANTIC search and metadata filtering.

    Hybrid strategy:
    1. Check RAG_QUERIES_BY_FRAMEWORK for framework-specific query (aggressive)
    2. If found → use it with framework filter
    3. If not found → use generic query with framework filter
    4. If 0 results above threshold → FALLBACK: retry without framework filter

    For unified templates (skip_framework_filter=True), skip filter entirely on first try.

    Args:
        kb_id: Knowledge Base ID.
        query: Default/generic search query text.
        framework: Framework for metadata filter (e.g., "GRI_305").
        section_id: Section being generated (for cross-framework filter).
        max_tokens: Token cap for retrieved context.
        skip_framework_filter: If True, skip framework filter entirely (for unified templates).

    Returns:
        Tuple of (concatenated context string, retrieval metadata dict).
    """
    # Step 1: Check aggressive framework-specific query
    specific_query = RAG_QUERIES_BY_FRAMEWORK.get((section_id, framework))
    actual_query = specific_query if specific_query else query

    kb_filter = _build_kb_filter(section_id, framework)
    logger.info(f"KB query: '{actual_query[:60]}...' filter: {framework} (specific: {specific_query is not None}, skip_filter: {skip_framework_filter})")

    # Step 2: Build retrieval config
    # For unified templates, skip framework filter entirely
    retrieval_config = {
        "vectorSearchConfiguration": {
            "numberOfResults": 5,
            "overrideSearchType": "SEMANTIC",  # S3 Vectors supports SEMANTIC only
        }
    }
    if not skip_framework_filter:
        retrieval_config["vectorSearchConfiguration"]["filter"] = {
            "equals": {"key": "framework", "value": framework}
        }

    # Primary query
    response = bedrock_agent_client.retrieve(
        knowledgeBaseId=kb_id,
        retrievalQuery={"text": actual_query},
        retrievalConfiguration=retrieval_config
    )

    results = response.get("retrievalResults", [])
    filtered_results = [
        r for r in results
        if r.get("score", 0) >= MIN_RELEVANCE_SCORE
    ]

    # Step 3: FALLBACK — if 0 usable results and we used a filter, retry WITHOUT framework filter
    used_fallback = False
    if len(filtered_results) == 0 and not skip_framework_filter:
        logger.info(f"No results with framework filter '{framework}', retrying without filter")
        response_fallback = bedrock_agent_client.retrieve(
            knowledgeBaseId=kb_id,
            retrievalQuery={"text": actual_query},
            retrievalConfiguration={
                "vectorSearchConfiguration": {
                    "numberOfResults": 5,
                    "overrideSearchType": "SEMANTIC",  # S3 Vectors supports SEMANTIC only
                }
            }
        )
        results = response_fallback.get("retrievalResults", [])
        filtered_results = [
            r for r in results
            if r.get("score", 0) >= MIN_RELEVANCE_SCORE
        ]
        used_fallback = True

    for i, result in enumerate(filtered_results[:3]):
        score = result.get("score", 0)
        content_preview = result.get("content", {}).get("text", "")[:80]
        logger.info(f"KB result [{i}] score: {score:.4f}, preview: {content_preview}")

    # Step 4: Extract passages with token cap
    passages: list[str] = []
    total_chars: int = 0
    char_limit: int = max_tokens * 4
    results_used: int = 0

    for result in filtered_results:
        text = result.get("content", {}).get("text", "")
        if not text:
            continue  # Skip empty chunks
        if total_chars + len(text) > char_limit:
            remaining = char_limit - total_chars
            if remaining > 100:
                passages.append(text[:remaining] + "...")
                total_chars += remaining
                results_used += 1
            break
        passages.append(text)
        total_chars += len(text)
        results_used += 1

    context = "\n\n---\n\n".join(passages)

    metadata: dict[str, Any] = {
        "results_count": len(results),
        "results_above_threshold": len(filtered_results),
        "results_used": results_used,
        "min_score_threshold": MIN_RELEVANCE_SCORE,
        "token_cap": max_tokens,
        "chars_retrieved": total_chars,
        "framework_filter": framework if not skip_framework_filter else "NONE (unified)",
        "query_text": actual_query,
        "used_specific_query": specific_query is not None,
        "used_fallback_no_filter": used_fallback,
        "skip_framework_filter": skip_framework_filter,
    }

    return context, metadata


def _query_knowledge_base_benchmark(
    kb_id: str,
    query: str,
    max_tokens: int,
) -> tuple[str, dict[str, Any]]:
    """Query Bedrock Knowledge Base for benchmark/peer comparison data.

    Uses filter framework=BENCHMARK (no framework-specific filter).
    This retrieves peer banking data for advisory recommendations.

    Args:
        kb_id: Knowledge Base ID.
        query: Search query text (benchmark-focused).
        max_tokens: Token cap for retrieved context.

    Returns:
        Tuple of (concatenated context string, retrieval metadata dict).
    """
    logger.info(f"Benchmark KB query: {query[:80]}...")

    response = bedrock_agent_client.retrieve(
        knowledgeBaseId=kb_id,
        retrievalQuery={"text": query},
        retrievalConfiguration={
            "vectorSearchConfiguration": {
                "numberOfResults": 5,
                "overrideSearchType": "SEMANTIC",  # S3 Vectors supports SEMANTIC only
                "filter": {
                    "equals": {"key": "framework", "value": "BENCHMARK"}
                }
            }
        }
    )

    results = response.get("retrievalResults", [])

    # Lower threshold for benchmark docs (they're structured tables, scores may vary)
    benchmark_min_score = 0.30
    filtered_results = [
        r for r in results
        if r.get("score", 0) >= benchmark_min_score
    ]

    passages: list[str] = []
    total_chars: int = 0
    char_limit: int = max_tokens * 4
    results_used: int = 0

    for result in filtered_results:
        text = result.get("content", {}).get("text", "")
        if not text:
            continue  # Skip empty chunks
        if total_chars + len(text) > char_limit:
            remaining = char_limit - total_chars
            if remaining > 100:
                passages.append(text[:remaining] + "...")
                total_chars += remaining
                results_used += 1
            break
        passages.append(text)
        total_chars += len(text)
        results_used += 1

    context = "\n\n---\n\n".join(passages)

    metadata: dict[str, Any] = {
        "results_count": len(results),
        "results_above_threshold": len(filtered_results),
        "results_used": results_used,
        "min_score_threshold": benchmark_min_score,
        "token_cap": max_tokens,
        "chars_retrieved": total_chars,
        "query_text": query,
    }

    logger.info(f"Benchmark RAG: {results_used} results used, {total_chars} chars")
    return context, metadata


# =============================================================================
# PROMPT LOADING
# =============================================================================

def _load_prompt_from_s3(filename: str) -> str:
    """Load a prompt/template file from S3.

    Args:
        filename: File path relative to prompts/ prefix in KB bucket.

    Returns:
        File content as string.

    Raises:
        RuntimeError: If file cannot be loaded.
    """
    try:
        response = s3_client.get_object(Bucket=KB_BUCKET, Key=f"prompts/{filename}")
        return response["Body"].read().decode("utf-8")
    except Exception as e:
        logger.error(f"Failed to load prompt '{filename}': {str(e)}")
        raise RuntimeError(f"Prompt load failed: {filename}") from e


# Cache insight instructions (loaded once per Lambda cold start)
_insight_instructions_cache: dict[str, str] = {}


def _load_insight_instructions(template_key: str) -> str:
    """Load appropriate insight layer instructions based on section type.

    Executive Summary gets EXEC_SUMMARY_TIER1_INSTRUCTIONS.txt.
    All other sections get INSIGHT_LAYER_INSTRUCTIONS.txt.

    Args:
        template_key: Template key (e.g., "scope1", "summary", "scope1_unified").

    Returns:
        Instruction text string.
    """
    # Determine which instruction file to load
    is_summary = "summary" in template_key
    file_key = "exec_summary" if is_summary else "insight_layer"

    if file_key in _insight_instructions_cache:
        return _insight_instructions_cache[file_key]

    filename = "templates/EXEC_SUMMARY_TIER1_INSTRUCTIONS.txt" if is_summary else "templates/INSIGHT_LAYER_INSTRUCTIONS.txt"

    try:
        content = _load_prompt_from_s3(filename)
        _insight_instructions_cache[file_key] = content
        return content
    except Exception as e:
        logger.warning(f"Insight instructions not available ({filename}): {str(e)}")
        return ""  # Non-blocking — section generates without insight layer if file missing


# =============================================================================
# JSON EXTRACTION
# =============================================================================

def _extract_json(text: str) -> dict[str, Any]:
    """Extract JSON from LLM response (may be wrapped in markdown fences).

    Args:
        text: Raw LLM response text.

    Returns:
        Parsed JSON as dict.

    Raises:
        json.JSONDecodeError: If no valid JSON found.
    """
    # Try direct parse
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Try markdown code block
    json_match = re.search(r"```(?:json)?\s*\n(.*?)\n```", text, re.DOTALL)
    if json_match:
        return json.loads(json_match.group(1))

    # Try first { to last }
    start = text.find("{")
    end = text.rfind("}") + 1
    if start >= 0 and end > start:
        return json.loads(text[start:end])

    raise json.JSONDecodeError("No valid JSON found in response", text, 0)
