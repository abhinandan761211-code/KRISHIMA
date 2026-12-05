# Worker Account backend — audit and plan

Scope: backend only. No frontend screens, no live configuration, no deployment changes.
Reuse existing APIs and preserve current callers; new endpoints are additive.

Legend: **works** (implemented + tested), **partial** (needs extension), **missing** (absent).

## Module audit

### 1. Worker profile, Find Jobs, applications
| Aspect | State | Notes |
| --- | --- | --- |
| Profile (skills, district, expected rate, bio, availability) | **works** | `worker_profiles`; PUT/PATCH/GET `/workers/me/profile`. `expected_daily_rate` only (daily). |
| Service area / experience | **partial** | District acts as service area; **no** years-of-experience or free-text service area. Add `experience_years` (optional). |
| Open-jobs search (district, skill, wage range, paging) | **works** | `/jobs` with `district`, `skill`, `min/max_daily_rate`, paging. |
| Filter by category + dates | **missing** | No `category` filter (skills are free slugs) and no date-window filter. Add `category` (crop-activity vocabulary where possible: sowing/harvesting/irrigation/planting/…) and `available_from/available_to`. |
| Apply / withdraw, hire / reject | **works** | Status machine `applied → hired/rejected/withdrawn`. |
| Duplicate active applications | **partial** | DB unique `(job_id, worker_id)` blocks *any* second application, even after withdrawn/rejected. Task wants "prevent duplicate **active** applications" — allow re-applying once a prior one is withdrawn/rejected (and the old row is archived by status change). |
| Applications to closed jobs | **works** | `409` on closed job; `409` when already finished. |

### 2. Work requests (invitations), availability, My Work
| Aspect | State | Notes |
| --- | --- | --- |
| Employer invites a worker to own job; worker accepts/declines | **missing** | Only worker-initiated applications exist. Invitation must be a distinct status that feeds the same `job_applications` assignment so a worker can't be hired twice for the same job. |
| Keep invitation status distinct from application status | **missing** | Reuse `job_applications` row with a new `source` (`application`/`invitation`) and a pending-invitation status (`invited`) distinct from `applied`. |
| Worker availability dates | **missing** | Only `is_available` boolean. Add `worker_unavailability` (date ranges) and an overlap check at hire/accept. Unlisted dates remain bookable (preserve existing behaviour). |
| Current / upcoming / completed (My Work) | **missing** | No `/hiring/my-work` grouping. Add it. |
| Capacity + concurrent hire/accept | **works/partial** | Existing `hire()` enforces capacity + overlap under a lock; invitation acceptance must reuse the same path. |
| Explicit overlap rule | **works** | Half-open `[start,end)`, adjacency allowed; extended to availability blocks. |

### 3. Attendance, wages, payments, earnings
| Aspect | State | Notes |
| --- | --- | --- |
| Check-in / check-out / approve (IST workday) | **works** | `/hiring/jobs/{id}/attendance/check-in|check-out`, `/hiring/attendance/{id}/approve`, `/hiring/attendance/mine`. |
| Only assigned worker / authorized employer | **works** | Worker role + application ownership; employer = `job.employer_id`. |
| Agreed daily **and hourly** rates persisted on assignment | **missing** | Only `offered_daily_rate`. Add `rate_unit` (`daily`/`hourly`) + `agreed_rate` on the application; `WagePayment` computes daily or hourly (from check-in/check-out duration). |
| Payable-time / rounding / overnight rules documented + tested | **partial** | Daily path is per approved day. Hourly needs explicit rounding (to the minute, exact decimal) and overnight handling (shift split at IST midnight belongs to the check-in workday). |
| Pending vs received wages, daily + monthly earnings | **partial** | Per-job earned/paid/pending works. Add a worker earnings endpoint: pending/received totals and daily + monthly buckets. |
| Duplicate wage records on retry/concurrency | **works** | Unique `attendance_id`, identical retry returns original. Keep. |
| Manual payment recording | **works** | `POST /hiring/attendance/{id}/payment`. |

### 4. Dashboard, work history, reviews, support
| Aspect | State | Notes |
| --- | --- | --- |
| Worker dashboard summary | **missing** | Add `/hiring/dashboard`: available jobs, pending invitations, current/upcoming, pending/received wages. |
| Work history (scoped) | **works** | `/hiring/work-history` worker/employer views. |
| Ratings require completed eligible work, no duplicates | **works** | `worker_ratings`; only after `end_date`, one per side. |
| Support desk for worker complaints tied to own assignments, private | **missing** | Support desk covers pilot feedback + order issues only. Add `worker_cases` (assignment-tied complaints) visible to the worker and support staff only. |
| Notifications for invitations/status | **missing** | `notify()` requires an order. Add hiring-specific notifier (no order FK) + new kinds. |

## Plan (additive, migrations only where needed)

