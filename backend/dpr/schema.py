"""Canonical DPR data model.

One schema is shared by every producer (LLM extractor, synthetic generator,
hand-written JSON) and every consumer (checks, injector, scorer, dashboard).

Conventions
-----------
* All money is in INR rupees (not lakh, not crore). The extractor converts.
* Every extracted scalar is an SNum / SStr carrying the page it came from and
  the verbatim snippet it was read from. Checks never see a bare number.
* `None` means "not found in the document", never zero.
"""
from __future__ import annotations

import math
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


class SNum(BaseModel):
    value: Optional[float] = Field(None, description="Numeric value, converted to the unit named in the field description. null if not stated.")
    page: Optional[int] = Field(None, description="1-based PDF page number the value was read from.")
    quote: Optional[str] = Field(None, description="Short verbatim snippet (max ~120 chars) from that page containing the value.")

    @field_validator("value")
    @classmethod
    def _finite(cls, v):
        # NaN / Infinity are accepted by Python's JSON parser; they are never a DPR value.
        if v is not None and not math.isfinite(v):
            raise ValueError("non-finite number (NaN/Infinity) is not a valid DPR value")
        return v


class SStr(BaseModel):
    value: Optional[str] = Field(None, description="Text value. null if not stated.")
    page: Optional[int] = Field(None, description="1-based PDF page number.")
    quote: Optional[str] = Field(None, description="Short verbatim snippet from that page.")


# ---------------------------------------------------------------- meta

class Meta(BaseModel):
    project_name: SStr = Field(default_factory=SStr)
    state: SStr = Field(default_factory=SStr)
    report_date: SStr = Field(default_factory=SStr, description="Report/submission date as ISO yyyy-mm-dd (use the 1st of the month if only month/year given).")
    stage: SStr = Field(default_factory=SStr, description="'feasibility' or 'dpr'.")
    project_type: SStr = Field(default_factory=SStr, description="'new' (new alignment / greenfield) or 'upgrade' (widening / strengthening of existing road).")
    length_km: SNum = Field(default_factory=SNum, description="Project length in km.")
    terrain: SStr = Field(default_factory=SStr, description="'plain', 'rolling', 'mountainous' or 'steep'.")
    carriageway: SStr = Field(default_factory=SStr, description="'2-lane', '4-lane-divided' or '6-lane-divided'.")


# ---------------------------------------------------------------- sections

class SectionHit(BaseModel):
    key: str
    page: Optional[int] = None
    heading: Optional[str] = None
    # body words found under the heading, and whether the body contains the
    # chapter's subject terms. None = not measured (synthetic truth / JSON).
    words: Optional[int] = None
    content_ok: Optional[bool] = None


class Sections(BaseModel):
    present: List[SectionHit] = Field(default_factory=list)
    # chapters the report says are delivered in ANOTHER volume of the DPR set
    # (e.g. "Volume VIII: Bill of Quantities"), key -> the volume line
    in_volumes: dict = Field(default_factory=dict)

    def has(self, key: str) -> Optional[SectionHit]:
        for s in self.present:
            if s.key == key:
                return s
        return None


# ---------------------------------------------------------------- traffic

class Traffic(BaseModel):
    base_year: SNum = Field(default_factory=SNum, description="Year of the traffic survey.")
    base_cvpd: SNum = Field(default_factory=SNum, description="Commercial vehicles per day in the base year, BOTH directions combined (trucks + buses, not cars/two-wheelers).")
    directional_split: SNum = Field(default_factory=SNum, description="Fraction of commercial traffic in the heavier direction, e.g. 0.5 or 0.55. null if not stated.")
    growth_rate_pct: SNum = Field(default_factory=SNum, description="Annual commercial-vehicle growth rate used for pavement design, in percent (e.g. 5.0).")
    vdf: SNum = Field(default_factory=SNum, description="Vehicle damage factor adopted for design (standard axles per commercial vehicle).")
    ldf: SNum = Field(default_factory=SNum, description="Lane distribution factor adopted for design (e.g. 0.75).")
    design_life_years: SNum = Field(default_factory=SNum, description="Pavement design life in years.")
    years_to_opening: SNum = Field(default_factory=SNum, description="Years between the traffic survey and opening to traffic (construction period).")
    stated_msa: SNum = Field(default_factory=SNum, description="Design traffic in million standard axles as stated in the traffic chapter.")


# ---------------------------------------------------------------- pavement

class Layer(BaseModel):
    name: str = ""
    key: Optional[str] = Field(None, description="One of 'bc', 'dbm', 'wmm', 'gsb' if the layer is one of these, else null.")
    thickness_mm: SNum = Field(default_factory=SNum)


class Pavement(BaseModel):
    design_cbr: SNum = Field(default_factory=SNum, description="Design subgrade CBR in percent.")
    stated_msa: SNum = Field(default_factory=SNum, description="Design traffic in MSA as stated in the pavement design chapter.")
    layers: List[Layer] = Field(default_factory=list)


# ---------------------------------------------------------------- geometry

class Curve(BaseModel):
    chainage: Optional[str] = None
    radius_m: SNum = Field(default_factory=SNum)


class Geometry(BaseModel):
    design_speed_kmph: SNum = Field(default_factory=SNum)
    min_radius_m: SNum = Field(default_factory=SNum, description="Minimum horizontal curve radius adopted, metres.")
    max_gradient_pct: SNum = Field(default_factory=SNum, description="Maximum longitudinal gradient adopted, percent.")
    lane_width_m: SNum = Field(default_factory=SNum)
    carriageway_width_m: SNum = Field(default_factory=SNum, description="Total paved main-carriageway width across all lanes and both directions, metres, excluding shoulders and median.")
    curves: List[Curve] = Field(default_factory=list)


