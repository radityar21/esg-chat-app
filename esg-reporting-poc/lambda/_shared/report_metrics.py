"""Deterministic report figures derived from the Athena DATA INPUT.

One place computes every total, share and year-over-year change that a report needs, so that:
  * athena_query adds them to DATA INPUT (``derived_metrics``) and the model only copies numbers;
  * the validator accepts exactly these numbers (they are part of source_metrics);
  * assembly_doc renders the headline KPI cards, the OJK table and the PPTX charts from the same values.

Definitions follow the Glue aggregation job (glue_job_aggregation.py):
  total_tco2e                = Scope 1 + Scope 2 market-based + Scope 3 Cat 15 gross   (REQ-ETL-25)
  total_location_based_tco2e = Scope 1 + Scope 2 location-based + Scope 3 Cat 15 gross (REQ-ETL-30, supplementary)
  intensity_tco2e_per_idr_bn = total_tco2e / revenue (IDR billion)
  avg_pcaf_data_quality      = outstanding-weighted PCAF score, scale 1 (best) to 5 (lowest)
"""

from __future__ import annotations

from typing import Any

PCAF_SCALE = "PCAF data quality score, scale 1 (best) to 5 (lowest)"

# Shown to the model next to DATA INPUT. Strings only: the validator ignores text values.
FIELD_GUIDE: dict[str, str] = {
    "derived_metrics.total_tco2e": "Total GHG emissions = Scope 1 + Scope 2 MARKET-based + Scope 3 Category 15 GROSS financed emissions. "
                                   "This is the only figure that may be called the total (Scope 1+2+3).",
    "derived_metrics.total_location_based_tco2e": "Supplementary total using Scope 2 LOCATION-based. Only quote it when it is labelled location-based.",
    "ghg_summary.scope2_market_tco2e": "Scope 2 market-based. This variant is used in every total.",
    "ghg_summary.scope2_location_tco2e": "Scope 2 location-based. Report it next to market-based (dual reporting), never inside the total.",
    "ghg_summary.scope3_cat15_gross_tco2e": "Scope 3 Category 15 (financed emissions) gross. This is Scope 3 only, never the total.",
    "ghg_summary.scope3_cat15_weighted_tco2e": "Scope 3 Category 15 after PCAF confidence weighting. Label it 'confidence-weighted'.",
    "ghg_summary.yoy_change_pct": "Year-over-year change of total_tco2e in percent (same as derived_metrics.yoy_pct.total_tco2e). Not the intensity change.",
    "ghg_summary.vs_base_year_change_pct": "Change of total_tco2e versus the base year, in percent.",
    "ghg_summary.avg_pcaf_data_quality": PCAF_SCALE + ". Never describe it as 'out of 4' or on a 1-4 scale.",
    "scope1_facilities[].data_quality_score": "Facility activity-data quality tier, scale 1 (best) to 4. Not the PCAF score.",
    "derived_metrics.yoy_pct": "Pre-computed year-over-year changes in percent for each metric. Quote the one that matches the metric you describe.",
    "derived_metrics.yoy_direction": "Direction word for each YoY change. A negative value is a decrease (turun), a positive value an increase (naik).",
    "derived_metrics.sectors": "Totals over ALL portfolio sectors (pcaf_sectors lists only the top 10) and cumulative shares of the top sectors.",
    "derived_metrics.facilities": "Totals over ALL Scope 1 facilities (scope1_facilities lists only the top 10).",
    "derived_metrics.energy": "Electricity consumption, REC coverage and the grid emission factors the ETL applied.",
    "derived_metrics.revenue_idr_bn": "Revenue used as the intensity denominator, in IDR billion.",
}


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def pct_change(cur: Any, prior: Any, nd: int = 2) -> float | None:
    c, p = _num(cur), _num(prior)
    if c is None or p is None or p == 0:
        return None
    return round((c - p) / p * 100, nd)


