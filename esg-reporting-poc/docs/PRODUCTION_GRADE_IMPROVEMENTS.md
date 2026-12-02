# Production-grade improvements: report numbers and validation (Tahap 2)

> **Status:** notes, not implemented. Written 2026-12 after the review of the "Scope 1+2+3 total" flags.
> **Tahap 1 (done, commit after 23fb351):** validator accepts the executive-summary `marker` paragraph, VAL-NUM-08 only checks
> current-year all-scope total claims, VAL-NUM-07 removed, review notes name the flagged figure, provenance date and action
> timelines come from the run instead of the model.

## Why a Tahap 2

Tahap 1 makes the regex validator smarter, but the design is still "the model writes numbers, the validator guesses what each
number means". Every new phrasing can produce a new false positive (a correct section marked "Needs review") or a false
negative (a wrong number that the patterns do not recognise). For an audit-grade report the model should not write figures at all.

## What already exists (do not rebuild)

| Proposal item | Already in the pipeline |
|---|---|
| Canonical metric registry | `derived_metrics` (`lambda/_shared/report_metrics.py`, built in `athena_query`): totals market and location based, Scope 1+2, shares, every YoY (incl. `yoy_pct.scope1_plus_scope2_market_tco2e`), prior-year values, sector and facility totals, `field_guide`. |
| Zero-arithmetic rule | NUMBER RULES block in `section_gen` (`_data_rules_block`): copy numbers from DATA INPUT, never calculate. |
| Deterministic KPI cards and scorecard | Executive-summary KPI cards from `headline_kpis()`, ESG scorecard from `_scorecard_table()` with fixed thresholds. |
| Span-targeted repair | `section_patch.find_fragments` + `PATCH_SYSTEM`: the repair model rewrites only the flagged fragments, by JSON path. |
| Display format separate from validation | `display_numbers.py` formats after validation; the JSON in S3 keeps raw values. |

## Tahap 2 design: metric tokens instead of numbers

1. **Registry with ids.** Turn `derived_metrics` (plus `ghg_summary`, `hr_metrics`) into a flat registry:
   `{"id": "total_tco2e", "value": 22024812.812, "unit": "tCO2e", "basis": "market", "boundary": "parent bank",
   "scope": "1+2+3(cat15)", "year": 2024, "label_en": "...", "label_id": "..."}`. One id per figure the sections may show,
   including prior year (`prior.total_tco2e`) and YoY (`yoy.total_tco2e`).
2. **Model writes tokens.** Prompts change from "copy numbers" to "write `{{m:total_tco2e}}` where the figure goes". KPI cards
   and key_metrics carry `metric_id` only. Advisory text (targets, proposals) may still write new numbers, but only in the
   advisory fields, marked as proposals.
3. **Code renders.** `assembly_doc` (and `exec_deck`) replaces each token with the registry value in the display format of the
   report language. Unknown ids are rendered as "not yet captured" and reported.
4. **Validation becomes structural.** Instead of matching every number:
   - every token id exists in the registry (exact, no tolerance needed);
   - no bare emission, percentage or currency figure outside tokens in factual fields (one simple rule);
   - the sentence around a token matches its meaning where it matters (e.g. a token with `basis=location` next to the word
     "market-based" is a warning). This is a small lookup, not a semantic model.
5. **Repair simplifies.** A failing fragment is re-asked with the list of allowed ids; there is nothing numeric to "correct".
6. **Tables.** Data tables that the model writes today become either code-built tables (like the OJK table) or rows of tokens.

## Other production items

- **Provenance per figure.** The registry entry carries the Athena query execution id and `data_as_of`, so the report can list
  where each figure came from (audit trail), and the DOCX can show it in an appendix.
- **Timeline rules.** Today: the model gets the report date and the validator notes past quarters (VAL-TIM-01). Production:
  action timelines as structured `{"quarter_offset": 2}` rendered by code relative to the report date.
- **Remove legacy number patterns.** Once tokens are in place, VAL-NUM-01/04/05/08/10 can be retired; keep VAL-PRH (language)
  and VAL-STR (structure).
- **Regression set.** Keep a folder of real section JSONs (anonymised) with the expected validation outcome; run it in CI
  before every validator or prompt change. Today the validator has no unit tests (`tests/test_validation.py` is empty).

## Not recommended

- **Bedrock Guardrails Automated Reasoning** for figures: it checks answers against logical policy rules derived from
  documents, not values against a metric registry.
- **An LLM as second-stage verifier** of numbers: adds cost and latency, and is itself non-deterministic.

## Impact and order of work

| Step | Touches | Risk |
|---|---|---|
| Registry with ids (additive, next to `derived_metrics`) | `report_metrics.py`, `athena_query` | Low |
| Token rendering in assembly and deck (supports tokens and plain numbers side by side) | `assembly_doc`, `exec_deck`, `display_numbers` | Low |
| Prompts per template switch to tokens, one framework at a time | `prompts/`, `templates/`, `section_gen` | Medium: output quality must be re-checked per framework |
| Token validation, then retire the number regexes | `validation`, `agentcore/orchestrator/rules.py`, `section_patch` | Medium |
| Regression set + CI | `tests/` | Low |

Acceptance: a multi-framework report in EN and ID with zero "Needs review" caused by figures, every figure traceable to a
registry id, and the same figures in DOCX, PPTX and the web UI.
