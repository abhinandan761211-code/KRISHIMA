"""Seed the Government Schemes catalog with entries verified against official sources.

Usage (from ``backend/``)::

    python -m app.scripts.seed_schemes            # dry run: report what would change
    python -m app.scripts.seed_schemes --apply    # create/update draft entries
    python -m app.scripts.seed_schemes --apply --publish  # ... and publish verified ones

Design choices:

* **Upsert by name**, so running it twice does not duplicate a scheme.
* Entries are inserted as **drafts**. ``--publish`` only publishes the ones whose
  ``source_url`` and ``last_verified_on`` are present, through the same
  :func:`app.services.schemes.publish_scheme` guard the API uses.
* An entry listed in :data:`UNVERIFIED` is created **unpublished** and reported, so staff
  know exactly what still needs an official check.
* Only verified Government sources are used for the published entries. Every fact below
  was read from the cited portal on the ``last_verified_on`` date.

Pilot state: none is configured in this project, so the catalog is fully configurable and
the national schemes apply to every state. Maharashtra entries are the worked example of a
state-level scheme (MahaDBT), not a hard-coded pilot.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from datetime import date

from app.core.schemes import SchemeCategory, SchemeLevel
from app.models.scheme import Scheme
from app.schemas.scheme import SchemeWrite
from app.services import schemes as service

VERIFIED_ON = date(2026, 12, 4)


@dataclass(frozen=True)
class Entry:
    payload: dict


# --- verified entries (all facts read from the cited official source) --------


def _verified_entries() -> list[Entry]:
    return [
        Entry(
            {
                "name": "PM-KISAN Samman Nidhi",
                "category": SchemeCategory.INCOME_SUPPORT,
                "level": SchemeLevel.NATIONAL,
                "benefit_summary": (
                    "Income support of ₹6,000 per year, paid in three equal instalments of "
                    "₹2,000 directly to the bank account of eligible land-holding farmer families."
                ),
                "eligibility_summary": (
                    "Land-holding farmer families (per state land records), excluding the "
                    "higher-income categories listed in the scheme guidelines."
                ),
                "eligibility_criteria": [
                    "A land-holding farmer family; the family is husband, wife and minor children.",
                    "Eligible families are identified by the State/UT from land records.",
                    "Excluded: institutional land holders and former/present holders of constitutional posts.",
                    "Excluded: serving/retired government officers and employees (except MTS/Class IV).",
                    "Excluded: income-tax payers and professionals such as doctors, engineers and lawyers.",
                ],
                "required_documents": [
                    "Aadhaar number (e-KYC is mandatory for registered farmers)",
                    "Land ownership records for the holding",
                    "Bank account details for the direct transfer",
                    "Mobile number registered with the farmer ID",
                ],
                "application_status": "open",
                "apply_url": None,
                "offline_instructions": (
                    "Register online at pmkisan.gov.in (New Farmer Registration), or apply through "
                    "your local Common Service Centre (CSC) or patwari/revenue office using land records."
                ),
                "source_name": "PM-KISAN — Department of Agriculture & Farmers Welfare",
                "source_url": "https://pmkisan.gov.in/",
                "last_verified_on": VERIFIED_ON,
            }
        ),
        Entry(
            {
                "name": "Pradhan Mantri Fasal Bima Yojana (PMFBY) — Crop Insurance",
                "category": SchemeCategory.CROP_INSURANCE,
                "level": SchemeLevel.NATIONAL,
                "benefit_summary": (
                    "Crop insurance cover for yield losses from natural calamities, with a low "
                    "farmer premium share and claims paid through the bank account."
                ),
                "eligibility_summary": (
                    "All farmers, including sharecroppers and tenant farmers, growing a notified "
                    "crop in a notified area. Enrolment is voluntary for non-loanee farmers."
                ),
                "eligibility_criteria": [
                    "Grow a notified crop in a notified area for the season.",
                    "Farmers with a crop (KCC) loan for the notified crop are covered.",
                    "Non-loanee farmers must submit land records or a land possession certificate.",
                    "Tenant farmers and sharecroppers may enrol with the applicable agreement details.",
                ],
                "required_documents": [
                    "Aadhaar / farmer ID",
                    "Land records (Record of Rights) or Land Possession Certificate",
                    "Bank passbook / account details (IFSC, account number)",
                    "For tenants and sharecroppers: applicable contract or agreement details",
                ],
                "application_status": "open",
                "apply_url": "https://www.pmfby.gov.in/farmerRegistrationForm",
                "offline_instructions": None,
                "source_name": "PMFBY — Ministry of Agriculture & Farmers Welfare",
                "source_url": "https://www.pmfby.gov.in/",
                "last_verified_on": VERIFIED_ON,
            }
        ),
        Entry(
            {
                "name": "PMKSY — Per Drop More Crop (Micro Irrigation)",
                "category": SchemeCategory.IRRIGATION,
                "level": SchemeLevel.NATIONAL,
                "benefit_summary": (
                    "Financial assistance for drip and sprinkler micro-irrigation systems — "
                    "55% of unit cost for small and marginal farmers, 45% for other farmers."
                ),
                "eligibility_summary": (
                    "Farmers installing drip or sprinkler micro-irrigation; assistance is routed "
                    "through the concerned State Agriculture Department."
                ),
                "eligibility_criteria": [
                    "Have a farm where micro-irrigation (drip or sprinkler) is being installed.",
                    "Have a functional water source for the system.",
                    "Small and marginal farmers receive the higher 55% subsidy rate.",
                    "Some states offer an additional top-up subsidy on the central assistance.",
                ],
                "required_documents": [
                    "Land records (ownership / 7-12 or equivalent)",
                    "Aadhaar number",
                    "Bank account details",
                    "Micro-irrigation system quotation / design (as required by the state)",
                ],
                "application_status": "open",
                "apply_url": None,
                "offline_instructions": (
                    "Apply through your State Agriculture Department's micro-irrigation / "
                    "horticulture office, or the state's single-window farm subsidy portal."
                ),
                "source_name": "PMKSY — Per Drop More Crop (Department of Agriculture & Farmers Welfare)",
                "source_url": "https://pmksy.gov.in/",
                "last_verified_on": VERIFIED_ON,
            }
        ),
        Entry(
            {
                "name": "Sub-Mission on Agricultural Mechanization (SMAM) — Equipment Subsidy",
                "category": SchemeCategory.EQUIPMENT_SUBSIDY,
                "level": SchemeLevel.NATIONAL,
                "benefit_summary": (
                    "Subsidy (commonly 40–50% of cost) for buying farm machinery and implements, "
                    "with a higher share for SC/ST, small & marginal farmers, women and NE states."
                ),
                "eligibility_summary": (
                    "Farmers, prioritized for small and marginal and women farmers, buying an "
                    "eligible machine or implement through the national farm-machinery portal."
                ),
                "eligibility_criteria": [
                    "Buy an eligible machine/implement for which a state target is allocated.",
                    "Small & marginal farmers, SC/ST, women and NE-state farmers get the higher subsidy rate.",
                    "Purchase must be made through a registered dealer selected on the portal.",
                ],
                "required_documents": [
                    "Aadhaar number",
                    "Land records / farmer ID",
                    "Bank account details",
                    "Caste certificate for SC/ST subsidy rates (if applicable)",
                ],
                "application_status": "open",
                "apply_url": "https://agrimachinery.nic.in/",
                "offline_instructions": None,
                "source_name": "SMAM — Digital Platform for Farm Mechanization (DA&FW)",
                "source_url": "https://agrimachinery.nic.in/",
                "last_verified_on": VERIFIED_ON,
            }
        ),
        Entry(
            {
                "name": "MahaDBT — Maharashtra Farmer Subsidies",
                "category": SchemeCategory.EQUIPMENT_SUBSIDY,
                "level": SchemeLevel.STATE,
                "state": "maharashtra",
                "districts": [],
                "benefit_summary": (
                    "Single portal for Maharashtra agriculture subsidies (including drip/sprinkler "
                    "and farm equipment), transferred by Direct Benefit Transfer to the farmer's account."
                ),
                "eligibility_summary": (
                    "Maharashtra farmers registered on MahaDBT with a valid Farmer ID; "
                    "specific eligibility depends on the individual state scheme."
                ),
                "eligibility_criteria": [
                    "Hold a Farmer ID (mandatory to log in and apply on MahaDBT).",
                    "Be a resident of Maharashtra with land records (7/12) in the applicant's name.",
                    "Meet the eligibility of the specific subsidy chosen on the portal.",
                ],
                "required_documents": [
                    "Farmer ID",
                    "Aadhaar linked to a bank account and mobile number",
                    "Land record (7/12 Utara or equivalent)",
                    "Bank passbook copy",
                    "Caste / income certificate where the chosen scheme requires it",
                ],
                "application_status": "open",
                "apply_url": "https://mahadbt.maharashtra.gov.in/Farmer",
                "offline_instructions": None,
                "source_name": "MahaDBT — Government of Maharashtra (Aaple Sarkar DBT)",
                "source_url": "https://mahadbt.maharashtra.gov.in/",
                "last_verified_on": VERIFIED_ON,
            }
        ),
    ]


# Entries that could NOT be verified against an official source. They are created
# unpublished and reported, so nobody mistakes an unconfirmed status for "open".
UNVERIFIED: list[dict] = []


def _apply(db, *, publish: bool) -> int:
    created = updated = 0
    for entry in _verified_entries():
        payload = SchemeWrite(**entry.payload)
        existing = db.query(Scheme).filter(Scheme.name == payload.name).one_or_none()
        if existing is None:
            existing = service.create_scheme(db, payload)
            created += 1
        else:
            for field, value in payload.model_dump().items():
                if field in {"category", "level", "application_status"}:
                    value = getattr(payload, field).value
                setattr(existing, field, value)
            updated += 1
        db.flush()

        if publish:
            scheme, problems = service.publish_scheme(db, existing.id)
            if problems:
                print(f"  SKIPPED publish '{scheme.name}': {'; '.join(problems)}", file=sys.stderr)
            else:
                print(f"  published '{scheme.name}'")

    for entry in UNVERIFIED:
        payload = SchemeWrite(**entry)
        if db.query(Scheme).filter(Scheme.name == payload.name).one_or_none() is None:
            service.create_scheme(db, payload)
            created += 1
            print(
                f"  created UNPUBLISHED '{payload.name}' — official verification pending",
                file=sys.stderr,
            )

    db.commit()
    print(f"Seed complete: {created} created, {updated} updated, publish={publish}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.scripts.seed_schemes")
    parser.add_argument("--apply", action="store_true", help="write changes (default: dry run)")
    parser.add_argument(
        "--publish", action="store_true", help="publish entries that pass the source checks"
    )
    args = parser.parse_args(argv)

    entries = _verified_entries()
    print(f"{len(entries)} verified entries, {len(UNVERIFIED)} unverified.")
    if not args.apply:
        for entry in entries:
            print(f"  would upsert '{entry.payload['name']}'")
        return 0

    from app.db.session import SessionLocal

    with SessionLocal() as db:
        return _apply(db, publish=args.publish)


if __name__ == "__main__":
    raise SystemExit(main())