New migration `0040_worker_account`:
- `worker_profiles.experience_years` (nullable int)
- `job_applications`: `source` (`application`/`invitation`), `rate_unit` (`daily`/`hourly`), `agreed_rate` (numeric), `invited_by` (nullable user FK), status set gains `invited`; relax the unique to *active* duplicates (partial unique index on active statuses).
- `worker_availability_blocks` (worker_id, start_date, end_date half-open, unique per worker+range)
- `wage_payments`: `rate_unit`, `hours_worked` (numeric, nullable), so hourly wages persist the unit/hours.
- `worker_cases` (worker_id, application_id, job_id, category, subject, body, status, created/updated) + append-only `worker_case_messages` for the thread.
- notification `kind` CHECK gains `job_invitation`, `invitation_decided`, `attendance_approved`, `wage_paid`, `worker_case_reply`.

Endpoints (additive):
- `POST /jobs/{id}/invitations` (employer) · `GET /jobs/{id}/invitations` · `POST /invitations/{id}/accept` · `POST /invitations/{id}/decline` · `GET /invitations/mine` (worker)
- `GET /hiring/my-work` (worker) — current/upcoming/completed
- `GET/PUT/DELETE` availability `…/hiring/availability`
- `GET /hiring/dashboard` (worker)
- `GET /hiring/earnings` (worker) — pending/received, daily/monthly
- `POST/GET /hiring/worker-cases` (+ `GET /hiring/worker-cases/{id}`, `POST …/reply`, close) · support: `GET /support/worker-cases`, `GET /support/worker-cases/{id}`, `POST …/reply`
- Extend `/jobs` search with `category`, `available_from`, `available_to`.
- Profile schema gains `experience_years`.

Business decisions (flagged, not blocking): whether hourly is offered on jobs (defaulted to daily on existing jobs); grievance SLA and who resolves (support staff with the support permission); whether unlisted availability dates should ever *block* hiring (kept permissive — unlisted = bookable, preserving current behaviour).


## Status — implemented and verified

All planned items above were implemented, additively. Migration `0040_worker_account`
applied from the prior head `0039_retailer_workspace`; `alembic downgrade -1` then `upgrade head`
round-trips; `alembic check` reports *No new upgrade operations detected*.

New/changed endpoints:
- `POST /api/v1/hiring/jobs/{id}/invitations`, `GET …/jobs/{id}/invitations`,
  `GET /api/v1/hiring/invitations/mine`, `POST …/invitations/{id}/accept`,
  `POST …/invitations/{id}/decline`
- `GET|PUT|DELETE /api/v1/hiring/availability[/{id}]`
- `GET /api/v1/hiring/my-work`, `GET /api/v1/hiring/dashboard`, `GET /api/v1/hiring/earnings`
- `POST|GET /api/v1/hiring/worker-cases`, `GET …/{id}`, `POST …/{id}/reply`
- support: `GET /api/v1/support/worker-cases`, `GET …/{id}`, `POST …/{id}/reply`
- `/api/v1/jobs` search gains `category`, `available_from`, `available_to`
- `WorkerProfile` gains `experience_years`; `ApplicationRead` gains `agreed_rate`, `rate_unit`,
  `source`, `invited_by`; attendance `approve`/`payment` now also notify (`attendance_approved`,
  `wage_paid`) — see `notify_hiring`.

Behaviour notes:
- **Applications:** only an *active* claim (`applied`/`invited`/`hired`) blocks a duplicate; a
  withdrawn/rejected row is revived on re-apply (one row per job/worker). Enforced by a partial
  unique index over active statuses.
- **Invitations** reuse `job_applications` (`source='invitation'`, status `invited`), so the
  existing capacity + overlap + availability checks run on acceptance exactly as on hire.
- **Availability** blocks are half-open `[start, end)`; absence of blocks = bookable on any date
  (unlisted dates do not block).
- **Hourly wages:** amount = `agreed_rate × payable_hours`; hours come from check-out − check-in,
  **rounded to the nearest 0.25 h, half-up**; an overnight shift is attributed entirely to the
  check-in workday. Daily wages remain `rate × approved_days`.
- **Earnings:** `earned` is dated by the IST `workday`; `received` by `paid_at`; pending =
  earned − received (floored at 0). Daily and monthly buckets are derived from the same day map.
- **Worker cases** are private to the worker and support staff; the employer and other workers
  get 404/403. A worker reply reopens a resolved case.

Test results (disposable PostgreSQL, `DATABASE_URL == TEST_DATABASE_URL`, both enforced by a
guard in `tests/conftest.py`):
- New file `tests/test_worker_account.py` — **22 passed** (profile/experience, category+date
  search, duplicate/idempotency, both lifecycles end-to-end, availability block, concurrent
  accept for the last position = one 200 / one 409, hourly rounding 97 min → 1.50 h → 180.00,
  pending vs received with no double-count, cross-account isolation, private support desk,
  rating-requires-completion + no duplicate).
- Updated two Phase-5B tests to the new "active claim only" rule.
- Existing `test_hiring`, `test_attendance`, `test_wages`, `test_worker_extras` all pass.
- **Full backend suite: 1181 collected — 0 failed, 4 skipped** (live provider smoke tests).
- OpenAPI re-dumped (268 paths); `openapi.json` (root + frontend) and `frontend/src/api/schema.d.ts`
  regenerated — new invitation, availability, my-work, dashboard, earnings and worker-case
  endpoints and schemas are present in the generated types.