# ---------------------------------------------------------------- BOQ / cost

class BOQItem(BaseModel):
    desc: str = ""
    layer_key: Optional[str] = Field(None, description="'bc', 'dbm', 'wmm' or 'gsb' if this item is that pavement layer, else null.")
    unit: Optional[str] = None
    qty: SNum = Field(default_factory=SNum)
    rate: SNum = Field(default_factory=SNum, description="Rate in rupees per unit.")
    amount: SNum = Field(default_factory=SNum, description="Amount in rupees.")
    sor_ref: Optional[str] = Field(None, description="Schedule of Rates item reference printed against this BOQ item (e.g. '05.02'), else null.")


class SorEntry(BaseModel):
    ref: str = ""
    desc: str = ""
    unit: Optional[str] = None
    rate: SNum = Field(default_factory=SNum, description="SoR rate in rupees per unit, as printed in the DPR's own SoR table.")


class Bill(BaseModel):
    bill_no: str = ""
    title: str = ""
    items: List[BOQItem] = Field(default_factory=list)
    stated_total: SNum = Field(default_factory=SNum, description="Bill total in rupees as printed.")


class BOQ(BaseModel):
    bills: List[Bill] = Field(default_factory=list)
    sor_table: List[SorEntry] = Field(default_factory=list, description="The Schedule of Rates table printed in the DPR (ref, rate), if any.")


class AbstractLine(BaseModel):
    bill_no: str = ""
    title: str = ""
    amount: SNum = Field(default_factory=SNum, description="Amount in rupees.")


class Cost(BaseModel):
    abstract: List[AbstractLine] = Field(default_factory=list)
    civil_cost: SNum = Field(default_factory=SNum, description="Total civil construction cost in rupees.")
    cost_per_km: SNum = Field(default_factory=SNum, description="Civil cost per km in rupees.")
    total_project_cost: SNum = Field(default_factory=SNum, description="Total project cost in rupees (civil + LA + utilities + contingencies etc.).")


class Economics(BaseModel):
    eirr_pct: SNum = Field(default_factory=SNum, description="Economic internal rate of return, percent.")


# ---------------------------------------------------------------- integrity

class IntegrityIssue(BaseModel):
    kind: str            # hidden_text | injection | render_mode | scanned | routing_overflow | ocr_mismatch | truncated
    page: Optional[int] = None
    detail: str = ""
    severity: str = "major"


CONTEXT_FIELDS = ["stage", "project_type", "terrain", "carriageway", "report_date", "design_speed_kmph"]


# ---------------------------------------------------------------- root

class DPRData(BaseModel):
    meta: Meta = Field(default_factory=Meta)
    sections: Sections = Field(default_factory=Sections)
    traffic: Traffic = Field(default_factory=Traffic)
    pavement: Pavement = Field(default_factory=Pavement)
    geometry: Geometry = Field(default_factory=Geometry)
    boq: BOQ = Field(default_factory=BOQ)
    cost: Cost = Field(default_factory=Cost)
    economics: Economics = Field(default_factory=Economics)
    # ---- server-controlled fields. Never accepted from an upload: the API and
    # CLI reset them (see dpr.trust.sanitize_untrusted).
    # JSON paths (e.g. "traffic.vdf") whose value could not be found on the
    # cited page. Filled by the grounding step, never by the LLM or uploader.
    ungrounded: List[str] = Field(default_factory=list)
    # where the data came from: extracted (PDF + LLM) | synthetic | json (unverified)
    provenance: str = "extracted"
    # context fields (CONTEXT_FIELDS) a reviewer has confirmed. Unconfirmed
    # context is the document's own claim and cannot by itself switch rules off.
    confirmed: List[str] = Field(default_factory=list)
    # tamper / readability evidence from the sanitiser
    integrity: List[IntegrityIssue] = Field(default_factory=list)
    # input term -> pages where the term is printed (to tell "LLM missed it"
    # from "the DPR never states it"). None = not measured.
    term_hits: Optional[dict] = None


# ---------------------------------------------------------------- findings

class Citation(BaseModel):
    code: str
    edition: str
    clause: str
    verified: bool = False


class Finding(BaseModel):
    rule_id: str
    impl: str
    check: str                      # completeness | arithmetic | cross_section | limits
    title: str
    severity: str                   # critical | major | minor
    outcome: str                    # inconsistency | consistent | missing_data | extraction_error
    decision: str = "pass"          # flag | review | pass
    score: Optional[float] = None   # nonconformity; 0 = perfectly consistent
    message: str = ""
    pages: List[int] = Field(default_factory=list)
    values: dict = Field(default_factory=dict)
    expected: dict = Field(default_factory=dict)
    inputs: List[str] = Field(default_factory=list)
    request: Optional[str] = None   # challenge loop: evidence to ask for
    target: Optional[str] = None    # which element (bill no, curve, section key)
    source: Citation
    thresholds: dict = Field(default_factory=dict)
    # set by checks: never decide "flag" (only review), with the reason
    cap_review: Optional[str] = None
    # set by checks: never decide "pass" (at least review), with the reason
    force_review: Optional[str] = None
    # set by checks: a missing input that IS a defect (DPR never states it)
    missing_is_defect: bool = False