def total_market(s: dict[str, Any] | None) -> float | None:
    s = s or {}
    parts = [_num(s.get("scope1_tco2e")), _num(s.get("scope2_market_tco2e")), _num(s.get("scope3_cat15_gross_tco2e"))]
    return round(sum(parts), 3) if all(p is not None for p in parts) else None


def total_location(s: dict[str, Any] | None) -> float | None:
    s = s or {}
    parts = [_num(s.get("scope1_tco2e")), _num(s.get("scope2_location_tco2e")), _num(s.get("scope3_cat15_gross_tco2e"))]
    return round(sum(parts), 3) if all(p is not None for p in parts) else None


def _s12(s: dict[str, Any] | None) -> float | None:
    s = s or {}
    a, b = _num(s.get("scope1_tco2e")), _num(s.get("scope2_market_tco2e"))
    return round(a + b, 3) if a is not None and b is not None else None


def _revenue(total: float | None, intensity: Any) -> float | None:
    i = _num(intensity)
    return round(total / i, 2) if total is not None and i else None


def _pos(v: float | None) -> float | None:
    """Clamp rounding noise (e.g. -0.0) to 0."""
    return None if v is None else (v if v > 0 else 0.0)


def _share(part: float | None, whole: float | None, nd: int = 2) -> float | None:
    return round(part / whole * 100, nd) if part is not None and whole else None


