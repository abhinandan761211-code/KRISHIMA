"""Order quality record rules (Buyer Workspace).

Small vocabularies shared by the API, the schema and the database CHECK constraints:

* **Inspection results** — the outcome of a quality/quantity inspection.
* **Certificate kinds** — the types of document a seller can supply for a crop lot.

Both are open-ended enough that a new value is a one-line change here plus a migration for the
CHECK constraint; keeping the tuple in one place means the API, the model and the DB agree.
"""

INSPECTION_RESULTS: tuple[str, ...] = (
    "passed",          # checked and within the agreed quality
    "passed_with_notes",  # acceptable, with observations
    "failed",          # did not meet the agreed quality
    "pending",         # recorded, result awaited
)

CERTIFICATE_KINDS: tuple[str, ...] = (
    "organic",
    "residue_free",
    "lab_test",
    "quality_grade",
    "other",
)

# Friendly error for an unknown value (used by the API layer).
INSPECTION_RESULTS_LABEL = ", ".join(INSPECTION_RESULTS)
CERTIFICATE_KINDS_LABEL = ", ".join(CERTIFICATE_KINDS)