def build_derived(ghg: dict[str, Any] | None, prior: dict[str, Any] | None, *, sector_totals: dict[str, Any] | None = None,
                  pcaf_sectors: list[dict[str, Any]] | None = None, facility_totals: dict[str, Any] | None = None,
                  scope1_facilities: list[dict[str, Any]] | None = None, energy: dict[str, Any] | None = None,
                  grid_factors: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Every figure a section may need beyond the raw rows. Pure function (unit-testable, no AWS)."""
    ghg, prior = ghg or {}, prior or {}
    tot, ptot = total_market(ghg), total_market(prior)
    out: dict[str, Any] = {
        "total_tco2e": tot,
        "total_location_based_tco2e": total_location(ghg),
        "scope1_plus_scope2_market_tco2e": _s12(ghg),
        "prior_year": {"total_tco2e": ptot, "total_location_based_tco2e": total_location(prior),
                       "scope1_plus_scope2_market_tco2e": _s12(prior),
                       "revenue_idr_bn": _revenue(ptot, prior.get("intensity_tco2e_per_idr_bn"))},
        "revenue_idr_bn": _revenue(tot, ghg.get("intensity_tco2e_per_idr_bn")),
        "scope3_share_of_total_pct": _share(_num(ghg.get("scope3_cat15_gross_tco2e")), tot),
        "scope1_plus_scope2_share_of_total_pct": _share(_s12(ghg), tot),
        "pcaf_data_quality": {"score": _num(ghg.get("avg_pcaf_data_quality")), "scale_min": 1, "scale_max": 5, "best": 1,
                              "label": PCAF_SCALE},
        "yoy_pct": {
            # the ETL value is the single source of truth for the total YoY (computed there before rounding)
            "total_tco2e": _num(ghg.get("yoy_change_pct")) if _num(ghg.get("yoy_change_pct")) is not None else pct_change(tot, ptot),
            "total_location_based_tco2e": pct_change(total_location(ghg), total_location(prior)),
            "scope1_tco2e": pct_change(ghg.get("scope1_tco2e"), prior.get("scope1_tco2e")),
            "scope1_natgas_tco2e": pct_change(ghg.get("scope1_natgas_tco2e"), prior.get("scope1_natgas_tco2e")),
            "scope1_diesel_tco2e": pct_change(ghg.get("scope1_diesel_tco2e"), prior.get("scope1_diesel_tco2e")),
            "scope2_market_tco2e": pct_change(ghg.get("scope2_market_tco2e"), prior.get("scope2_market_tco2e")),
            "scope2_location_tco2e": pct_change(ghg.get("scope2_location_tco2e"), prior.get("scope2_location_tco2e")),
            "scope1_plus_scope2_market_tco2e": pct_change(_s12(ghg), _s12(prior)),
            "scope3_cat15_gross_tco2e": pct_change(ghg.get("scope3_cat15_gross_tco2e"), prior.get("scope3_cat15_gross_tco2e")),
            "scope3_cat15_weighted_tco2e": pct_change(ghg.get("scope3_cat15_weighted_tco2e"), prior.get("scope3_cat15_weighted_tco2e")),
            "intensity_tco2e_per_idr_bn": pct_change(ghg.get("intensity_tco2e_per_idr_bn"), prior.get("intensity_tco2e_per_idr_bn")),
            "intensity_tco2e_per_fte": pct_change(ghg.get("intensity_tco2e_per_fte"), prior.get("intensity_tco2e_per_fte")),
        },
    }

    # Words to use for each YoY change, so the narrative never says "rose" for a negative value
    out["yoy_direction"] = {k: ("decrease (turun)" if v < 0 else "increase (naik)" if v > 0 else "no change (tetap)")
                            for k, v in out["yoy_pct"].items() if isinstance(v, (int, float))}

    # Sectors: totals over all sectors plus the "other" bucket and cumulative top-N shares
    rows = [r for r in (pcaf_sectors or []) if isinstance(r, dict)]
    st = sector_totals or {}
    all_gross = _num(st.get("financed_emissions_gross_tco2e"))
    if rows or st:
        top_gross = round(sum(_num(r.get("financed_emissions_gross_tco2e")) or 0 for r in rows), 2)
        top_out = round(sum(_num(r.get("total_outstanding_idr_trillion")) or 0 for r in rows), 6)
        all_out = _num(st.get("total_outstanding_idr_trillion"))
        cum, cum_list = 0.0, []
        for r in rows:
            cum += _num(r.get("pct_of_total_financed_emissions")) or 0
            cum_list.append({"top_n": len(cum_list) + 1, "sector": r.get("sector_display_name"), "cumulative_share_of_financed_emissions_pct": round(cum, 2)})
        out["sectors"] = {
            "sector_count_all": st.get("sector_count"),
            "financed_emissions_gross_all_sectors_tco2e": all_gross,
            "financed_emissions_weighted_all_sectors_tco2e": _num(st.get("financed_emissions_weighted_tco2e")),
            "outstanding_all_sectors_idr_trillion": all_out,
            "top_sectors_listed": len(rows),
            "top_sectors_gross_tco2e": top_gross,
            "other_sectors_gross_tco2e": _pos(round(all_gross - top_gross, 2)) if all_gross is not None else None,
            "other_sectors_share_of_financed_emissions_pct": _pos(_share(all_gross - top_gross, all_gross)) if all_gross else None,
            "other_sectors_outstanding_idr_trillion": round(all_out - top_out, 6) if all_out is not None else None,
            "cumulative_top_shares": cum_list,
        }

    # Facilities: totals over all facilities and the share of the listed top 10
    frows = [r for r in (scope1_facilities or []) if isinstance(r, dict)]
    ft = facility_totals or {}
    if frows or ft:
        all_s1 = _num(ft.get("scope1_tco2e"))
        top_s1 = round(sum(_num(r.get("scope1_tco2e")) or 0 for r in frows), 4)
        cum, cum_list = 0.0, []
        for r in frows:
            cum += _num(r.get("scope1_tco2e")) or 0
            cum_list.append({"top_n": len(cum_list) + 1, "facility_id": r.get("facility_id"), "cumulative_scope1_tco2e": round(cum, 4),
                             "cumulative_share_of_scope1_pct": _share(cum, all_s1)})
        out["facilities"] = {
            "facility_count_all": ft.get("facility_count"),
            "scope1_all_facilities_tco2e": all_s1,
            "natural_gas_gj_all_facilities": _num(ft.get("total_natgas_gj")),
            "diesel_litres_all_facilities": _num(ft.get("total_diesel_liters")),
            "top_facilities_listed": len(frows),
            "top_facilities_scope1_tco2e": top_s1,
            "top_facilities_share_of_scope1_pct": _share(top_s1, all_s1),
            "cumulative_top_facilities": cum_list,
            "scope1_natgas_share_pct": _share(_num(ghg.get("scope1_natgas_tco2e")), _num(ghg.get("scope1_tco2e"))),
            "scope1_diesel_share_pct": _share(_num(ghg.get("scope1_diesel_tco2e")), _num(ghg.get("scope1_tco2e"))),
        }

    en = energy or {}
    if en or grid_factors:
        mwh, rec = _num(en.get("total_consumption_mwh")), _num(en.get("rec_mwh_applied"))
        out["energy"] = {
            "electricity_mwh": round(mwh, 3) if mwh is not None else None,
            "rec_mwh": round(rec, 3) if rec is not None else None,
            "rec_share_of_electricity_pct": _share(rec, mwh),
            "facility_count": en.get("facility_count"),
            "grid_emission_factors_applied": [
                {"grid_region": g.get("grid_region"), "grid_ef_kgco2_per_kwh": _num(g.get("grid_ef_applied")), "facility_count": g.get("facility_count")}
                for g in (grid_factors or [])],
        }
    return out


# ── Headline KPIs (identical in every framework) ─────────────────────────────────────────────────

def _fmt(v: float | None, nd: int) -> str:
    return "n/a" if v is None else f"{v:,.{nd}f}"


def headline_kpis(data_input: dict[str, Any] | None, language: str = "en") -> list[dict[str, Any]]:
    """The four KPI cards of the Executive Summary, built from DATA INPUT instead of the model output."""
    if not data_input:
        return []
    ghg = data_input.get("ghg_summary") or {}
    d = data_input.get("derived_metrics") or build_derived(ghg, data_input.get("prior_year_summary"))
    if d.get("total_tco2e") is None:
        return []
    yoy = (d.get("yoy_pct") or {})
    id_ = language == "id"

    def trend(v: float | None) -> tuple[str, str]:
        if v is None:
            return "neutral", ""
        return ("down" if v < 0 else "up"), f"{v:+.2f}% YoY"

    t_tot = trend(yoy.get("total_tco2e"))
    t_int = trend(yoy.get("intensity_tco2e_per_idr_bn"))
    return [
        {"label": "Total Emisi GRK (Scope 1 + 2 market + 3 Cat 15)" if id_ else "Total GHG emissions (Scope 1 + 2 market + 3 Cat 15)",
         "value": _fmt(d.get("total_tco2e"), 3), "unit": "tCO2e", "trend": t_tot[0], "trend_value": t_tot[1]},
        {"label": "Intensitas emisi per pendapatan" if id_ else "Emission intensity per revenue",
         "value": _fmt(_num(ghg.get("intensity_tco2e_per_idr_bn")), 6), "unit": "tCO2e / IDR miliar" if id_ else "tCO2e per IDR billion",
         "trend": t_int[0], "trend_value": t_int[1]},
        {"label": "Skor kualitas data PCAF" if id_ else "PCAF data quality score",
         "value": _fmt(_num(ghg.get("avg_pcaf_data_quality")), 2), "unit": "skala 1 (terbaik) – 5" if id_ else "scale 1 (best) – 5",
         "trend": "neutral", "trend_value": ""},
        {"label": "Porsi Scope 3 Cat 15 dari total" if id_ else "Scope 3 Cat 15 share of total",
         "value": _fmt(d.get("scope3_share_of_total_pct"), 2), "unit": "%", "trend": "neutral", "trend_value": ""},
    ]
