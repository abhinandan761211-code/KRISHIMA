# KRISHIMA — Agriculture Marketplace

India-first agriculture marketplace where farmers sell crops, buyers and retailers place
orders, and transporters handle delivery. Prices are in **INR** and crop quantities are
entered in **kg** or **quintals** (1 quintal = 100 kg).

**Current status: Worker Account sprint complete — the worker-side hiring experience (backend).**
Migrations run to **`0040_worker_account`** (local head). On top of accounts, listings,
orders and delivery, storage, hiring, equipment, posts, voice drafts, pickup / receipt /
issues, feedback and the support desk, and Phases 10–20 (manual payments, transport quotes and
delivery proof, moderation, farms and crop activities, harvest-linked listings, soil health and
reports, farm finance and confirmed crop payments, purchase requests, offers), the later phases
add retail shops and farm-tool supply orders, staff roles and permissions, warehouse stock,
worker attendance and wages, equipment maintenance, transporter vehicles, saved addresses and
suppliers, low-stock alerts, photo posts, the government schemes catalog, and finally the
**Worker Account** sprint (employer invitations, worker availability, My Work, dashboard,
earnings, and a private worker support desk). The
mobile-first React app in [`frontend/`](#frontend-react-app) serves all eight roles. Runs
against local PostgreSQL or the Supabase dev database via `DATABASE_URL`. See
[Worker Account](#what-is-in-the-worker-account-sprint) and
[Remaining features](#remaining-features).

---

## What is in Phase 1

| Area | Delivered |
| --- | --- |
| App | FastAPI (Python 3.12), Pydantic v2, SQLAlchemy 2 (`psycopg` v3 driver) |
| Database | PostgreSQL, Alembic migration `0001_users_and_roles` |
| Accounts | `users` + `user_roles` tables, eight roles, one account can hold many roles |
| Auth | Argon2id password hashing, expiring HS256 JWT access tokens |
| Endpoints | `GET /health`, `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `GET /api/v1/users/me` |
| Docs | Swagger UI at `/docs` with working bearer-token authorization, OpenAPI at `/openapi.json` |
| Tests | pytest suite (29 tests) against a real PostgreSQL database; 6 are DB-free config tests |
| Deploy | `Dockerfile` + `render.yaml` — one Render Web Service serves the React build and the API on one HTTPS origin; see [PILOT_DEPLOYMENT.md](PILOT_DEPLOYMENT.md) §9 |

### Roles

`farmer`, `buyer`, `retailer`, `transporter`, `warehouse_operator`, `worker`,
`content_creator`, `equipment_owner`.

Roles are validated at the API layer (enum → HTTP 422), at the DB layer
(`CHECK` constraint) and are unique per user (`UNIQUE (user_id, role)`).

### Auth model

- Email is trimmed and lower-cased before storage; `users.email` is `UNIQUE`.
- Passwords are hashed with **Argon2id** (never returned by any endpoint).
- Login returns a signed JWT (`sub` = user id, `exp` = now + `ACCESS_TOKEN_EXPIRE_MINUTES`).
- Protected endpoints read `Authorization: Bearer <token>`.
- Reusable dependencies: `CurrentUser` (authenticated user) and
  `require_roles(Role.FARMER, ...)` (403 when a role is missing) in `app/api/deps.py`.

---

## What is in Phase 2 — crop listings and search

| Area | Delivered |
| --- | --- |
| Database | Alembic migration `0002_crop_listings` → `crop_listings` table |
| Units | Farmers enter **kg** or **quintal**; everything is stored and returned in **kg** (1 quintal = 100 kg) |
| Money | `price_per_kg` is **INR per kg**, `NUMERIC(12,2)` in Postgres / `Decimal` in Python, serialised as a string (`"18.50"`) |
| Quantities | `quantity_kg`, `available_kg`, `input_quantity` are `NUMERIC(14,3)`; the farmer's typed value and unit are kept for display |
| Ownership | Farmers publish, read, edit, and close **only their own** listings |
| Search | Buyers and retailers search **active** listings by crop and district (plus grade, max price, pickup-before, paging) |
| Roles | Reuses `require_roles(...)` and the new `require_any_role(...)` dependency |

### Listing endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/v1/listings` | farmer | Publish a listing |
| `GET` | `/api/v1/listings` | buyer / retailer | Search **active** listings |
| `GET` | `/api/v1/listings/mine` | farmer | The caller's own listings (`?include_closed=true` to see closed) |
| `GET` | `/api/v1/listings/{id}` | any signed-in user | Active listings for everyone; closed ones only for the owner |
| `PATCH` | `/api/v1/listings/{id}` | owner farmer | Edit grade, quantity/unit, price, district, pickup date |
| `POST` | `/api/v1/listings/{id}/close` | owner farmer | Close the listing (second close → `409`) |
| `GET` | `/api/v1/listings/crops` | anyone | Supported crops (pilot catalogue) |
| `GET` | `/api/v1/listings/districts` | anyone | Supported districts (pilot catalogue) |

Search query parameters: `crop`, `district`, `grade`, `max_price_per_kg`, `pickup_before`,
`limit` (1–100, default 20), `offset`. Results are ordered cheapest first.

**Permissions.** A listing owned by a different farmer returns **404**, not 403, so the API
does not confirm that another farmer's listing id exists. Closed listings return **404** to
buyers and **409** on edit.

### Worked example (₹18.50/kg onion, Nashik)

```bash
# Farmer publishes 20 quintals -> API stores and returns 2000 kg
curl -s -X POST http://localhost:8000/api/v1/listings \
  -H "Authorization: Bearer $FARMER_TOKEN" -H 'Content-Type: application/json' \
  -d '{"crop":"onion","grade":"A","quantity":"20","unit":"quintal",
       "price_per_kg":"18.50","district":"Nashik","pickup_date":"2026-12-15"}'
# 201 -> {"quantity_kg":"2000.000","available_kg":"2000.000",
#          "input_quantity":"20.000","input_unit":"quintal","price_per_kg":"18.50", ...}

# Buyer searches the marketplace
curl -s "http://localhost:8000/api/v1/listings?crop=onion&district=Nashik" \
  -H "Authorization: Bearer $BUYER_TOKEN"

# Farmer closes it -> it disappears from buyer search
curl -s -X POST http://localhost:8000/api/v1/listings/1/close \
  -H "Authorization: Bearer $FARMER_TOKEN"
# 200 -> {"id":1,"status":"closed","closed_at":"..."}
```

Unit aliases accepted on input: `kg`, `kgs`, `kilogram(s)`, `quintal`, `quintals`, `qtl`, `q`.
Crop and district names are trimmed and lower-cased. Unknown crops/districts return `422`;
use the catalogue endpoints for the current list.

---

## What is in Phase 3 — orders, stock, and delivery

| Area | Delivered |
| --- | --- |
| Database | Alembic migration `0003_orders_and_shipments` → `orders`, `order_status_history`, `shipments`, `shipment_events` |
| Requesting | Buyer/retailer requests a quantity from an **active** listing; normalised to kg; the **listed price is snapshotted**; `available_kg` is unchanged |
| Confirmation | Owning farmer only; locks the listing row and deducts atomically; `409` on insufficient stock; repeating is **idempotent** (deducts once) |
| Cancellation | Buyer or owning farmer, before pickup; releases stock **exactly once**; cancels an `assigned` shipment in the same transaction |
| Listing edits | Quantity can change but never below the kg already **confirmed or delivered**; sold stock is preserved |
| Closing | Stops new requests and new confirmations; confirmed orders continue to delivery |
| Delivery | One shipment per order; assigned → picked_up → in_transit → delivered; only the assigned transporter; actor + timestamp recorded per step |
| Completion | Delivery marks the order `completed`; delivered stock stays deducted |

### Status machines

```
orders.status     : requested -> confirmed -> completed
                    requested -> cancelled        (buyer/farmer)
                    confirmed -> cancelled        (buyer/farmer, before pickup, releases stock)

shipments.status  : assigned -> picked_up -> in_transit -> delivered
                    assigned|picked_up|in_transit -> cancelled   (only via order cancellation)
```

Order status and shipment status are stored **separately**. Every order and shipment
transition writes a history row with `actor_id`, `actor_role`, and `created_at`.

### Order and delivery endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/v1/orders` | buyer / retailer | Request a quantity (`listing_id`, `quantity`, `unit`) |
| `GET` | `/api/v1/orders/mine` | buyer / retailer | Own orders (`?status=`) |
| `GET` | `/api/v1/orders/received` | farmer | Orders on own listings (`?status=`, `?listing_id=`) |
| `GET` | `/api/v1/orders/{id}` | buyer or owning farmer | Order + order history + shipment history |
| `POST` | `/api/v1/orders/{id}/confirm` | owning farmer | Reserve stock and confirm |
| `POST` | `/api/v1/orders/{id}/cancel` | buyer or owning farmer | Cancel before pickup |
| `POST` | `/api/v1/orders/{id}/shipment` | owning farmer | Assign a transporter (`{"transporter_id": N}`) |
| `GET` | `/api/v1/shipments/mine` | transporter | Shipments assigned to the caller |
| `GET` | `/api/v1/shipments/{id}` | transporter, farmer, or buyer | Shipment + full history |
| `PATCH` | `/api/v1/shipments/{id}/status` | assigned transporter | Advance one step (`{"status": "picked_up"}`) |

Status codes: `403` when the caller lacks the role; `404` when the order/shipment is not
visible to the caller or belongs to another farmer (same convention as Phase 2); `409` for
insufficient stock, a closed listing, an invalid transition, a terminal shipment, or
cancelling after pickup; `422` for a request larger than the available stock.

### Concurrency guarantees

- **Confirmation** takes `SELECT ... FOR UPDATE` on the listing row, then one atomic
  `UPDATE crop_listings SET available_kg = available_kg - :q WHERE id = :id AND available_kg >= :q`.
  The row lock serialises competing confirmations *and* listing edits; the conditional
  update makes the stock check and deduction a single statement.
- **Cancellation** and **pickup** both lock the order/shipment row first, so they cannot
  interleave; stock is released only on a real `confirmed -> cancelled` transition.

### Smoke-test flow

```bash
# 0) farmer, buyer, and transporter accounts (see register/login above)

# 1) Farmer publishes 20 quintals of onion at 24.00 INR/kg -> 2000 kg available
curl -s -X POST http://localhost:8000/api/v1/listings \
  -H "Authorization: Bearer $FARMER" -H 'Content-Type: application/json' \
  -d '{"crop":"onion","grade":"A","quantity":"20","unit":"quintal",
       "price_per_kg":"24.00","district":"Nashik","pickup_date":"2026-12-15"}'

# 2) Buyer requests 500 kg -> status 'requested', price snapshot, stock still 2000 kg
curl -s -X POST http://localhost:8000/api/v1/orders \
  -H "Authorization: Bearer $BUYER" -H 'Content-Type: application/json' \
  -d '{"listing_id":1,"quantity":"500","unit":"kg"}'

# 3) Farmer confirms -> status 'confirmed', available drops to 1500 kg
curl -s -X POST http://localhost:8000/api/v1/orders/1/confirm -H "Authorization: Bearer $FARMER"

# 4) Farmer assigns the transporter
curl -s -X POST http://localhost:8000/api/v1/orders/1/shipment \
  -H "Authorization: Bearer $FARMER" -H 'Content-Type: application/json' \
  -d '{"transporter_id": 3}'

# 5) Transporter advances the shipment, one step at a time
for s in picked_up in_transit delivered; do
  curl -s -X PATCH http://localhost:8000/api/v1/shipments/1/status \
    -H "Authorization: Bearer $TRANSPORTER" -H 'Content-Type: application/json' \
    -d "{\"status\":\"$s\"}"
done

# Result: order 'completed', shipment 'delivered',
#         listing available 1500 kg (delivered stock stays deducted)
curl -s http://localhost:8000/api/v1/shipments/1 -H "Authorization: Bearer $BUYER"
```

Verified on the Supabase dev database: order `completed`, `available_kg` 2000 → 1500 kg,
and shipment history `assigned(farmer) → picked_up → in_transit → delivered (transporter)`.

---

## Project layout

```
┌──── repository root
├── Dockerfile                  # Render image: build React (stage 1), serve it + API (stage 2)
├── .dockerignore               # keeps node_modules, .venv, tests and every .env out
├── render.yaml                 # Render Blueprint: one docker web service, /health check
└── backend/
    ├── alembic.ini
    ├── alembic/
    │   ├── env.py                # reads DATABASE_URL / POSTGRES_* from app settings
    │   ├── script.py.mako
    │   └── versions/               # 0001_users_and_roles … 0010_pilot_feedback (Phases 1–9), then
    │                               # 0011_order_payments, 0012_trip_quotes_delivery_proof,
    │                               # 0013_post_moderation, 0014_farms_crops,
    │                               # 0015_crop_activities, 0016_harvest_lots (Phases 10–15)
    ├── scripts/                    # render-entrypoint.sh: guard → alembic → uvicorn on $PORT
    ├── docker-compose.yml          # PostgreSQL 16 for local development
    ├── .env.example                # local defaults + commented Supabase DATABASE_URL
    ├── pyproject.toml
    ├── requirements.lock           # exact versions used for verification
├── app/
│   ├── main.py                 # app factory, /health
│   ├── core/                   # config.py, security.py (Argon2id + JWT), roles.py,
│   │                           # units.py (kg/quintal), crops.py (crop/grade/district catalogue),
│   │                           # order_status.py (order + shipment state machines),
│   │                           # order_extras.py (issue categories/statuses + report rules),
│   │                           # capacity.py, hiring.py, equipment.py (half-open date rules),
│   │                           # audio.py (voice clip size/container validation)
│   ├── db/                     # base.py (metadata), session.py (engine/get_db),
│   │                           # pilot_guard.py (pre-migration database identity check)
│   ├── models/                 # user.py, crop_listing.py, order.py, warehouse.py, hiring.py,
│   │                           # equipment.py, post.py, notification.py, pilot_feedback.py,
│   │                           # order_extras.py (pickup details, receipts, issues),
│   │                           # payment.py, delivery.py, moderation.py, farm.py, activity.py,
│   │                           # harvest.py (harvest lots), worker_case.py (worker support cases)
│   ├── schemas/                # auth.py, listing.py, order.py, warehouse.py, hiring.py,
│   │                           # equipment.py, post.py, voice.py, notification.py,
│   │                           # pilot_feedback.py, order_extras.py (pickup/receipt/issue bodies)
│   ├── services/               # orders.py, shipments.py, warehouses.py, hiring.py,
│   │                           # equipment.py, storage.py (Supabase Storage client),
│   │                           # ai.py (transcribe + extract), voice_draft.py (normalise),
│   │                           # notifications.py (event fan-out), presentation.py
│   │                           # (viewer_role / next_action), order_extras.py
│   │                           # (pickup details, receipt, issues), pilot_feedback.py
│   │                           # (feedback authoring + the read-only support desk),
│   │                           # payments.py, delivery_ops.py (quotes + proof), moderation.py,
│   │                           # farms.py, activities.py, harvest.py, worker_cases.py
│   │                           # (worker support cases) and wages.py (earnings + hourly pay)
│   └── api/
│       ├── deps.py             # get_current_user, CurrentUser, require_roles, require_any_role
│       └── v1/                 # auth.py, users.py, listings.py, orders.py, warehouses.py,
│                               # hiring.py, equipment.py, posts.py, ai.py, notifications.py,
│                               # order_extras.py (pickup details, receipt, issues),
│                               # pilot_feedback.py (/feedback, /support), payments.py,
│                               # delivery.py (quotes, proof), moderation.py, farms.py,
│                               # activities.py, harvest.py, worker_account.py
│                               # (invitations, availability, my-work, dashboard,
│                               # earnings, worker cases)
└── tests/                      # conftest.py, test_auth.py, test_config.py, test_deploy_guard.py,
                                # test_listings.py, test_orders.py, test_warehouses.py,
                                # test_hiring.py, test_equipment.py, test_posts.py,
                                # test_voice_draft.py, test_notifications_and_idempotency.py,
                                # test_order_extras.py (Phase 8A), test_pilot_feedback.py (9),
                                # test_payments.py (10), test_delivery_ops.py (11),
                                # test_moderation.py (12), test_farms.py (13),
                                # test_activities.py (14), test_harvest.py +
                                # test_harvest_listings.py (15), test_worker_account.py
                                # (Worker Account: invitations, availability, earnings, cases)
```

---

## What is in Phase 5A — warehouse listings and storage bookings

| Area | Delivered |
| --- | --- |
| Database | Migration `0004_warehouses_and_bookings` → `warehouses`, `warehouse_bookings` |
| Listings | Operators create/edit their own warehouses: name, district, storage type (dry/cold), capacity_kg, rate per kg per day, active flag |
| Browsing | Farmers, buyers and retailers browse **active** warehouses, filtered by district and storage type |
| Requesting | Quantity in kg + start/end dates; the daily rate and total are snapshotted at request time |
| Capacity | Measured as **peak concurrent occupancy** of confirmed bookings, not the sum across dates |
| Confirmation | Operator only; locks the warehouse row, so concurrent confirmations cannot overbook. `409` when the period doesn't fit |
| Cancellation | Requester or operator, **before the start date**; releases capacity. Repeats are `409` and change nothing |
| Capacity edits | A new capacity may not fall below the peak concurrent amount already confirmed |

### Half-open dates and concurrent occupancy

A booking runs **`[start_date, end_date)`** — start inclusive, end exclusive. So
`2026-12-01 → 2026-12-08` is **7 nights**, and `[12-01, 12-02)` followed by `[12-02, 12-03)`
touch but do **not** overlap.

Capacity is the peak, not the total. In a **500 kg** warehouse, two **300 kg** bookings on
consecutive non-overlapping days have a peak of 300 kg, so **200 kg stays free on every
day**. `GET /api/v1/warehouses/{id}?start_date=…&end_date=…` returns the day-by-day
summary (`occupied_kg` / `free_kg` per day plus the window peak).

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v1/warehouses` | farmer / buyer / retailer | Browse active warehouses (`?district=`, `?storage_type=dry\|cold`) |
| `GET` | `/api/v1/warehouses/{id}` | farmer / buyer / retailer | Warehouse + occupancy summary (`?start_date=`, `?end_date=`) |
| `POST` | `/api/v1/warehouses` | warehouse_operator | Publish a storage listing |
| `GET` | `/api/v1/warehouses/mine/manage` | warehouse_operator | Own warehouses |
| `PATCH` | `/api/v1/warehouses/{id}` | owning operator | Edit listing / capacity / active flag |
| `POST` | `/api/v1/warehouse-bookings` | farmer / buyer / retailer | Request storage |
| `GET` | `/api/v1/warehouse-bookings/mine` | farmer / buyer / retailer | Own bookings (`?status=`) |
| `GET` | `/api/v1/warehouse-bookings/operator` | warehouse_operator | Requests for own warehouses (`?status=`, `?warehouse_id=`) |
| `GET` | `/api/v1/warehouse-bookings/{id}` | requester or owning operator | Single booking |
| `POST` | `/api/v1/warehouse-bookings/{id}/confirm` | owning operator | Reserve capacity (`409` if it doesn't fit) |
| `POST` | `/api/v1/warehouse-bookings/{id}/cancel` | requester or owning operator | Cancel before the start date |

Statuses: `requested → confirmed`, or `requested|confirmed → cancelled`. Confirm and
cancel are **idempotent in effect**: a repeated confirm returns the booking unchanged
without reserving twice; a repeated cancel returns `409` and releases nothing more.

### Worked example

```bash
# Operator publishes a 500 kg cold store at 0.75 INR/kg/day
curl -s -X POST http://localhost:8000/api/v1/warehouses \
  -H "Authorization: Bearer $OPERATOR" -H 'Content-Type: application/json' \
  -d '{"name":"Smoke Cold","district":"Nashik","storage_type":"cold",
       "capacity_kg":"500","rate_per_kg_per_day":"0.75"}'

# Farmer requests 300 kg for 4 nights -> total snapshotted: 300 x 0.75 x 4 = 900.00
curl -s -X POST http://localhost:8000/api/v1/warehouse-bookings \
  -H "Authorization: Bearer $FARMER" -H 'Content-Type: application/json' \
  -d '{"warehouse_id":1,"quantity_kg":"300",
       "start_date":"2026-12-01","end_date":"2026-12-05"}'

# Operator confirms -> capacity reserved (200 kg free each day)
curl -s -X POST http://localhost:8000/api/v1/warehouse-bookings/1/confirm \
  -H "Authorization: Bearer $OPERATOR"

# A second overlapping 300 kg request cannot be confirmed -> 409
# "Not enough capacity: only 200 kg is free during this period out of 500 kg…"
```

---

## What is in Phase 5B — worker profiles and job hiring

| Area | Delivered |
| --- | --- |
| Database | Migration `0005_workers_and_jobs` → `worker_profiles`, `jobs`, `job_applications` |
| Profiles | Workers set district, skills (normalised slugs) and expected daily rate (INR) |
| Jobs | Farmers and warehouse operators publish title, description, district, required skill, work dates, positions and offered daily rate |
| Applications | Workers search open jobs by district and skill and apply; **one application per worker per job** enforced by a DB unique constraint; the offered rate and dates are snapshotted |
| Hiring | Job owner only; job capacity **and** worker availability checked in one transaction under a consistent lock order |
| Withdraw / cancel | Workers withdraw pending applications; employer or hired worker cancels a hire before the start date, releasing the position exactly once |
| Closing | Closing a job stops new applications and hiring; existing hires stay visible |

### Work dates are half-open

A job runs **`[start_date, end_date)`** — the start day is the first day worked, the end day
is **not** worked. `2026-12-05 → 2026-12-12` is **7 work days**. Consequently a job ending on
12-12 and one starting on 12-12 are **adjacent, not overlapping**, and a worker can be hired
for both.

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `PUT` / `PATCH` | `/api/v1/workers/me/profile` | worker | Create/replace or partially update your profile |
| `GET` | `/api/v1/workers/me/profile` | worker | Your profile (`404` if none yet) |
| `GET` | `/api/v1/workers` | farmer, warehouse_operator | Browse available workers (`?district=`, `?skill=`) |
| `POST` | `/api/v1/jobs` | farmer, warehouse_operator | Publish a job |
| `GET` | `/api/v1/jobs/mine` | employer | Jobs you published (with `hired_count`, `remaining_positions`) |
| `POST` | `/api/v1/jobs/{id}/close` | job owner | Stop applications and hiring |
| `GET` | `/api/v1/jobs/{id}/applicants` | job owner | Review applicants (`?status=`) |
| `GET` | `/api/v1/jobs/{id}/hires` | job owner | Active hires (kept after close) |
| `GET` | `/api/v1/jobs` | worker | Search open jobs (`?district=`, `?skill=`) |
| `POST` | `/api/v1/jobs/{id}/applications` | worker | Apply (`409` on duplicate) |
| `GET` | `/api/v1/applications/mine` | worker | Your applications and their status |
| `POST` | `/api/v1/applications/{id}/hire` | job owner | Hire (`409` when full, closed, or worker already booked) |
| `POST` | `/api/v1/applications/{id}/reject` | job owner | Reject an applicant |
| `POST` | `/api/v1/applications/{id}/withdraw` | the worker | Withdraw a pending application |
| `POST` | `/api/v1/applications/{id}/cancel-hire` | job owner or hired worker | Cancel before the start date |
| `GET` | `/api/v1/applications/{id}` | worker or job owner | One application |

Statuses: application `applied → hired | rejected | withdrawn`.

### Lock ordering — how double-booking is prevented

Hiring must answer two questions atomically: *is there a free position?* and *is this
worker free on these dates?* Every multi-row operation therefore locks in the **same global
order**:

1. `users` rows, **ascending id** (the worker, and the employer)
2. the `jobs` row

Two employers hiring the same worker serialise on the worker's user row; two applicants for
the last position serialise on the job row. Cancellation takes the same path, so a cancel
racing a hire cannot interleave. No lock is taken on `job_applications` before this order,
which avoids lock-order inversion.

### Worked example

```bash
# Worker profile
curl -s -X PUT http://localhost:8000/api/v1/workers/me/profile \
  -H "Authorization: Bearer $WORKER" -H 'Content-Type: application/json' \
  -d '{"display_name":"Ravi Patil","district":"Nashik",
       "skills":["harvesting","tractor_driving"],"expected_daily_rate":"450.00"}'

# Employer publishes 1 position, 5 work days, 450 INR/day
curl -s -X POST http://localhost:8000/api/v1/jobs \
  -H "Authorization: Bearer $FARMER" -H 'Content-Type: application/json' \
  -d '{"title":"Onion harvest crew","description":"North field, tools provided.",
       "district":"Nashik","required_skill":"harvesting",
       "start_date":"2026-12-05","end_date":"2026-12-10",
       "workers_needed":1,"offered_daily_rate":"450.00"}'

# Worker applies -> terms snapshotted
curl -s -X POST http://localhost:8000/api/v1/jobs/1/applications \
  -H "Authorization: Bearer $WORKER" -H 'Content-Type: application/json' \
  -d '{"message":"5 years of harvesting experience."}'

# Employer hires -> 200; a second applicant for the filled position -> 409
curl -s -X POST http://localhost:8000/api/v1/applications/1/hire -H "Authorization: Bearer $FARMER"
```

---

## What is in Phase 5C — equipment listings and rentals

| Area | Delivered |
| --- | --- |
| Database | Migration `0006_equipment_rentals` → `equipment`, `equipment_rentals` |
| Listings | One listing per physical machine: name, type, district, daily rate (INR), status (`active` / `paused`) |
| Search | Farmers search active machines by type, district and rental dates; unavailable machines are excluded |
| Availability | Per-machine booked date ranges for a window — **date ranges only, never other renters' details** |
| Requesting | Saves dates, daily rate and total as a quote; pending requests leave the calendar free |
| Confirmation | Owner only; locks the machine row and rejects overlapping confirmed rentals in the same transaction |
| Cancellation | Owner or renter, before the start date, releasing the dates exactly once |
| Pausing | Blocks new requests and confirmations; existing confirmations stay visible |

### Dates are half-open and rentals are exclusive

Each listing is **one machine**, so confirmed rentals never overlap. Ranges are
`[start_date, end_date)`: a rental may **start on the day the previous one ends**.

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v1/equipment/types` | anyone | Supported equipment types |
| `GET` | `/api/v1/equipment` | farmer | Search (`?equipment_type=`, `?district=`, `?start_date=`, `?end_date=`) |
| `GET` | `/api/v1/equipment/{id}` | farmer | Machine + availability for a window |
| `POST` | `/api/v1/equipment` | equipment_owner | Publish a machine |
| `GET` | `/api/v1/equipment/mine/manage` | equipment_owner | Own machines |
| `PATCH` | `/api/v1/equipment/{id}` | owning owner | Edit details or pause/reactivate |
| `GET` | `/api/v1/equipment/{id}/calendar` | owning owner | Booked date ranges |
| `POST` | `/api/v1/equipment-rentals` | farmer | Request a rental (quote snapshot) |
| `GET` | `/api/v1/equipment-rentals/mine` | farmer | Own rentals (`?status=`) |
| `GET` | `/api/v1/equipment-rentals/owner` | equipment_owner | Requests for own machines |
| `GET` | `/api/v1/equipment-rentals/{id}` | renter or owning owner | One rental |
| `POST` | `/api/v1/equipment-rentals/{id}/confirm` | owning owner | Confirm (`409` when dates are taken / paused) |
| `POST` | `/api/v1/equipment-rentals/{id}/cancel` | renter or owning owner | Cancel before the start date |

Statuses: `requested → confirmed`, or `requested|confirmed → cancelled`.

### Locking

One lock covers every decision for a machine: `SELECT ... FOR UPDATE` on the
**equipment** row, taken first by confirmation, cancellation, **and** pause/reactivate.
That is what makes two concurrent confirmations for overlapping dates yield one `200`
and one `409`, and why a pause cannot race a confirmation. The overlap query itself uses
half-open comparison (`start < :end AND end > :start`).

### Worked example

```bash
# Owner publishes a tractor at 1200 INR/day
curl -s -X POST http://localhost:8000/api/v1/equipment \
  -H "Authorization: Bearer $OWNER" -H 'Content-Type: application/json' \
  -d '{"name":"Mahindra 575 DI","equipment_type":"tractor",
       "district":"Nashik","daily_rate":"1200.00"}'

# Farmer requests 4 days -> quote snapshotted (4 x 1200 = 4800.00)
curl -s -X POST http://localhost:8000/api/v1/equipment-rentals \
  -H "Authorization: Bearer $FARMER" -H 'Content-Type: application/json' \
  -d '{"equipment_id":1,"start_date":"2026-12-05","end_date":"2026-12-09"}'

# Owner confirms -> dates reserved; a second overlapping request -> 409
curl -s -X POST http://localhost:8000/api/v1/equipment-rentals/1/confirm \
  -H "Authorization: Bearer $OWNER"
```

---

## What is in Phase 5D — farming posts and in-app video

| Area | Delivered |
| --- | --- |
| Database | Migration `0007_farming_posts` → `farming_posts` |
| Authors | **All eight roles** can author posts; the Content Creator dashboard links to the same editor |
| Project types | `text` (body), `video` (caption + one MP4) and `photo` (caption + one JPEG/PNG/WebP image) |
| Fields | title, category, language, author, `draft`/`published`, publication timestamp |
| Feed | Published posts for any signed-in user, with title search, category/language filters and a `kind` filter (`text` / `photo` / `video`; omitted returns all) |
| Drafts | Visible only to the author (404 to everyone else); author preview includes a signed playback or image link |
| Video upload | Signed Supabase Storage URL for a **server-generated** path; the browser PUTs the file directly |
| Photo upload | Same signed flow into a **dedicated private bucket**, signed via the same server-side pattern |
| Verification | Server checks the stored object exists, is within its size limit, has an allowed MIME type, and really is that format (MP4, JPEG, PNG or WebP) before marking it ready |
| Publishing | A video or photo post cannot be published until its upload is verified |
| Playback / image | Short-lived signed URL; video uses inline `<video controls>`, photo an `<img>` |
| Unpublishing | Removes it from the feed and stops issuing new media links; existing links expire on their TTL |

### Video storage setup

Videos live in a **private** Supabase Storage bucket. The service-role key stays on the
server and is used only to sign URLs.

1. **Create the bucket** (Dashboard → Storage → New bucket, or the Storage API):
   name `krishima-videos`, **private**, file size limit **25 MB**, allowed MIME type
   `video/mp4`.
2. **Configure the backend** in `backend/.env`:

   ```dotenv
   SUPABASE_URL=https://<project-ref>.supabase.co
   SUPABASE_SERVICE_ROLE_KEY=<service-role-key>   # server only, never in the browser
   SUPABASE_STORAGE_BUCKET=krishima-videos
   VIDEO_MAX_BYTES=26214400                       # 25 MB
   VIDEO_UPLOAD_URL_TTL_SECONDS=600
   VIDEO_PLAYBACK_URL_TTL_SECONDS=300
   ```

   The service-role key is read only by `app/services/storage.py`. It is **never** sent to
   the browser; the frontend receives only short-lived signed URLs.

   > Without these values the API still runs: video endpoints return `503 Video storage is
   > not configured`, and text posts work normally.

### Photo storage setup

Photo posts live in **their own private bucket**, separate from video, so an image-only policy
can never be applied to an MP4 by mistake. The service-role key stays on the server.

1. **Create the bucket** — name `krishima-post-photos`, **private**, file size limit **8 MB**,
   allowed MIME types `image/jpeg`, `image/png`, `image/webp`.
2. **Configure** in `backend/.env`:

   ```dotenv
   SUPABASE_POST_PHOTO_BUCKET=krishima-post-photos
   POST_PHOTO_MAX_BYTES=8388608        # 8 MB
   POST_PHOTO_URL_TTL_SECONDS=300
   ```

   > Without `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY`, photo endpoints return
   > `503 Photo storage is not configured`; text and video keep working.

3. **Object layout**: `posts/{post_id}/{server_generated_name}.jpg`. The path is chosen by
   the server; a re-upload or post deletion removes the previous object.

3. **Object layout**: `posts/{post_id}/{server_generated_name}.mp4`. The path is chosen by
   the server so a client can never decide where it writes. Re-uploading or deleting a
   post removes the previous object.

### Upload and playback flow

```
browser                     FastAPI                        Supabase Storage
   |  POST /posts                |                                  |
   |--------------------------->|  create draft row                |
   |  POST /posts/{id}/video/upload-url                             |
   |--------------------------->|  sign upload (server picks path) |
   |<--- {upload_url, path, max_bytes}                             |
   |  PUT upload_url (file, progress) ---------------------------->|
   |  POST /posts/{id}/video/verify                                |
   |--------------------------->|  list object -> size + mime      |
   |                            |  read head -> ftyp check ------->|
   |<--- {upload_status: ready}                                    |
   |  POST /posts/{id}/publish  |                                  |
   |--------------------------->|  refuses unless upload is ready  |
   |  GET  /posts/{id}/playback-url                                |
   |<--- signed URL (300 s)      |  sign playback ----------------->|
```

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v1/posts` | any signed-in | Feed (`?q=`, `?category=`, `?language=`, `?kind=text\|photo\|video`) |
| `GET` | `/api/v1/posts/categories` | anyone | Category catalogue |
| `GET` | `/api/v1/posts/languages` | anyone | Language catalogue |
| `GET` | `/api/v1/posts/mine` | any signed-in | Own posts, drafts included (`?status=`) |
| `GET` | `/api/v1/posts/{id}` | author, or anyone if published | Post (`?preview=true` for the author's draft preview) |
| `POST` | `/api/v1/posts` | any signed-in | Create a draft |
| `PATCH` | `/api/v1/posts/{id}` | author | Edit |
| `DELETE` | `/api/v1/posts/{id}` | author | Delete the post and its video |
| `POST` | `/api/v1/posts/{id}/publish` | author | Publish (`409` if a video or photo is unverified) |
| `POST` | `/api/v1/posts/{id}/unpublish` | author | Back to draft |
| `POST` | `/api/v1/posts/{id}/video/upload-url` | author | Signed upload URL for a server-chosen path |
| `POST` | `/api/v1/posts/{id}/video/verify` | author | Verify size/format and mark ready |
| `GET` | `/api/v1/posts/{id}/playback-url` | author, or anyone if published | Short-lived signed playback URL |
| `POST` | `/api/v1/posts/{id}/photo/upload-url` | author | Signed upload URL into the photo bucket (server-chosen path) |
| `POST` | `/api/v1/posts/{id}/photo/verify` | author | Verify size and real image format, then mark ready |
| `GET` | `/api/v1/posts/{id}/image-url` | author, or anyone if published | Short-lived signed image read URL |

### Upload rules

- One MP4 per video post, **25 MB** maximum (`VIDEO_MAX_BYTES`).
- One image per photo post, **8 MB** maximum (`POST_PHOTO_MAX_BYTES`); JPEG, PNG or WebP only.
- The declared type and the file's real header must agree: the API sniffs the bytes and
  rejects a text file renamed `.png`, or a JPEG declared as PNG (`422`).
- The stored object must exist for either kind; a missing object is `422`.
- A failed verification sets `upload_status = rejected`, which blocks publishing until a new
  upload is verified.

---

## What is in Phase 6A — Hindi voice-to-listing draft

| Area | Delivered |
| --- | --- |
| Endpoint | `POST /api/v1/ai/listing-draft` — **farmer only**, multipart audio upload |
| Limits | Configurable `VOICE_MAX_SECONDS` (default **60**) and `VOICE_MAX_BYTES` (default **10 MB**) |
| Access | Validation | Pure-Python checks for size, container (WAV/MP3/M4A/OGG/WebM) and header before the clip leaves the server |
| Transcription | Configurable provider; defaults to an OpenAI-compatible API (`whisper-1`) for Hindi / Hinglish |
| Extraction | `gpt-4o-mini` (configurable) turns the transcript into crop, grade, quantity, unit, price, district, pickup date |
| Normalisation | Crop/district matched against the Phase 2 catalogues, kg/quintal → kg, per-quintal price → per kg, all `Decimal` |
| Suggestions only | **No listing is created.** Publishing still goes through `POST /api/v1/listings` after the farmer reviews |
| Ambiguity | Missing or unclear fields are returned in `missing_fields` / `ambiguous_fields` for the farmer to resolve |
| Cleanup | The temporary audio file is deleted after processing, in a `finally` block |

### Conversion rules

- `20 quintal` → **2000 kg**; a stated kg quantity is kept as-is.
- `₹2,400 per quintal` → **₹24.00 / kg** (per-quintal prices are divided by 100).
- A price with **no stated unit**, or a pickup date that is a relative phrase ("agle hafte"),
  is **flagged** rather than guessed — the farmer sees the field highlighted and edits it.
- Anything the model could not infer is listed in `missing_fields`.

### AI configuration

Add these to `backend/.env` (all have defaults; see `.env.example`):

```dotenv
AI_PROVIDER=openai                 # openai | fake
AI_API_KEY=<provider key>          # server only — never sent to the browser
AI_API_BASE_URL=https://api.openai.com/v1
AI_TRANSCRIBE_MODEL=whisper-1
AI_EXTRACT_MODEL=gpt-4o-mini
AI_TIMEOUT_SECONDS=30
VOICE_MAX_SECONDS=60
VOICE_MAX_BYTES=10485760            # 10 MB
```

> Set `AI_PROVIDER=fake` (no key needed) to run the deterministic stub used by the
> automated tests and `stub_ai_server.py`, which serves the same contract on port 9000.

> Without `AI_API_KEY` the app still runs; the endpoint returns **503** with an
> actionable message and the farmer can keep entering the listing manually.
> Never place the key in the frontend or in git.

### Endpoint

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/v1/ai/listing-draft` | farmer | Upload a short clip (`multipart/form-data`, field `audio`) → transcript + suggested fields |

Response (abridged):

```json
{
  "transcript": "नाशिक में दो सौ क्विंटल प्याज, दो हजार चार सौ रुपये क्विंटल",
  "suggested": {
    "crop": "onion", "grade": "A", "quantity_kg": "2000.000",
    "input_quantity": "20.000", "input_unit": "quintal",
    "price_per_kg": "24.00", "district": "Nashik", "pickup_date": "2026-12-15"
  },
  "missing_fields": ["pickup_date"],
  "ambiguous_fields": [{ "field": "price_per_kg", "reason": "Unit not stated" }]
}
```

Status codes: `403` non-farmer, `413` clip over 10 MB, `422` unsupported or unreadable
container / clip longer than 60 s, `503` provider not configured or unavailable.

### Frontend

The listing form has a **Record voice** button:

- record → **stop** → replay → **use this recording** or re-record;
- the transcript and the filled fields are shown; missing fields are highlighted;
- every value stays editable, and manual entry works even if the mic or the AI fails.

| Situation | What the farmer sees |
| --- | --- |
| Mic permission denied | "Microphone access was blocked… you can still type the listing." |
| Unsupported file | "That file isn't supported. Use WAV, MP3, M4A, OGG or WebM." |
| Clip too large | "That recording is too large (over 10 MB). Record a shorter clip." |
| Provider failure / timeout | "The transcription service is unavailable. Please try again." — retry stays available |

### Worked example

```bash
# Farmer sends a Hindi clip; nothing is published by this call
curl -s -X POST http://localhost:8000/api/v1/ai/listing-draft \
  -H "Authorization: Bearer $FARMER" \
  -F audio=@hindi-voice.wav

# Review the draft, adjust the pickup date, then publish through the normal endpoint
curl -s -X POST http://localhost:8000/api/v1/listings \
  -H "Authorization: Bearer $FARMER" -H 'Content-Type: application/json' \
  -d '{"crop":"onion","grade":"A","quantity":"2000","unit":"kg",
       "price_per_kg":"24.00","district":"Nashik","pickup_date":"2026-12-15"}'
```

Verified that generating a draft creates **zero listings** — the draft endpoint is
read-only with respect to `crop_listings`.

---

## What is in Phase 7A — mobile pilot UX and order operations

Reuses the existing accounts, role switching, order state machine, and Supabase
PostgreSQL setup. Nothing in Phases 1–6 was replaced; the additions are lossless.

| Area | Delivered |
| --- | --- |
| Migration | `0008_notifications` — `notifications` table; `orders.grade`, `orders.idempotency_key` |
| Idempotent ordering | `POST /api/v1/orders` accepts `idempotency_key` (8–64 printable ASCII chars), unique **per buyer**; a replay returns the original order with `200` instead of creating a second one |
| Order clarity | Every order carries `grade`, `pickup_date`, `available_kg`, `listing_quantity_kg`, `viewer_role`, `next_action` |
| Notifications | Farmer on new request; buyer on confirmation/cancellation/delivery; transporter on assignment; recipient-only access |
| Farmer attention | `counts` (`pending`, `to_assign`) on `/orders/received`, plus `GET /orders/received/counts` |
| Account directory | `GET /api/v1/users/accounts?role=transporter` so a farmer picks a transporter by name |
| Concurrency fix | Shipment updates now lock **order → shipment** (same order as cancel), and re-read state after the lock |
| Latency | Page listings load shipments/listings in one query each instead of per-order |

### Migration 0008 — upgrade and rollback

```bash
alembic upgrade head        # -> 0008_notifications
alembic current             # 0008_notifications (Phase 7A revision)
alembic check               # No new upgrade operations detected.
alembic downgrade 0007_farming_posts   # drops the table and both columns
alembic upgrade head
```

- `orders.grade` is nullable so rows created before 0008 (and raw test inserts) stay
  valid; every order created through the API snapshots the listing grade.
- `orders.idempotency_key` is nullable; `UNIQUE (buyer_id, idempotency_key)` — Postgres
  treats `NULL`s as distinct, so key-less clients and legacy rows never collide.
- `notifications` has `UNIQUE (user_id, event_key)`; that constraint, not application
  code, is what makes repeating an action unable to notify twice.
- Rollback was exercised on the Supabase dev database (up → down → up, `alembic check`
  clean).

### Idempotent order creation

```bash
KEY=$(python -c 'import uuid; print(uuid.uuid4())')
curl -s -X POST http://localhost:8000/api/v1/orders \
  -H "Authorization: Bearer $BUYER" -H 'Content-Type: application/json' \
  -d "{\"listing_id\":1,\"quantity\":\"500\",\"unit\":\"kg\",\"idempotency_key\":\"$KEY\"}"
# 201 Created  {"id": 12, ...}

# The phone timed out; the app retries with the SAME key
curl -s -X POST http://localhost:8000/api/v1/orders \
  -H "Authorization: Bearer $BUYER" -H 'Content-Type: application/json' \
  -d "{\"listing_id\":1,\"quantity\":\"500\",\"unit\":\"kg\",\"idempotency_key\":\"$KEY\"}"
# 200 OK      {"id": 12, ...}   <- the same order, no second row
```

The replay is checked **before** the listing is re-validated, so a retry still returns
its order even if the listing was closed or the price changed in between. Two requests
bearing the same key but racing each other are resolved by the unique constraint: one
inserts, the other is refused at the database and the client's retry then resolves to
the first order.

`next_action` values (stable strings; the UI localises them):

| Value | Role | Meaning |
| --- | --- | --- |
| `confirm` | farmer | order is `requested` |
| `assign_transporter` | farmer | `confirmed`, no shipment yet |
| `track_delivery` | farmer / buyer | shipment exists and is not delivered/cancelled |
| `await_confirmation` | buyer | `requested`, waiting on the farmer |
| `await_transporter` | buyer | `confirmed`, waiting for a shipment |
| `await_pickup` | transporter | shipment `assigned` |
| `await_delivery` | transporter | shipment `picked_up` / `in_transit` |
| `none` | any | completed, cancelled, delivered |

### Notifications

| Event | Recipient | `kind` |
| --- | --- | --- |
| order requested | farmer | `order_requested` |
| order confirmed | buyer | `order_confirmed` |
| order cancelled | the party that did **not** cancel, plus an assigned transporter | `order_cancelled` |
| shipment delivered → order completed | farmer and buyer | `order_completed` |
| shipment assigned | transporter | `shipment_assigned` |
| shipment picked up / in transit | farmer and buyer | `shipment_status` |

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v1/notifications` | any signed-in | Caller's notifications (`?unread_only=`, paging) + `unread` count |
| `GET` | `/api/v1/notifications/unread-count` | any signed-in | Badge number |
| `GET` | `/api/v1/notifications/{id}` | recipient only | One notification (`404` for everyone else) |
| `POST` | `/api/v1/notifications/{id}/read` | recipient only | Mark read (idempotent) |
| `POST` | `/api/v1/notifications/read-all` | any signed-in | Mark all read |

Notifications are written in the **same transaction** as the state change, and only on
a real transition, so a repeated confirmation (idempotent `200`), a retried request, or a
double status update (second one is `409`) cannot add a duplicate. Access mirrors the
order convention: another account's notification is `404`, never `403`.

### Frontend changes

| Area | What changed |
| --- | --- |
| App shell | Active role shown as a chip in the header; the role menu switches dashboards in one tap; navigation is scoped to the active role (5 links, not 12) |
| Language | Hindi + English for the listing, ordering and delivery flow (labels, buttons, validation errors, statuses, timeline). Choice persists in `localStorage` (`krishima.lang`) and is restored on the next visit; `<html lang>` follows it |
| Farmer | Opens on **incoming requests**; primary action "Sell produce"; attention tiles for *requests to review* and *orders to assign*; per-order next step |
| Buyer / retailer | **Active orders** section first (newest status + next action per order), then filters and history |
| Transporter | Assigned shipments first, each with one large button for the **next valid update**; completed shipments sink below; optimistic step so a tap can't be repeated into a `409` |
| Order screen | Crop, grade, quantity, available/total stock, locked price, produce subtotal, and "transport and other charges: to be agreed separately"; timeline in **India time (IST)**; date-only pickup dates show unchanged (no timezone shift) |
| Notifications UI | Bell with unread badge, list, mark-all-read, and links to the related order (`/orders/:id`) or shipment (`/transporter?shipment=:id`) |
| Weak network | Request values survive a failure, the banner offers **Retry** which resends the *same* values with the *same* idempotency key, and the button is disabled while in flight |
| Tap targets | 44–48 px minimum, `:focus-visible` ring on every control, no horizontal overflow at 360 px or 390 px |

---

## Verification log — Phase 7A

### Backend suite (disposable PostgreSQL)

A throwaway cluster was started with `initdb -D /tmp/krishima-pg/data`, listening only on
a unix socket, with `alembic upgrade head` applied to a `krishima_test` database:

```
324 passed, 1 skipped in ~82 s
```

The skip is the pre-existing live-AI smoke test (no dev key).

Phase 7A adds **25 tests** (`tests/test_notifications_and_idempotency.py`): same key
returns the same order (`201` then `200`), replay after the listing closed, different
keys create different orders, the key is scoped per buyer, no key means no
deduplication, four invalid keys (`422`), a **concurrent double tap creating exactly one
order** on real connections, grade snapshotting and stock reporting, `next_action` across
the whole state machine, grade immutability after a listing edit, notification fan-out
for request/confirm/cancel/assign/status/completion, no duplicate on retried or repeated
actions, transporter notified when their shipment is cancelled, recipient-only access
(`404` + anonymous `401`), mark-read idempotency and unread counts, the account
directory, the full farmer → buyer → transporter journey, and two stale-state
regressions (pickup after cancel, cancel after delivery).

### Concurrency regression found and fixed

Adding notifications to delivery introduced a lock-order inversion: pickup locked the
**shipment** row and then its notification's foreign key took a share lock on the
**order** row, while cancellation locks the order and then the shipment. The race test
`test_concurrent_cancel_and_pickup` intermittently failed. Shipment updates now lock
**order → shipment** (order of the same global ordering as cancel) and re-read the state
after acquiring the lock; `advance_shipment` and `cancel_order` both `refresh()` the row,
because `expire_on_commit=False` sessions kept a stale copy after a lock wait. Ten
consecutive full runs of `tests/test_orders.py` were then clean, and the two new tests
pin the resolution at the API level.

### Frontend

```bash
cd frontend && npm run lint    # no findings
npm run build                  # tsc -b + vite build, OK
```

### Browser checks (Supabase dev, headless Chromium, 360 px and 390 px)

All of the following were driven through the real UI against the Supabase dev database
with three dedicated pilot accounts (farmer #23, buyer #24, transporter #25; passwords
not recorded here):

| Check | Result |
| --- | --- |
| Layout at 360 px and 390 px, farmer / buyer / transporter | No horizontal overflow (`scrollWidth == innerWidth`); role chip, language toggle, bell and nav all fit |
| Farmer dashboard shows requests from another account | `5` on first visit, then `1` after cleanup — counts come from the server, never a plausible stale `0` |
| Farmer: confirm → assign by name → dialog shows "assign a transporter" | `next_action` `confirm` → `assign_transporter` → shipment created |
| Buyer: active orders, latest status, next action | Order visible with grade, ₹/kg price, subtotal and `await_transporter` |
| Transporter: next valid update | `Mark picked up` → `Mark in transit` → `Mark delivered`; after delivery no button, shipment `delivered`, order `completed`, `next_action` `none` |
| Notification links per role | Transporter bell links to `/transporter?shipment=<id>` and opens that card; order notifications open `/orders/<id>` |
| Failed submission + retry | First `POST /orders` aborted at the network layer: values kept, network error shown, **Retry** present; retry sent the **same** key and produced **exactly one** new order; replaying that key returned `200` with the same id and no new row |
| Hindi | Nav, headings, buttons, statuses and validation text render in Hindi; the choice survives a reload; `<html lang="hi">` |
| Cross-account access | Another farmer's confirm → `404`; transporter reading another's shipment → `404`; buyer listing accounts → `403`; another account's notification read/mark-read → `404`, unread count unchanged; anonymous → `401` |
| Console | No console errors and no failed requests attributable to the app in any run (the only failures were the ones deliberately injected) |

Two real UI defects were found and fixed during these checks:

1. **Dev-mode blank dashboard.** `useQuery`'s mount flag was cleared by StrictMode's
   unmount, so every reply was dropped and the farmer screen sat on "Loading…". Requests
   are now deduplicated per key and the flag is never cleared by a remount.
2. **"0 new requests" while loading.** The attention count was computed from an empty
   list during the fetch. Counts now come from the server with the list, so the number is
   either correct or shown as `…`.

### Checks still pending

- **Real-device testing.** Everything above ran in headless Chromium at mobile widths,
  not on an Android/iPhone device with a real SIM and a throttled network.
- **TLS verification against Supabase.** The dev connection is encrypted but not
  verified (`sslmode` not set); `verify-full` + `channel_binding=require` is untested.
- **Notification delivery when the app is closed.** In-app only, polled at 30 s (badge)
  / 15 s (farmer orders); there is no push notification and no test of the app resuming
  after hours in the background.
- **Language coverage for Phase 5 screens.** Storage, hiring, equipment and the Learn
  feed remain English-only; the Hindi dictionary covers the listing → ordering →
  delivery flow as specified.
- **Maps/locations and charge settlement** are out of scope: transport charges are shown
  as "to be agreed separately" until an agreed amount is modelled.

---

## Verification log — Phase 8A

### Backend suite (disposable PostgreSQL)

A fresh throwaway cluster was created for this run
(`initdb -D /tmp/krishima-test-pg/data`, `127.0.0.1:55432`), the full migration chain was
applied, and the suite was run against it:

```
346 passed, 1 skipped in ~99 s
```

The skip is the pre-existing live-AI smoke test (no dev key). Baseline before this phase
was 324 passed, so the count moved by +22.

Migration checks on the disposable cluster:

| Command | Result |
| --- | --- |
| `alembic upgrade head` | `0008_notifications` → `0009_pickup_receipt_issues` |
| `alembic check` | *No new upgrade operations detected* (models and migration agree) |
| `alembic downgrade 0008_notifications` | four tables dropped, notification `CHECK` narrowed |
| `alembic upgrade head` | clean re-apply, `alembic current` → `0009_pickup_receipt_issues (head)` |

Phase 8A adds **22 tests** (`tests/test_order_extras.py`):

| Group | Cases |
| --- | --- |
| Pickup details | Farmer sets them and the **assigned transporter** reads them (on the order and on `GET /shipments/{id}`); the buyer sees the window; editable until pickup then `409`; **another farmer `404`**, buyer/transporter `403` on write, unassigned transporter `404` on read; three validation cases (short address, missing `pickup_to`, window ending before it starts); notifications to transporter **and** buyer, with a **second notification on edit** |
| Receipt | Confirm after delivery (`201`) and `next_action` `confirm_receipt → none`; delivery and receipt stay separate; **three repeated taps → one receipt and one notification**; `409` before delivery; farmer/transporter `403`, another buyer `404`; **two concurrent taps on real connections → exactly one `201`, one `200`, one row, one `confirmed_at`** |
| Issues | Short-quantity report → farmer notified → respond → buyer closes (and close is idempotent); category/shortfall validation (`422` for a shortfall on `quality`, missing shortfall, shortfall ≥ ordered kg, unknown category); **one live issue per order** (identical retry `200`, different report `409`, follow-up allowed after close); order-level access (other buyer `404`, other farmer `404` on respond, buyer `403` on respond, farmer `404` on close, transporter `404` on the thread); `409` on a `requested` order; identical re-response idempotent, different re-response `409`; `issue_counts` on both order lists |
| Journeys | Both brief journeys end to end, plus every new endpoint answering `404` for a non-existent order id |

Two Phase 7A assertions were updated on purpose: after delivery the buyer's
`next_action` is now `confirm_receipt` (not `none`) until the receipt exists. Both tests
now also confirm the receipt and check the action returns to `none`.

### Frontend

```bash
cd frontend
npm run gen:api   # schema.d.ts regenerated from the Phase 8A OpenAPI schema
npm run lint      # no findings
npm run build     # tsc -b + vite build, OK
```

### Supabase dev database

`alembic upgrade head` was applied with `DATABASE_URL` taken from `backend/.env`
(no shell-level override), moving the dev project from `0008_notifications` to
`0009_pickup_receipt_issues`. Afterwards `alembic check` reported no drift, and the four
new tables plus the partial index `uq_order_issues_one_active` and the widened
`ck_notifications_kind_allowed` were confirmed present through SQLAlchemy's inspector.

### Mobile browser checks (390 × 844, headless Chromium, Supabase dev)

Both journeys were driven **through the real UI** with throwaway accounts
(`qa8.farmer`, `qa8.buyer`, `qa8.transporter`, plus `qa8.farmer2` and `qa8.buyer2` for the
cross-account checks). Order #14 (100 kg onion) was seeded through the API up to
`confirmed` with an assigned shipment.

**Journey 1 — pickup → delivery → receipt**

| Step | Result |
| --- | --- |
| Farmer opens the order | Pickup card shows *“Add a pickup time and place so the transporter can find you.”* |
| Farmer fills 16 Dec 09:00 → 12:00 (IST), *“Gate 2, Bhosari mandi, Nashik”*, *“Call on arrival, ask for Ramesh”* | Saved; card shows **`16 Dec, 9:00 am – 12:00 pm IST`** |
| Transporter opens their shipment | Full pickup block: same window, address and contact instructions |
| Transporter advances the shipment | `assigned → picked_up → in_transit → delivered` via the single next-step button |
| Buyer opens the order | `next_action` = **Confirm you received the goods**; **Scheduled pickup** row in the summary |
| Buyer **double-taps** the receipt button | Button disabled while in flight; result: *“You confirmed receipt · 2 Dec, 01:30 pm IST”*; `next_action` → *No action needed* |
| Database | **exactly one** row in `order_receipts` for the order |
| Transporter view afterwards | *“Buyer confirmed receipt · 2 Dec, 01:30 pm IST”*, separate from the `delivered` timeline entry |


**Journey 2 — short quantity → farmer reply → buyer closes**

| Step | Result |
| --- | --- |
| Buyer reports *Short quantity*, 15 kg, *“Only 85 kg arrived instead of 100 kg.”* | Thread appears with status **Open**; the report form disappears (one live issue rule) |
| Farmer dashboard | Bell shows an unread badge; *“Problem reported: onion 100 kg”* |
| Farmer taps the notification | Opens `/orders/14` with the issue thread in view |
| Farmer replies *“Sorry — I will send the missing 15 kg with the next truck.”* | Status **Farmer responded**; the response is shown to both sides |
| Buyer sees the reply and **double-taps** *Close this issue* | Status **Resolved**, with the closed time in IST |
| Database | one `order_issues` row: `short_quantity`, `quantity_short_kg = 15.000`, `responded`, `closed` |

**Cross-account and access checks (browser + API)**

| Check | Result |
| --- | --- |
| Another buyer opens `/orders/14` | **“Order not found”** (`404`) |
| Another farmer opens `/orders/14` | **“Order not found”**, and no pickup edit control |
| Another farmer `PUT` pickup details (API) | `404` |
| Buyer/transporter `PUT` pickup details (API) | `403` |
| Unassigned transporter reads pickup details (API) | `404` |
| Farmer confirms receipt on the buyer's behalf (API) | `403` |
| Another buyer posts an issue / closes someone's issue (API) | `404` |
| Transporter reads the issue thread (API) | `404` |
| Transporter UI | no issue section, no receipt button; sees pickup details and the buyer's confirmation |

**Console**: no errors and no failed requests attributable to the app in any journey.
The only `404`s in the network log are the deliberate cross-account attempts above.

Two defects were found and fixed while verifying:

1. **Stale API process served the old routes.** The browser picked up a `404` on
   `PUT /orders/14/pickup-details` because a server started *before* this phase was
   listening on :8000. Restarted; the route list then contained all six new paths. Not a
   code bug, but it is why the check was rerun from scratch.
2. **Pickup window read “09:00 am”.** `hour: '2-digit'` with `hour12` produced zero-padded
   hours. Switched to `hour: 'numeric'`; the window now reads `9:00 am – 12:00 pm IST`.

One deliberate non-change: the route `/orders/:id` stays gated to buyer/retailer/farmer.
The API answers `403` for a transporter on `GET /orders/{id}` (Phase 3 rule), so the UI gate
was reverted rather than opened up; the transporter's order view is the shipment screen.

All QA accounts, orders, listings, receipts, issues and notifications were deleted from
the dev database afterwards; `order_receipts`, `order_issues` and `order_pickup_details`
are empty on Supabase.

### Checks still pending for Phase 8A

- **Real-device testing** — as before, all browser work was headless at a 390 px viewport.
- **Hindi** — the pickup/receipt/issue screens are English-only (the window itself is
  formatted in IST regardless of UI language).
- **Attachments** — an issue is text-only; there is no photo of damaged produce.
- **Refunds/claims** — an issue records the disagreement and its resolution; no money
  moves, and there is no compensation workflow.

---

## What is in Phase 9 — pilot feedback and the operator support desk

Adds two things on top of Phase 8A and changes nothing that already existed: feedback is
a new table plus five routes, and the support desk is a **read-only** view over that table
and over the existing `order_issues`.

| Area | Delivered |
| --- | --- |
| Migration | `0010_pilot_feedback` → `pilot_feedback` (one row per submission, optional link to one order) |
| Authoring | **Give feedback** from the profile menu on every screen: message, the screen it was sent from (pre-filled with the current route) and optionally one of the caller's **own** orders |
| Access | Author sees only their own list (`/feedback/mine`); the support desk is **configuration, not a role** |
| Operator gate | `SUPPORT_OPERATOR_IDS` (comma-separated user ids); empty = desk closed. An unlisted account gets `403` on every `/support/*` route and the **Support** menu item never renders |
| Desk | Unreviewed-first queue with role / screen / user filters, one-tap **Mark reviewed** (idempotent), a **read-only** list of existing order issues, and queue counts in the header |
| Separated from issues | Reviewing feedback only writes `reviewed_at` / `reviewed_by`; the buyer → farmer → close issue flow is untouched (no respond/close control on the desk) |
| Order link rules | `order_id` must be one the caller is a party to (buyer or owning farmer); anyone else's id and a non-existent id are both `404`, so the API never confirms that an order exists |

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/v1/feedback` | any signed-in | Send feedback (`201`); `404` for an order that is not the caller's |
| `GET` | `/api/v1/feedback/mine` | any signed-in | Own feedback, newest first (`?limit=`, `?offset=`) |
| `GET` | `/api/v1/support/feedback` | configured operator | Desk queue (`?review=unreviewed\|reviewed\|all`, `?role=`, `?screen=`, `?user_id=`, paging); unreviewed first, then newest |
| `POST` | `/api/v1/support/feedback/{id}/review` | configured operator | Mark reviewed (`200`; idempotent — a second call keeps the first timestamp; `404` unknown) |
| `GET` | `/api/v1/support/issues` | configured operator | Existing buyer issues, **read-only** (`?status=open\|responded\|closed`, `?order_id=`) |
| `GET` | `/api/v1/support/counts` | configured operator | `unreviewed_feedback`, `feedback_total`, `open_issues`, `completed_orders` in one round trip |

`GET /api/v1/users/me` now also returns `support: {"is_operator": bool}` so the UI can hide
the menu item — presentation only; the API re-checks the same configuration on every call.

### Validation and rules

- `message` is trimmed and must be **5–2000** characters; `order_id` must be a positive
  integer. All of these are `422`.
- `role` is snapshotted from the author's account when the feedback is written, so it stays
  correct if the person later changes dashboards.
- `reviewed_at` and `reviewed_by` are always written or cleared together (a DB `CHECK`
  backs this), and deleting a reviewer account keeps the feedback (`ON DELETE SET NULL`).
- Deleting an order keeps the feedback and clears only the link (`ON DELETE SET NULL`).
- Anonymous accounts get `401` on feedback and on the desk.

### Configuration

```dotenv
# backend/.env — comma-separated user ids; empty closes the desk
SUPPORT_OPERATOR_IDS=7,12
```

Non-numeric entries fail fast at startup. The API logs at startup whether the desk is open
(`Pilot support desk enabled for N operator account(s)` / `SUPPORT_OPERATOR_IDS is empty —
the pilot support desk is closed to every account until it lists at least one user id.`).
Changing the list needs a restart; removing an id revokes access immediately after it.

> Why not a role: roles are chosen by whoever registers, so a `support` role would let
> anyone grant themselves access to every user's feedback.

### Worked example

```bash
# A buyer describes a problem from /orders, linked to their own order #14
curl -s -X POST http://localhost:8000/api/v1/feedback \
  -H "Authorization: Bearer $BUYER" -H 'Content-Type: application/json' \
  -d '{"message":"I could not find where to change the pickup time.",
       "screen":"/orders/14","order_id":14}'
# 201 {"id":1,"role":"buyer","order_id":14,"reviewed_at":null, ...}

# The operator opens the queue and clears it
curl -s "http://localhost:8000/api/v1/support/feedback?review=unreviewed" \
  -H "Authorization: Bearer $OPERATOR"
curl -s -X POST http://localhost:8000/api/v1/support/feedback/1/review \
  -H "Authorization: Bearer $OPERATOR"
# 200 {"id":1,"reviewed_at":"2026-12-02T14:05:00Z","reviewed_by":7}

# An ordinary account is refused, every time
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8000/api/v1/support/counts \
  -H "Authorization: Bearer $BUYER"     # 403
```

### Frontend

| Screen | What was added |
| --- | --- |
| App menu + every screen | **Give feedback** sheet: message, read-only current screen, optional own-order picker (buyer/retailer accounts only — `/orders/mine` is buyer-only); the text is kept if sending fails, and a sent state confirms delivery. Focus moves into the dialog, **Escape** closes it |
| My feedback (`/feedback`) | The caller's own submissions, newest first, each marked *Reviewed by the pilot team* or *Waiting for review* |
| Support (`/support`) | Operator only: four header counters (unreviewed, open issues, completed orders, feedback total), **Feedback** / **Order issues** tabs, review filters and **Mark reviewed** |
| Route guard | `/support` shows “This page is for the pilot operator only.” instead of a blank screen; the API still decides |
| First-use states | Empty-state copy for the buyer and transporter dashboards added in the same phase |

---

## Verification log — Phase 9

### Backend suite (disposable PostgreSQL)

A throwaway cluster (`127.0.0.1:55432`) migrated through `0010_pilot_feedback`, full suite:

```
363 passed, 1 skipped
```

The skip is the pre-existing live-AI smoke test (no dev key; the live Supabase Storage test
ran). The suite ran clean twice in a row. Baseline after Phase 8A was **346 passed**,
so the count moved by **+17**.

Migration checks on the same cluster:

| Command | Result |
| --- | --- |
| `alembic upgrade head` | `0009_pickup_receipt_issues` → `0010_pilot_feedback` |
| `alembic check` | *No new upgrade operations detected* |
| `alembic downgrade 0009_pickup_receipt_issues` | `pilot_feedback` and its three indexes dropped |
| `alembic upgrade head` | clean re-apply, `alembic current` → `0010_pilot_feedback (head)` |

Phase 9 adds **17 tests** (`tests/test_pilot_feedback.py`, 13 test functions — the
counting check is parametrised over five invalid bodies, so one run covers 17 cases):

| Group | Cases |
| --- | --- |
| Authoring | any signed-in role can send (role snapshotted); linking one of **its own** orders (buyer and the owning farmer); another buyer's order → `404`; a non-existent order → `404` (never `422`); three validation shapes (empty, whitespace, 3 chars, 2001 chars, `order_id=0`) → `422`; anonymous `401` |
| Mine | newest first, scoped to the caller, and another buyer's list never contains it |
| Operator gate | an ordinary account → `403` on all four `/support/*` routes; anonymous → `401`; `users/me` reports `is_operator` from configuration for both |
| Desk | list and totals; unreviewed first then newest; `role`, `screen` and `user_id` filters |
| Review | `200` with `reviewed_by`; a second call keeps the first `reviewed_at`; the reviewed/unreviewed filters agree; unknown id `404` |
| Issues untouched | the desk sees an existing issue; reviewing linked feedback leaves it `open` in both the desk and the buyer's order; the operator cannot respond or close; unknown status filter `422` |
| Counts | one round trip returns `unreviewed_feedback`, `feedback_total` and `completed_orders` (plus `open_issues`) |

### Frontend

```bash
cd frontend
npm run lint     # no findings
npm run build    # tsc -b + vite build, OK
```

`openapi.json` was re-dumped from the running app and compared to the committed copy:
**identical**, so `src/api/schema.d.ts` (and the hand-written aliases in `types.ts`) still
match the server.

### Test-isolation fix found while verifying

`pilot_feedback` references both `users` and `orders`, but it was missing from
`_TRUNCATE_ORDER` in `tests/conftest.py`. The rollback-wrapped `client` fixture hid this;
the concurrency tests (`isolated_client`) truncate for real, and once a feedback row existed
the truncate failed its foreign-key check and any earlier rows survived — enough for the
idempotency tests to collide on `uq_orders_buyer_idempotency_key` on a second run. The table
is now truncated first, and two consecutive full runs are clean.

### Mobile browser checks (390 × 844 and 1280 px, headless Chromium)

Driven against a **local scratch API** (port 8010, `SUPPORT_OPERATOR_IDS` set to the
operator account) and a Vite dev server proxied to it, with three throwaway accounts
(`qa9.*` buyer, farmer, operator) and three seeded feedback entries. Every check below was
done through the real UI; the dev database was not used.

| Step | Result |
| --- | --- |
| Buyer opens the profile menu | **Give feedback** and **My feedback** are there; **Support** is **not** (not an operator) |
| Buyer sends feedback from `/market` | Sheet pre-fills the screen (`/market`) and offers only the caller's own orders; *“Thank you — your feedback was sent to the pilot team.”* |
| Buyer opens **My feedback** | The new entry on top with its screen and *Waiting for review* |
| Buyer opens `/support` directly | *“This page is for the pilot operator only.”* — no data shown |
| Farmer opens the sheet | No order picker and **no failed requests** (the sheet no longer probes the buyer-only `/orders/mine`) |
| Operator menu | **🛟 Support** is the only extra item |
| Operator desk, first load | Header `4 Unreviewed · 0 Open issues · 6 Completed orders · 9 Feedback total`; 4 unreviewed rows, oldest at the bottom |
| Operator taps **Mark reviewed** on the oldest | `4 → 3` in the header, the row gets *Reviewed <time> IST*, the list is unchanged otherwise |
| **Reviewed** filter / **All** filter | 5 reviewed rows each with a badge and no button; *All* shows 4 unreviewed first, then 5 reviewed |
| **Order issues** tab | Read-only hint, status filters, *Nothing here* — no respond/close control anywhere |
| Layout | No horizontal overflow at 390 px (sheet and header) or 1280 px (desk with three-line feedback) |
| Escape on the sheet | Closes the dialog |
| Console | No console errors and no failed requests in any flow |

Two defects were found and fixed while verifying:

1. **A `403` on every feedback open for non-buyers.** The sheet asked for `/orders/mine`
   to fill the order picker, but that route is buyer/retailer only, so farmers,
   transporters and operators got a failed request each time. The picker is now fetched
   only for accounts that hold buyer or retailer, and hidden for everyone else.
2. **The sheet ignored Escape and never took focus.** It is now a proper dialog: focus
   moves into the panel on open, Escape closes it, and focus returns to where it was.

### Checks still pending for Phase 9

- **Real-device testing** — as before, browser checks are headless; the 390 px layout was
  checked, not a physical handset with a soft keyboard open on the sheet.
- **Language** — feedback and support screens are English-only, like Phases 5–9.
- **Notification of new feedback** — none: the operator sees it by opening the desk; there is
  no push or email to the pilot team.
- **Attachments and replies** — feedback is text only; the operator cannot write back to the
  author through the app.

---

## What is in Phase 10 — manual payment tracking

Delivery charges are agreed offline; this phase records the money movement so both sides see
the same state. **No payment gateway and no money moves** — the farmer sets the delivery
charge, the buyer records how they paid, and the farmer confirms receipt.

| Area | Delivered |
| --- | --- |
| Migration | `0011_order_payments` → `order_payments`, `order_payment_events` (one payment row per order, an append-only event log) |
| Delivery charge | Owning farmer sets the delivery charge in INR; the buyer's total is `produce + delivery` and is shown before paying |
| Buyer submits | Method (`upi`, `bank_transfer`, `cash`, `other`), a reference, and the **expected total** they are looking at |
| Stale total | A submitted `expected_total` that no longer matches answers **`409`** rather than recording a wrong amount |
| Farmer confirms | Only the owning farmer marks the payment received; a repeated confirm returns the first confirmation with **`200`** |
| Idempotency | An exact retry of a submission returns the same row with **`200`**; no duplicate payment |
| next_action | `submit_payment` (buyer, still `unpaid`) / `confirm_payment` (farmer, `payment_sent`) / `await_payment` (farmer, unpaid) are derived server-side |
| Reconciliation | `GET /api/v1/support/payments/reconciliation` lists legacy payments recorded while the delivery charge was still pending — **read-only**, operator only |

Payment status: `unpaid → payment_sent → paid`. Every transition writes an
`order_payment_events` row with the actor.

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v1/orders/{id}/payment` | buyer or owning farmer | Payment state + expected total |
| `PUT` | `/api/v1/orders/{id}/payment/charge` | owning farmer | Set the delivery charge (idempotent) |
| `POST` | `/api/v1/orders/{id}/payment` | buyer | Record how the buyer paid (`409` on a stale `expected_total`) |
| `POST` | `/api/v1/orders/{id}/payment/confirm` | owning farmer | Mark the payment received (idempotent) |
| `GET` | `/api/v1/support/payments/reconciliation` | configured operator | Read-only legacy-payment review |

---

## What is in Phase 11 — transport quotes and delivery proof

On top of the Phase 3 shipment flow, the transporter can quote a trip charge and attach a
photo when marking the goods delivered.

| Area | Delivered |
| --- | --- |
| Migration | `0012_trip_quotes_delivery_proof` → `shipment_quotes`, `shipment_delivery_proofs` |
| Quotes | The assigned transporter submits an amount (INR) + optional note per shipment; the farmer accepts or declines |
| Idempotent quote | Re-submitting the same amount while a quote is open returns **`200`** with the same quote |
| One open quote | Only one open quote per shipment; a decided or superseded quote can no longer be acted on |
| Proof upload | `POST /shipments/{id}/proof/upload-url` signs a **server-chosen** path under `proofs/{order}/{shipment}/…`; the browser PUTs directly to storage |
| Proof verification | On `delivered`, the API re-checks the stored object exists, is a JPEG/PNG within the size limit, and that the path belongs to this order (`422` otherwise) |
| Proof read | `GET /orders/{id}/proof` returns the proof metadata (both trading parties); the transporter sees it on the shipment |

> As with Phase 5D video, proof storage needs `SUPABASE_*` configuration. Without it the
> upload endpoints answer `503`, and delivery can still be marked with a note alone.

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v1/orders/{id}/quote` | buyer or owning farmer | Quotes for the order's shipment |
| `POST` | `/api/v1/shipments/{id}/quote` | assigned transporter | Submit a trip quote (idempotent on an exact retry) |
| `POST` | `/api/v1/quotes/{id}/accept` | owning farmer | Accept a quote |
| `POST` | `/api/v1/quotes/{id}/decline` | owning farmer | Decline a quote |
| `POST` | `/api/v1/shipments/{id}/proof/upload-url` | assigned transporter | Signed upload URL for the delivery photo |
| `GET` | `/api/v1/orders/{id}/proof` | buyer or owning farmer | The delivery proof, if any |

Quote status: `quoted → accepted | declined | superseded`. A revised quote marks the
previous open quote `superseded`. The proof fields (`delivery_note`, `proof_storage_path`)
travel on `PATCH /shipments/{id}/status` when the transporter marks the shipment `delivered`.

---

## What is in Phase 12 — reporting and moderation

Any signed-in account can report a published post; a **configured moderator** reviews and
hides or dismisses. Like the Phase 9 support desk, moderation is **configuration, not a
role** — roles are self-chosen at registration, so a role would let anyone grant themselves
moderator powers.

| Area | Delivered |
| --- | --- |
| Migration | `0013_post_moderation` → `post_reports`, `post_moderation_actions` |
| Reporting | `POST /posts/{id}/report` with a reason (+ optional note); a repeated identical report answers **`200`** with the same report |
| One live report | One open report per reporter per post; a different report for the same post answers **`409`** |
| Operator gate | `MODERATOR_USER_IDS` (comma-separated ids); empty = moderation closed. Unlisted accounts get **`403`** on every `/moderation/*` route and the **Moderation** menu item never renders |
| Hide / restore | Hiding removes the post from the feed; restoring brings it back. Every action writes an audit row (moderator, reason, time) |
| Separation | Reporting a post is open to all; only the moderator list can act on reports |

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/v1/posts/{id}/report` | any signed-in | Report a published post |
| `GET` | `/api/v1/moderation/reports` | configured moderator | Report queue (`?status=`, `?post_id=`) |
| `POST` | `/api/v1/moderation/reports/{id}/dismiss` | configured moderator | Dismiss a report |
| `POST` | `/api/v1/moderation/posts/{id}/hide` | configured moderator | Hide a post (`?reason=`) |
| `POST` | `/api/v1/moderation/posts/{id}/restore` | configured moderator | Restore a hidden post |

---

## What is in Phase 13 — farms and crop cycles

Before this phase the marketplace knew nothing about where produce came from. A farmer now
keeps their land and their crops in the app, and every later harvest is attached to a cycle.

| Area | Delivered |
| --- | --- |
| Migrations | `0014_farms_crops` → `farms`, `crop_cycles` |
| Farms | Name, village, district, area in **acres or hectares**; canonical acres stored alongside the typed value (1 ha = 2.47105 ac) |
| Crop cycles | Crop, variety, sowing date, expected and actual harvest date, area, status `planned → growing → harvested` |
| Land rule | A farm's *used* area is every cycle that is not harvested. A new cycle must fit the free acres; a farm can never shrink below what is under live crops |
| Harvesting | Marking a cycle harvested records the real date (defaults to today); a harvested cycle can never move back |
| Ownership | Another farmer's farm or cycle answers **404**, never 403 |

Mutations and cycle creation lock the **farm row**, so the land-fit check and the write are
one atomic decision. The UI shows each farm with its cycles and acres in use.

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v1/farms` | farmer | Own farms, with committed acres |
| `POST` | `/api/v1/farms` | farmer | Add a farm |
| `GET` | `/api/v1/farms/overview` | farmer | Farms grouped with their cycles (one request for My Crops) |
| `GET` / `PATCH` | `/api/v1/farms/{id}` | owning farmer | Read / edit one farm |
| `GET` / `POST` | `/api/v1/farms/{id}/cycles` | owning farmer | Cycles on a farm / add one |
| `GET` | `/api/v1/crop-cycles` | farmer | All own cycles (`?farm_id=`) |
| `PATCH` | `/api/v1/crop-cycles/{id}` | owning farmer | Edit a cycle or mark it harvested |

---

## What is in Phase 14 — crop calendar and activities

One row per scheduled farm task (sowing, irrigation, fertilization, harvesting, other) on a
crop cycle. Calendar views are computed against the **India calendar date** (`Asia/Kolkata`),
returned as `today` on every page so the client never guesses the timezone.

| Area | Delivered |
| --- | --- |
| Migration | `0015_crop_activities` → `crop_activities` |
| Lifecycle | `planned → completed` (actual date + completion note, once) or `planned → cancelled` (neither row is deleted) |
| Views | `today`, `upcoming`, `overdue`, `completed`, `all`, plus per-farm / per-cycle filters |
| Idempotence | Completing twice keeps one record and the first timestamp; a completed activity cannot be cancelled, and vice-versa |
| History | `GET /crop-cycles/{id}/history` returns every activity on a cycle in order |

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v1/activities` | farmer | Calendar views (`?view=`, `?farm_id=`, `?cycle_id=`) |
| `POST` | `/api/v1/activities` | farmer | Schedule on **their own** cycle |
| `PATCH` | `/api/v1/activities/{id}` | owning farmer | Reschedule |
| `POST` | `/api/v1/activities/{id}/complete` | owning farmer | Mark done (idempotent) |
| `POST` | `/api/v1/activities/{id}/cancel` | owning farmer | Cancel (idempotent) |
| `GET` | `/api/v1/crop-cycles/{id}/history` | owning farmer | The crop's activity history |

---

## What is in Phase 15 — harvest lots and harvest-linked listings

A **harvest lot** is what the farmer actually picked from one crop cycle. Listings can draw
their stock from a lot, so a farmer can never list more than they harvested. Quantities are
entered in **kg or quintals**, stored in **kg**, and the typed value/unit is kept for display.

| Area | Delivered |
| --- | --- |
| Migration | `0016_harvest_lots` → `harvest_lots`, plus `crop_listings.harvest_lot_id` (`ON DELETE SET NULL`) and `crop_listings.allocated_kg` |
| Recording | Harvest date, quantity, grade (`A`/`B`/`C`) and notes, against **the farmer's own** cycle; a future date is `422` |
| Available to list | `available_kg = quantity_kg − allocated_kg`; shown per lot and as a total on the Harvest tab |
| Allocation | A listing created with `harvest_lot_id` takes its quantity from the lot under a **row lock**; overdraw is `409` |
| Edits | Growing a linked listing draws more from the lot (`409` if the lot cannot spare it); shrinking returns the difference |
| Closing | Releases the **unsold, unreserved** stock back to the lot; confirmed and delivered stock stays accounted for. A second close is `409` |
| Cancellation | A cancelled **confirmed** order returns its quantity exactly once — to the lot when the listing is closed, or to the listing's `available_kg` while it is still active |
| Cancellation fix | Cancelling after a close used to leave the lot stuck (800 kg instead of 1,000 kg); `cancel_order` now locks the listing, detects the closed linked listing, and releases the lot under the same guard |
| Label | The Harvest card reads *“N kg allocated or sold”* — the amount includes sold stock from closed listings, so “on live listings” was wrong |
| Ownership | Another farmer's lot answers **404**; a listing linked to another farmer's lot is **404** |

`crop_listings.allocated_kg` is the quantity a live listing holds from its lot (its full
quantity), or the **confirmed + delivered** quantity once it is closed. `allocated_kg` on the
lot is the sum of its live-and-closed listings' allocations, so the two always reconcile.

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v1/harvest-lots` | farmer | Own lots (`?cycle_id=`) |
| `POST` | `/api/v1/harvest-lots` | farmer | Record a harvest (`cycle_id`, `grade`, `quantity`, `unit`, `harvest_date`, `notes`) |
| `GET` | `/api/v1/harvest-lots/{id}` | owning farmer | One lot with its availability |
| `GET` | `/api/v1/harvest-lots/summary` | farmer | Total kg available to list |
| `GET` | `/api/v1/crop-cycles/{id}/lots` | owning farmer | Lots recorded on a cycle |

`POST /api/v1/listings` accepts an optional `harvest_lot_id`; `ListingRead` returns
`harvest_lot_id` and the listing's `allocated_kg`.

### Verified harvest example — close, then cancel

Run against a disposable PostgreSQL database (see the [verification log](#verification-log--phases-1015)):

| Step | Action | Lot allocated | Lot available |
| --- | --- | --- | --- |
| 1 | Record a **1,000 kg** lot | 0 kg | **1,000 kg** |
| 2 | List **600 kg** from the lot | 600 kg | 400 kg |
| 3 | Buyer requests **200 kg**, farmer confirms | 600 kg | 400 kg |
| 4 | Farmer **closes** the listing | 200 kg | **800 kg** |
| 5 | Farmer **cancels** the order before pickup | 0 kg | **1,000 kg** |
| 6 | Retry the cancellation | 0 kg | **1,000 kg** — `409`, released once |

The **delivered** variant is the regression guard: confirm 200 kg, deliver it, then close.
The delivered 200 kg stays accounted for, so the lot keeps **800 kg available**, and a
cancel attempt is `409` with the lot unchanged.

```bash
# 1) record a 1,000 kg lot against the farmer's own crop cycle
curl -s -X POST http://localhost:8000/api/v1/harvest-lots \
  -H "Authorization: Bearer $FARMER" -H 'Content-Type: application/json' \
  -d '{"cycle_id":1,"grade":"A","quantity":"1000","unit":"kg",
       "harvest_date":"2026-12-01","notes":"First pick"}'
# 201 -> {"quantity_kg":"1000.000","allocated_kg":"0.000","available_kg":"1000.000", ...}

# 2) list 600 kg from that lot
curl -s -X POST http://localhost:8000/api/v1/listings \
  -H "Authorization: Bearer $FARMER" -H 'Content-Type: application/json' \
  -d '{"crop":"onion","grade":"A","quantity":"600","unit":"kg",
       "price_per_kg":"18.50","district":"Nashik","pickup_date":"2026-12-15",
       "harvest_lot_id":1}'

# 3) buyer requests 200 kg, farmer confirms   (POST /orders, POST /orders/1/confirm)
# 4) farmer closes -> lot available 800 kg      (POST /listings/1/close)
# 5) cancel before pickup -> lot available 1,000 kg   (POST /orders/1/cancel)
curl -s http://localhost:8000/api/v1/harvest-lots/1 -H "Authorization: Bearer $FARMER"
```

### Frontend

The farmer dashboard gained a **Harvest** tab: a *Record Harvest* sheet (cycle, kg/quintal
with a live kg preview, grade, date, notes), the **Available to list** total, per-lot
availability, and *List from this lot* — which pre-fills the existing listing form with the
lot's crop, grade and available kg and sends `harvest_lot_id`.

---

## What is in Phase 16 — soil health records and report attachments

A farmer keeps **many** soil tests per farm (a Soil Health Card every season), each with an
optional report attachment. Every measurement is optional — a **partial report** is valid —
and each nutrient keeps the **unit printed on the report** (`kg/ha`, `ppm`, `%` …), because
converting between units would change what the lab actually said.

| Area | Delivered |
| --- | --- |
| Migrations | `0017_soil_health_records` → `soil_health_records`; `0018_soil_report_attachment` → four nullable attachment columns |
| Recording | Sample date, lab name, optional Soil Health Card / lab reference, pH, N/P/K each with its own unit, notes |
| Partial reports | Every measurement is nullable; a pH-only or notes-only report is accepted. An empty report, a value without its unit, or a unit without its value is `422` |
| pH validation | `0`–`14`, at most 2 decimals, enforced by the API **and** a DB `CHECK` |
| Ownership | Reuses `services.farms.get_farm`; another farmer's farm or test is **404**, never 403 |
| Latest test | `latest` marks the newest sample per farm; older results open from the same card |
| Attachment | One optional PDF/JPEG/PNG per test, up to **8 MB**, in the dedicated **private** bucket `krishima-soil-reports` |
| Upload | Reuses the signed-URL pattern: `POST …/report/upload-url` → browser PUTs directly → `POST …/report` verifies then attaches |
| Verification | Before attaching, FastAPI checks the object **exists**, is non-empty, is ≤ 8 MB, and that its **bytes** really are PDF/JPEG/PNG — a mismatch with the declared type is rejected and the object deleted |
| Access | Both the upload ticket and the read link are minted **only** after an ownership check on the test |
| Replacement | Attaching a new report deletes the previous object, so no orphans accumulate |

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v1/soil-tests` | farmer | Own tests (`?farm_id=`), newest sample first |
| `POST` | `/api/v1/soil-tests` | farmer | Add a test to **their own** farm (partial allowed) |
| `GET` | `/api/v1/soil-tests/{id}` | owning farmer | One test |
| `GET` | `/api/v1/farms/{id}/soil-tests` | owning farmer | All tests on one farm |
| `POST` | `/api/v1/soil-tests/{id}/report/upload-url` | owning farmer | Signed upload URL (`{"mime_type": "application/pdf"}`) |
| `POST` | `/api/v1/soil-tests/{id}/report` | owning farmer | Verify and attach (`{"storage_path": "…"}`); `413` over 8 MB, `422` wrong bytes |
| `GET` | `/api/v1/soil-tests/{id}/report` | owning farmer | Short-lived signed link; `404` when none |
| `DELETE` | `/api/v1/soil-tests/{id}/report` | owning farmer | Remove the report (idempotent) |

Storage layout: `soil/<farm_id>/<soil_test_id>/<uuid>.<ext>`. The path is chosen by the
server from the **validated** type, so a client can never decide where it writes, and a
verified object for one test cannot be attached to another (`422`).

### Configuration

```dotenv
# backend/.env — the bucket must exist and be private
SUPABASE_SOIL_BUCKET=krishima-soil-reports
SOIL_REPORT_MAX_BYTES=8388608          # 8 MB
SOIL_REPORT_URL_TTL_SECONDS=300
```

> Without Supabase credentials the soil endpoints still work; only the report routes answer
> `503 Report storage is not configured on this server`.

### Verified example — partial test, then a real report

On the Supabase dev project (fresh QA accounts, records on a disposable local database for
the real-storage run):

| Step | Result |
| --- | --- |
| Save a **partial** test (pH 6.8 + N 280 kg/ha, no P or K) | `201`; `phosphorus` and `potassium` are `null` |
| List the farm's tests | Appears under the **correct** farm (1 there, 0 on the other farm) |
| Second farmer reads it | `404` on the test and on the farm list; upload ticket `404` |
| Attach a real PDF through the UI at 390 px | Progress bar shown; button becomes *Replace report*; *Open report* enables |
| Open the report | Signed Supabase URL; fetched **193 bytes**, `application/pdf` |
| Stored object | `soil/<farm>/<test>/<uuid>.pdf`, private bucket |

---

## What is in Phase 17 — farm finance

A **Finance** tab in the Farmer workspace keeps the farmer's books per farm: income and
expense entries, with the totals a farmer actually reads — income, expenses and **net cash
flow** — computed by the server.

| Area | Delivered |
| --- | --- |
| Migration | `0019_farm_finance` → `farm_finance_entries` |
| Entries | Date, kind (`income`/`expense`), category, amount in INR, optional note; add, edit, delete |
| Money | `Decimal` in Python, `NUMERIC(14, 2)` in PostgreSQL — paise are exact, `0.10 + 0.20 = 0.30` |
| Validation | Amount strictly positive, at most 2 decimals; category must belong to its own kind's vocabulary (a DB `CHECK` backs this too) |
| Categories | Expense: seeds, fertiliser, labour, equipment, transport, irrigation, pesticide, other. Income: crop sale, subsidy, rental income, other |
| Totals | `income`, `expense`, `net` and `entry_count` computed in SQL for the filtered range — the client never adds money |
| Dates | Defaults to the **current month in India time**; filter by farm and by an inclusive `start_date`/`end_date` range |
| Overview | `/finance/overview` gives one income/expense/net row per farm for the range |
| Ownership | Reuses `services.farms.get_farm`; another farmer's farm or entry is **404**, never 403 |

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v1/finance/categories` | farmer | The two category vocabularies |
| `GET` | `/api/v1/finance` | farmer | Entries + totals (`?farm_id=`, `?start_date=`, `?end_date=`) |
| `GET` | `/api/v1/finance/overview` | farmer | Per-farm summary for the range |
| `POST` | `/api/v1/farms/{id}/finance` | farmer | Add an entry to **their own** farm |
| `PATCH` | `/api/v1/finance/{id}` | owning farmer | Edit an entry (totals follow automatically) |
| `DELETE` | `/api/v1/finance/{id}` | owning farmer | Delete an entry |

### Verified example — ₹5,000 in, ₹2,000 out, ₹3,000 net

Driven through the UI at **390 × 844** against a local API:

| Step | Result |
| --- | --- |
| Open the **Finance** tab | Defaults to the current India month (`1 Dec – 31 Dec 2026`), totals at ₹0 |
| Add income ₹5,000 (crop sale) and expenses ₹1,200 (seeds) + ₹800 (labour) for one farm | Three rows; server totals follow |
| Totals shown | **Income ₹5,000.00 · Expenses ₹2,000.00 · Net ₹3,000.00** |
| Filter to that one farm | Same totals; 3 rows |
| No console errors, no failed requests | confirmed |

---

## What is in Phase 18 — confirmed crop payments (read-only)

A read-only section inside **Farm Finance** listing crop orders whose payment the farmer
confirmed, with a dedicated revenue total. It exists so a farmer can see what the platform
actually recorded without adding it to their manual entries.

| Area | Delivered |
| --- | --- |
| Source | `order_payments.status = 'paid'` joined to `orders` — one row per crop order, never per payment event |
| Crop amount | `orders.total_amount` (the locked produce total). The **delivery charge is shown separately and never counted as crop revenue** |
| Farm attribution | Harvest-linked sale → the farm behind its harvest lot's crop cycle; any other sale → **“No farm linked”** |
| Date filtering | The **payment confirmation date in India time**, expressed as 00:00 IST → 00:00 IST the day after `end_date`, so a 02:00 IST confirmation is not misfiled into the previous UTC day |
| Totals | `confirmed_crop_revenue` and `confirmed_delivery_total` computed in SQL — **reported separately** from recorded cash flow, so a manual “crop sale” entry cannot double-count the same sale |
| Filters | Reuses the same `farm_id`, `start_date`, `end_date` (defaulting to the current India month); a farm filter keeps linked sales only |
| Access | Farmer role only; scoped to the caller's own orders; another farmer's farm filter is **404** |

### Endpoint

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v1/finance/confirmed-payments` | farmer | Rows + dedicated totals (`?farm_id=`, `?start_date=`, `?end_date=`) |

### Verified example — ₹2,000 crop + ₹350 delivery

Driven at **390 × 844**: one harvest-linked sale (100 kg × ₹20 = ₹2,000) and one unlinked
sale (50 kg × ₹20 = ₹1,000), both paid and confirmed, each with a ₹350 delivery charge.

| Row | Farm | Crop revenue | Delivery charge |
| --- | --- | --- | --- |
| Order #68 (linked) | River field | **₹2,000.00** | ₹350.00 (not counted) |
| Order #69 (unlinked) | No farm linked | ₹1,000.00 | ₹350.00 (not counted) |
| **Total shown** | | **₹3,000.00** | ₹700.00, shown separately |

Filtering to *River field* reduced it to **₹2,000.00 / 1 sale**, proving the unlinked sale is
correctly excluded. Recorded cash flow in the same screen stayed empty (no manual entries),
demonstrating the two totals are independent.

---

## What is in Phase 19 — buyer purchase requests and Find Buyers

A Buyer or Retailer posts what they want to buy; farmers discover it under **Find buyers**.
This sprint covers **posting and discovery**; farmer offers are the next feature.

| Area | Delivered |
| --- | --- |
| Migration | `0020_purchase_requests` → `purchase_requests` |
| Posting | Crop, quantity, district, max price (INR/kg), required-by date, optional notes — by a buyer or retailer |
| Units | Entered in kg or **quintals**; stored in kg with the entered value/unit kept for display |
| Editing | Partial edit of an open request; a closed request cannot be edited (`409`) |
| Closing | The requester closes it (`409` on a repeat); it disappears from farmer search immediately |
| Browse | `GET /purchase-requests` — farmers only, filtered by crop and district |
| Exclusions | Sellers never see **closed** requests, nor ones whose `required_by` has passed **in India time** |
| Own history | `/purchase-requests/mine` returns the requester's own requests, closed and expired included |
| Catalogues | Crop and district validation reuses `core.crops`, so the options match the marketplace |
| Access | Owner-only edit/close (**404**, never 403); buyer/retailer to post, farmer to browse (`403` otherwise) |

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/v1/purchase-requests` | buyer / retailer | Post a request |
| `GET` | `/api/v1/purchase-requests/mine` | buyer / retailer | Own history (`?include_closed=true`) |
| `GET` | `/api/v1/purchase-requests` | farmer | Browse open requests (`?crop=`, `?district=`) |
| `GET` | `/api/v1/purchase-requests/{id}` | owner, or any farmer while live | One request |
| `PATCH` | `/api/v1/purchase-requests/{id}` | owning buyer / retailer | Edit |
| `POST` | `/api/v1/purchase-requests/{id}/close` | owning buyer / retailer | Close |

### Verified example — post, find, close

Driven through the UI at **390 × 844** with a Buyer and a Farmer:

| Step | Result |
| --- | --- |
| Buyer posts 20 quintals of onion, Nashik, ≤ ₹18.50/kg, needed in 10 days | Sheet showed “Stored as 2,000 kg — 20 quintal × 100”; row appeared in **My purchase requests** |
| Farmer opens **Find buyers** | The request is listed: `Onion · 2,000 kg`, `Nashik · needed by 13 Dec 2026`, `From Bimal Buyer`, `₹18.50/kg` |
| Farmer filters crop = onion + district = nashik | Still 1 result; a mismatched crop (wheat) returned 0 |
| Buyer closes the request | Farmer's list becomes **“No open requests right now”**; API returns 0 open requests |
| Buyer's own history | Still shows the request, marked **Closed** |

---

## What is in Phase 20 — farmer offers

Farmers respond to a purchase request with an **offer**: a quantity and a price per kg, made
from one of their own listings. It completes the loop started in Phase 19 (posting and
discovery).

> **An offer is a proposal, not an order.** Nothing reserves stock and `available_kg` is
> never touched. Accepting an offer is a later feature and will reserve through the normal
> order workflow, so inventory still moves in exactly one place.

| Area | Delivered |
| --- | --- |
| Migration | `0021_purchase_offers` → `purchase_offers` |
| Sending | A farmer picks one of their **own active** listings for the requested crop and proposes a quantity + price |
| District | The listing's pickup district is snapshotted onto the offer and shown to the buyer |
| Bounds | Quantity ≤ the request's quantity **and** ≤ the listing's current `available_kg`; price ≤ the buyer's posted maximum |
| One pending offer | Per farmer per request, enforced by a partial unique index |
| Retries | An identical resubmission returns the existing offer (`200`) instead of creating a second |
| Closed / expired | A closed or past-required-by request rejects new offers (`409`) |
| Declining | The request owner declines a pending offer |
| Withdrawing | The offering farmer withdraws their own pending offer |
| History | Declined and withdrawn offers stay visible to the two parties; nothing is deleted |

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/v1/purchase-requests/{id}/offers` | farmer | Send an offer from their own listing |
| `GET` | `/api/v1/purchase-requests/{id}/offers` | owner buyer, or a farmer | All offers (owner) or the caller's own (farmer) |
| `GET` | `/api/v1/offers/mine` | farmer | Own offers, past ones included |
| `POST` | `/api/v1/offers/{id}/withdraw` | offering farmer | Withdraw a pending offer |
| `POST` | `/api/v1/offers/{id}/decline` | owning buyer | Decline a pending offer |

A farmer with no offer yet gets an **empty list** (not a 404) so they can open a request to
offer on it; a non-owner who is not a farmer gets a **404**.

### Verified example — offer, view, decline

Driven through the UI at **390 × 844** with a buyer (2,000 kg onion, ≤ ₹18.50/kg) and a
farmer holding a 5,000 kg Nashik listing:

| Step | Result |
| --- | --- |
| Farmer opens **Find buyers** → **Send offer** | Form showed the buyer's limits and *Pickup district: Nashik* |
| Farmer offers 1,500 kg at ₹18.00/kg | Own card: *“Your offer: 1,500 kg at ₹18.00/kg”*, Pending, with **Withdraw** |
| Buyer opens **My purchase requests** | *“Ramesh Farmer · 1,500 kg at ₹18.00/kg”*, Pickup Nashik, ready 8 Dec 2026 |
| Buyer taps **Decline** | Row becomes **Declined**, the button disappears; the farmer's card shows *Declined* |
| Stock | Listing `available_kg` still **5,000 kg** — the offer reserved nothing |

---

## What is in Phase 27 — Government schemes catalog (MVP)

A farmer can find the government schemes that apply to their area, read what a scheme
offers and what it needs, check the **official source** and its **last-verified** date, and
save it for later. A staff-managed catalog behind the scenes is what keeps every entry
verifiable — and **publishing is impossible without an official source URL and a
verification date**.

| Area | Delivered |
| --- | --- |
| Migration | `0038_government_schemes` → `schemes` (catalog) and `saved_schemes` (one row per farmer + scheme) |
| Discovery | A farmer lists **published** schemes that cover a state, optionally narrowed by district and category |
| Coverage | A **national** scheme applies everywhere; a **state** scheme applies only inside its state, and — when a district is asked about — only if its `districts` list is empty (whole state) or contains that district. Applied **in SQL** |
| Detail | Benefit summary, eligibility bullets, a **document checklist**, application status, one derived **action**, deadline (open schemes only), the official source and the last-verified date |
| One action | `apply_online` / `offline` / `closed` / `check_source`, derived server-side; an **unverified** scheme never offers an apply link |
| Saved list | Save / unsave, idempotent, **scoped per account** — each farmer sees only their own saved list |
| Staff catalog | Admin / Super Admin create a **draft**, edit it, **publish** (checked) or **archive** it; only `published` rows ever reach a farmer |
| Publish guard | Refused without an absolute `http(s)` source URL **and** a `last_verified_on` date; the entry stays a draft and the response lists exactly what is missing (`422`) |
| No personal data | KRISHIMA never collects Aadhaar numbers, bank details or document scans; the checklist is read-only and applying happens on the official channel |

### Categories, levels and statuses

| Vocabulary | Values |
| --- | --- |
| `category` | `income_support`, `crop_insurance`, `irrigation`, `equipment_subsidy` |
| `level` | `national`, `state` (a state scheme must name its state; a national one must not) |
| `application_status` | `open`, `closed`, `unverified` — *what a farmer can do right now* |
| `status` (staff side) | `draft` → `published` → `archived` — only `published` is visible to farmers |

A **deadline** is allowed only on an `open` scheme (a DB `CHECK` backs this too).
`unverified` means no official source has confirmed the status, so the farmer is always sent
to the source and never told applications are open.

### Endpoints

Farmer-facing (any signed-in account):

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/schemes` | Published schemes for a `state` (required), optional `district`, `category`, paging |
| `GET` | `/api/v1/schemes/coverage` | States (with their districts) and categories that have published schemes |
| `GET` | `/api/v1/schemes/{id}` | One published scheme (`404` for a draft, archived or unknown id) |
| `GET` | `/api/v1/saved-schemes` | The caller's saved schemes, newest first — each row is `{scheme, saved_at}` |
| `POST` | `/api/v1/saved-schemes/{id}` | Save a scheme (`201`; a repeat is `200` and creates no second row) |
| `DELETE` | `/api/v1/saved-schemes/{id}` | Unsave (idempotent — `removed: false` when it was not saved) |

Staff catalog management (`require_staff` — the existing Admin / Super Admin permission):

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/staff/schemes` | Every entry, drafts included (`?status=draft\|published\|archived`) |
| `POST` | `/api/v1/staff/schemes` | Create a **draft** (`201`) |
| `GET` | `/api/v1/staff/schemes/{id}` | One entry, draft or not |
| `PATCH` | `/api/v1/staff/schemes/{id}` | Edit an entry |
| `POST` | `/api/v1/staff/schemes/{id}/publish` | Publish (`422` + `problems` when unverifiable) |
| `POST` | `/api/v1/staff/schemes/{id}/archive` | Archive so farmers stop seeing it |

Ordering puts **open** schemes first, then `unverified`, then `closed`, and by name within
each group. `saved` is resolved per caller on every read, so the same card is correct in the
list, the detail sheet and the saved view.

### Worked example

```bash
# Staff creates a draft (a state scheme for Maharashtra, two districts)
curl -s -X POST http://localhost:8000/api/v1/staff/schemes \
  -H "Authorization: Bearer $SUPER_ADMIN" -H 'Content-Type: application/json' \
  -d '{"name":"Nashik Drip Subsidy","category":"irrigation","level":"state",
       "state":"Maharashtra","districts":["Nashik","Pune"],
       "benefit_summary":"50% subsidy on drip irrigation kits.",
       "eligibility_summary":"Small and marginal farmers.",
       "eligibility_criteria":["Land holding under 5 acres"],
       "required_documents":["Aadhaar","7/12 land record"],
       "application_status":"open","apply_url":"https://mahaagri.gov.in/",
       "source_name":"MahaAgri portal","source_url":"https://mahaagri.gov.in/",
       "last_verified_on":"2026-12-04"}'
# 201 {"id":1,"status":"draft", ...}

# Publish it -> 200 {"published": true, "status": "published"}
curl -s -X POST http://localhost:8000/api/v1/staff/schemes/1/publish \
  -H "Authorization: Bearer $SUPER_ADMIN"

# A farmer in Nashik sees it and saves it
curl -s "http://localhost:8000/api/v1/schemes?state=Maharashtra&district=Nashik" \
  -H "Authorization: Bearer $FARMER"
curl -s -X POST http://localhost:8000/api/v1/saved-schemes/1 -H "Authorization: Bearer $FARMER"

# Without a usable source or verification date, publishing is refused and stays a draft
curl -s -X POST http://localhost:8000/api/v1/staff/schemes/2/publish -H "Authorization: Bearer $SUPER_ADMIN"
# 422 {"published": false, "status": "draft",
#       "problems": ["An official source URL (http or https) is required to publish",
#                    "A last-verified date is required to publish"]}
```

### Frontend

| Screen | What it does |
| --- | --- |
| Farmer → **Schemes** tab | Two views, **Browse schemes** and **Saved schemes**. State and district filters are seeded from the farmer's first farm (farms store a district but no state, so the state is inferred from scheme coverage) and are freely editable — the saved farm is never changed. Category chips filter the four categories |
| Scheme card / detail sheet | Benefit, *Who can apply*, a **Documents to keep ready** checklist, the application status and **one action button** (apply online / offline instructions / check the official source), the deadline when confirmed, the official source link and **last verified** date |
| Save / Unsave | On the card and in the detail sheet; the button reflects the server's `saved` flag |
| Staff → **Schemes catalog** (`/staff/schemes`) | Status filters, **New entry**, edit, **Publish** (shows the server's `problems` inline when refused) and **Archive**. English copy throughout |

---

## Verification log — Phase 27

### Backend suite (disposable PostgreSQL)

A fresh database was created on the local Homebrew **PostgreSQL 16** cluster
(`127.0.0.1:5433`) and the full migration chain applied through `alembic upgrade head`
(clean through `0038_government_schemes`, the current head). The full suite was then run
against it with `TEST_DATABASE_URL` set to that database.

| Check | Result |
| --- | --- |
| `alembic upgrade head` | applies cleanly through `0038_government_schemes` (current head) |
| `alembic downgrade 0037_photo_posts` → `upgrade head` | round-trips cleanly; `alembic check` then reports *No new upgrade operations detected* (models and migration agree) |
| `tests/test_schemes.py` (Phase 27) | 22 cases — discovery, coverage, detail/action, saved-list isolation, staff catalog |
| Full suite | **1000 tests across 44 files — 998 passed, 2 skipped, 0 failed** (the 2 skips are the live-AI and live-photo-storage smoke tests, which need provider credentials) |

Phase 27 adds `tests/test_schemes.py`, which pins the contract in its module docstring:

| Group | Cases |
| --- | --- |
| Discovery | national + covered-district state schemes listed, a state scheme hidden outside its state, a whole-state scheme applying in every district, category filter, a required state (`422`), anonymous `401` |
| Visibility | only `published` rows reach a farmer; a draft or archived id is `404` on the detail route (never a peek) |
| Detail / action | checklist, eligibility, official source and last-verified date; `apply_online`, `offline`, `closed` and `check_source` each derived correctly; a confirmed deadline only on an open scheme |
| Saved list | save (`201`) → repeat (`200`, no second row) → list → unsave (`removed: true`) → repeat (`removed: false`); saving an unpublished or unknown scheme is `404`; two farmers' lists are isolated; `saved` is true in the list and detail; archiving a saved scheme hides it from the saved view |
| Staff catalog | a non-staff account is `403` on every `/staff/schemes*` route (anonymous `401`); create → draft (invisible to farmers) → edit → publish → visible → archive → invisible; publish refused without a usable source or verification date (`422` + `problems`); staff list filters by `status`; write validation (`422`) for a state scheme without a state, a deadline on a closed scheme, and a non-`http` `apply_url` |

`schemes` and `saved_schemes` are in `_TRUNCATE_ORDER` in `tests/conftest.py`, so the
real-commit (`isolated_client`) tests leave no rows behind.

### Frontend

```bash
cd frontend
npm run build    # tsc -b + vite build, OK (87 modules)
```

`src/api/schema.d.ts` and the `Scheme*` / `SavedScheme*` aliases in `src/api/types.ts` are
generated from the OpenAPI schema, so the client cannot drift from the server.

### Checks still pending for Phase 27

- **Seeded scheme content.** The catalog ships empty; a scheme only reaches farmers after
  staff create and publish it. No real scheme data is bundled.
- **Browser walk of the Schemes tab and the staff catalog** — covered by the test suite and a
  production build; not yet driven screen-by-screen in a browser for this phase.
- **Language** — the Schemes screens are English-only, like Phases 5–27.
- **Application assistance** — the app links to the official channel and lists documents to
  keep ready; it does not fill in or submit an application, and stores no personal documents.

---

## Verification log — Phases 10–15

> **Scope of this log.** Phases 10–15 were built without per-phase verification logs; this
> entry records what was actually run and observed, and marks anything *not* re-run here
> rather than claiming it.

### Backend suite (disposable PostgreSQL)

```bash
# throwaway cluster already on 127.0.0.1:5433 (Homebrew PostgreSQL 16); no Docker
psql -h 127.0.0.1 -p 5433 -U abhinandankumar -d postgres \
  -c "DROP DATABASE IF EXISTS krishima_harvest_test;" \
  -c "CREATE DATABASE krishima_harvest_test;"
DATABASE_URL=postgresql+psycopg://abhinandankumar@127.0.0.1:5433/krishima_harvest_test alembic upgrade head
TEST_DATABASE_URL=postgresql+psycopg://abhinandankumar@127.0.0.1:5433/krishima_harvest_test \
  python -m pytest tests -q --junitxml=/tmp/krishima_junit.xml
```

| Measure | Value |
| --- | --- |
| Collected | **490** test cases across **20** files |
| Result | **489 passed, 1 skipped, 0 failed** (≈153 s) |
| Skipped | one live-AI voice-draft test — no live AI provider configured (`AI_PROVIDER=fake`) |

Counts are read from the JUnit XML (`/tmp/krishima_junit.xml`), not the terminal summary.
Every test file in the suite:

| File | Tests | File | Tests |
| --- | --- | --- | --- |
| `test_activities.py` | 12 | `test_harvest.py` | 21 |
| `test_auth.py` | 23 | `test_harvest_listings.py` | 22 |
| `test_config.py` | 6 | `test_hiring.py` | 48 |
| `test_delivery_ops.py` | 17 | `test_listings.py` | 34 |
| `test_deploy_guard.py` | 14 | `test_moderation.py` | 13 |
| `test_equipment.py` | 39 | `test_notifications_and_idempotency.py` | 25 |
| `test_farms.py` | 9 | `test_order_extras.py` | 22 |
| | | `test_orders.py` | 42 |
| | | `test_payments.py` | 18 |
| | | `test_pilot_feedback.py` | 17 |
| | | `test_posts.py` | 40 |
| | | `test_voice_draft.py` | 33 |
| | | `test_warehouses.py` | 35 |

Which phases those tests cover:

| File | Phase |
| --- | --- |
| `test_payments.py` | 10 |
| `test_delivery_ops.py` (trip quotes + delivery proof) | 11 |
| `test_moderation.py` | 12 |
| `test_farms.py` | 13 |
| `test_activities.py` | 14 |
| `test_harvest.py`, `test_harvest_listings.py` | 15 |

The focused harvest and order run (`test_harvest.py`, `test_harvest_listings.py`,
`test_orders.py`, `test_listings.py`) collects **119** and passes **119**.

### Migration checks (disposable PostgreSQL)

| Command | Result |
| --- | --- |
| `alembic upgrade head` | applies through `0016_harvest_lots` |
| `alembic current` | `0016_harvest_lots (head)` |
| `alembic check` | *No new upgrade operations detected* — models and migrations agree |

### Frontend

| Command | Result |
| --- | --- |
| `npm run gen:api` | `schema.d.ts` regenerated from the current OpenAPI schema (139 `/api/v1` operations) |
| `npm run lint` | no findings |
| `npm run build` | `tsc -b` + `vite build`, OK |

### Mobile browser check (390 × 844, headless Chromium)

The harvest flow was driven **through the real UI** against a local API and the Vite dev
server, as a farmer: Record Harvest opened with the farmer's own cycle selectable and the
quintal→kg preview correct; after the 1,000 → 600 → deliver 200 → close → cancel sequence the
Harvest tab showed **1,000 kg available to list** and the card read *“1,000 kg harvested ·
0 kg allocated or sold”*. No console errors and no failed requests.

### Environment used for this verification

| Layer | Version / setting |
| --- | --- |
| OS | macOS (darwin), Apple Silicon (`arm64`) |
| Python | 3.12 (project `.venv`) |
| Database | Homebrew **PostgreSQL 16**, disposable database `krishima_harvest_test` on `127.0.0.1:5433` — *not* Docker |
| API under test | FastAPI app from this repo, run via `uvicorn` (headless checks seeded through the HTTP API) |
| Frontend | Vite dev server on `127.0.0.1:5173`, proxied to the local API |
| Browser | Headless Chromium via Playwright/patchright, viewport **390 × 844** |
| AI | `AI_PROVIDER=fake` (no live key) |

### Supabase dev database — recorded separately

| Check | Result |
| --- | --- |
| `alembic current` with `DATABASE_URL` from `backend/.env` | `0015_crop_activities` |
| Local head | `0016_harvest_lots` |
| Drift | **Supabase dev is one revision behind local head** (`0016_harvest_lots` not yet applied) |

This was confirmed live during this documentation pass and is **not** covered by the suite
above (which ran entirely on the disposable local cluster). Phase 15 does not work against
the Supabase dev database until `0016_harvest_lots` is applied there; that migration was
**not** run as part of this pass.

### Not re-verified in this pass

- Phases 10–14 end-to-end **browser** journeys: only the Phase 15 harvest UI was re-driven.
  The payments, quotes/proof, moderation, farms and activities logic is covered by the test
  suite, not by a fresh screen-by-screen browser walk.
- The payments/proof flows were exercised **without** live Supabase Storage or a real payment
  rail (status is recorded, money does not move).
- Real-device testing (the 390 px checks are headless Chromium).

---

## Remaining features

Known gaps, in rough priority order:

1. **Apply `0016_harvest_lots` to the Supabase dev database** — it is at `0015`, so harvest
   endpoints fail there until the migration runs.
2. **Backfill documentation for Phases 10–14** — this README documents their behaviour, but
   they have no per-phase verification logs like Phases 7A–9.
3. **Online payments** — payments are recorded manually; there is no gateway, escrow, refund
   or delivery-charge settlement.
4. **Harvest lot editing** — a lot can be recorded and listed from, but not edited or deleted;
   correcting a typo means recording a new lot.
5. **Push notifications** — in-app only; nothing reaches a closed app.
6. **Hindi coverage** — the dictionary covers the listing → ordering → delivery flow; farm,
   harvest, payment, moderation and calendar screens are English-only.
7. **Real-device and throttled-network testing**, and TLS verification (`verify-full`) against
   Supabase.
8. **Maps / locations and route planning** for pickup and delivery.

---

## Frontend (React app)

The marketplace UI is a Vite + React + TypeScript + Tailwind app in `frontend/`.
It is mobile-first and talks only to this API — **Supabase credentials stay in the
backend**; the browser never sees the database URL or the JWT signing secret.

### Run both apps

Two terminals, from the **repository root**:

```bash
# Terminal 1 — API (from the backend directory)
cd backend && source .venv/bin/activate
uvicorn app.main:app --reload --port 8000

# Terminal 2 — web app
cd frontend
npm install
npm run dev            # http://localhost:5173
```

Open <http://localhost:5173> and register an account. Pick **Farmer** to sell,
**Buyer** or **Retailer** to shop, or **Transporter** for deliveries — one account can
hold several roles and you can switch dashboards from the profile menu (top right).

### Scripts

| Command | Purpose |
| --- | --- |
| `npm run dev` | Dev server on :5173 with the API proxy |
| `npm run build` | Type-check (`tsc -b`) and production build to `frontend/dist` |
| `npm run lint` | ESLint (TypeScript + React hooks) |
| `npm run gen:api` | Regenerate `src/api/schema.d.ts` from `openapi.json` |

### API types are generated, not hand-written

`src/api/schema.d.ts` is produced by `openapi-typescript` from the FastAPI schema, so
the client cannot drift from the server:

```bash
# 1. dump the schema from the running app
cd backend && python -c "import json;from app.main import app;json.dump(app.openapi(),open('../frontend/openapi.json','w'),indent=2)"
# 2. generate types
cd frontend && npm run gen:api
```

`src/api/types.ts` aliases those generated types (`Listing`, `Order`, `Shipment`, …).

### One authenticated client

Every request goes through `src/api/client.ts`: it attaches the bearer token, parses
FastAPI validation errors, and maps failures to actionable messages:

| Status | Shown to the user |
| --- | --- |
| `401` | "Your session has expired. Please sign in again." (returns to login) |
| `403` | "You don't have permission for this action." |
| `409` | The server's reason, e.g. insufficient stock, listing closed, invalid status update |
| `422` | Field-level validation, e.g. "Only 100 kg is available on this listing." |

### Development proxy and production routing

In development, `vite.config.ts` proxies `/api` **and** `/health` to
`http://localhost:8000`, so the browser only ever talks to one origin (no CORS).

For production, serve `frontend/dist` as static files and route `/api/*` on the same
origin to FastAPI — a reverse proxy entry is enough:

```nginx
server {
    listen 443 ssl;
    root /srv/krishima/dist;
    location / { try_files $uri /index.html; }   # SPA fallback for client routes
    location /api/ { proxy_pass http://127.0.0.1:8000; }
    location /health { proxy_pass http://127.0.0.1:8000; }
}
```

`try_files $uri /index.html` is required: `/farmer`, `/market` and the other screens are
client-side routes, not files. If the API must live on another host, set
`VITE_PROXY_TARGET` for the dev proxy and add CORS to FastAPI for the new origin.

### Roles and screens

| Screen | Route | Roles | What it does |
| --- | --- | --- | --- |
| Sign in / Register | `/login`, `/register` | any | Registration (pick one or more roles), login, expired-session notice |
| Profile menu | header | any | Shows the **active role**, switches dashboards in one tap, and holds the language toggle (EN / हिं) |
| Marketplace | `/market` | buyer, retailer | Filter active listings by crop and district; grade, price + available/total stock; request a quantity in kg or quintals with a locked price and subtotal |
| My orders | `/orders` | buyer, retailer | **Active orders** first with their latest status and next action; locked-in price, delivery timeline |
| Order detail | `/orders/:id` | buyer, retailer, farmer | Deep link from a notification; same clarity block and timeline in IST; pickup details, buyer receipt and the issue thread; **delivery charge + manual payment** card (Phase 10) and **delivery proof** (Phase 11) |
| Farmer | `/farmer` | farmer | Opens on **Sales → Incoming orders**; sell-produce primary action; attention tiles (to review / to assign); publish/edit/close listings; confirm, cancel, assign a transporter by name. Five top-level tabs — **Farm** (My Farms, My Crops, Calendar, Harvest), **Sales** (Listings, Incoming orders, Find buyers), **Hiring**, **Finance**, **Supplies** (Browse Supplies, My Supply Orders) |
| Deliveries | `/transporter` | transporter | Assigned shipments with one large **next valid update** button; pick-up → in transit → delivered; full pickup window, address and contact instructions; **trip quote** submission and **delivery proof** photo; history |
| Notifications | bell / `/notifications` | any signed-in | Unread count, list, mark read, links to the related order or shipment |
| Storage | `/storage` | farmer, buyer, retailer | Find warehouses by district and storage type, see day-by-day availability, request storage |
| Warehouse | `/warehouse` | warehouse_operator | Storage listings, booking requests, **Hiring** tab |
| Work | `/worker` | worker | Profile (district, skills, expected rate), job search, applications and decisions |
| Hiring (tab) | `/farmer`, `/warehouse` | farmer, warehouse_operator | Post jobs, review applicants, hire/reject, close jobs |
| Equipment rentals | `/equipment-rentals` | farmer | Search machines by type, district and dates; preview price; request and track rentals |
| Equipment | `/equipment-owner` | equipment_owner | Publish/edit/pause machines, see booked dates, confirm or cancel rental requests |
| Learn | `/learn` | any signed-in account | Published posts with title search and category/language filters; inline video player |
| My posts | `/posts` | any signed-in account | Create, edit, preview, upload video, publish and unpublish your own posts |
| Studio | `/creator` | content_creator | Creator view of the same My Posts editor, with published/draft/video counters |
| Give feedback | profile menu (any screen) | any signed-in | Message + current screen + optional own order; the text survives a failed send |
| My feedback | `/feedback` | any signed-in | Your own submissions and their review state |
| Support | `/support` | configured operator (`SUPPORT_OPERATOR_IDS`) | Unreviewed feedback queue, review filters, **Mark reviewed**, read-only order issues, queue counts |
| Moderation | `/moderation` | configured moderator (`MODERATOR_USER_IDS`) | Post-report queue, dismiss, hide/restore a post; the menu item is hidden for everyone else |
| Harvest (tab) | `/farmer` (Farm → Harvest) | farmer | **Record Harvest** (cycle, kg/quintal, grade, date, notes), **Available to list** total, per-lot availability, *List from this lot* switching to Sales → Listings with the lot pre-filling the listing form (Phase 15) |
| My farms / My crops (tabs) | `/farmer` (Farm → My Farms / My Crops) | farmer | Add/edit farms (acres or hectares) and crop cycles; mark a cycle harvested (Phase 13) |
| Calendar (tab) | `/farmer` (Farm → Calendar) | farmer | Crop activities in today / upcoming / overdue / completed views against the India date (Phase 14) |
| Report a post | Learn feed | any signed-in | Report a published post with a reason and optional note (Phase 12) |
| Schemes (tab) | `/farmer` (Schemes) | farmer | Browse published government schemes by state, district and category (seeded from the farm), read benefit, eligibility, document checklist and official source + last-verified date, follow the single action, save/unsave (Phase 27) |
| Schemes catalog | `/staff/schemes` | staff (Admin / Super Admin) | Create drafts, edit, publish (refused without an official source and verification date) and archive catalog entries (Phase 27) |

Access is enforced by the API; the UI hides or disables controls the account cannot
use, and shows a clear message if a route's role is missing.

---

## What is in Phase 8A — pickup details, delivery receipt, and order issues

Builds on the Phase 3 order/shipment state machine and the Phase 7A notifications.
**Nothing existing was replaced**; the new tables are additive and every new endpoint
reuses the existing order locks and access conventions.

| Area | Delivered |
| --- | --- |
| Migration | `0009_pickup_receipt_issues` — `order_pickup_details`, `order_pickup_details_history`, `order_receipts`, `order_issues`; five new notification `kind`s |
| Pickup details | Farmer sets a **pickup window, address/landmark and contact instructions** on a confirmed order; editable until pickup, with every change recorded |
| Who sees what | **Full** details to the owning farmer and the assigned transporter; the buyer sees the **scheduled window**, plus live shipment progress |
| India time | Pickup instants are stored `TIMESTAMPTZ` and shown in **IST** with the zone spelled out; `datetime-local` input is interpreted as IST, so a phone in another zone cannot shift the window |
| Buyer receipt | After the transporter marks **delivered**, the buyer confirms **Received**; who and when are recorded |
| Separate events | The transporter's `delivered` shipment event and the buyer's receipt are **distinct** records and appear separately |
| Idempotent receipt | `UNIQUE (order_id)` plus a guarded button: repeated taps and retries create **exactly one** receipt (`201` first, `200` afterwards) |
| Issues | Buyer reports **delay / short quantity / quality / other** with a description (and a shortfall in kg for short quantity); status `open → responded → closed` |
| Farmer response | Farmer is notified and replies once; the response is shown on the order |
| Closing | Buyer closes the issue once resolved; closing is idempotent |
| Notifications | `pickup_details`, `receipt_confirmed`, `issue_reported`, `issue_responded`, `issue_closed` — all idempotent per recipient via `(user_id, event_key)` |

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `PUT` | `/api/v1/orders/{id}/pickup-details` | owning farmer | Set or replace the pickup details (`409` once picked up or cancelled) |
| `GET` | `/api/v1/orders/{id}/pickup-details` | farmer, buyer, assigned transporter | Read them (`404` for anyone else) |
| `GET` | `/api/v1/orders/{id}/receipt` | farmer, buyer, transporter | The buyer's receipt, or `null` |
| `POST` | `/api/v1/orders/{id}/receipt` | the buyer | Confirm receipt — `201` created, `200` if one already existed, `409` before delivery, `403` for farmer/transporter |
| `PATCH` | `/api/v1/orders/{id}/receipt` | the buyer | Same, with an optional `{"note": "…"}` |
| `GET` | `/api/v1/orders/{id}/issues` | buyer or owning farmer | Issue history for the order |
| `POST` | `/api/v1/orders/{id}/issues` | the buyer | Report a problem (`201`; the same issue again returns `200`) |
| `GET` | `/api/v1/issues/{id}` | its buyer or the owning farmer | One issue |
| `POST` | `/api/v1/issues/{id}/respond` | owning farmer | Reply once (`409` on a second, different reply) |
| `POST` | `/api/v1/issues/{id}/close` | its buyer | Close (idempotent) |

Order reads now also carry `detail.receipt`, `detail.pickup_details`, `detail.issues`, and
`OrderPage.issue_counts` (live issues per order, so the list can badge them). Shipment reads
carry `pickup_details` and `receipt_confirmed_at`.

### Rules

- **Pickup edits** are allowed only while the order is `confirmed` and the shipment is still
  `assigned`. After pickup the arrangement is frozen (`409`); a cancelled order has none.
- **Receipt** is accepted only when the shipment is `delivered` *and* the order is
  `completed` — both already set by the Phase 3 delivery transition. Confirming a receipt
  never changes the order status or a stock quantity.
- **Issues** are reportable on `confirmed` and `completed` orders only. A shortfall must be
  present for `short_quantity`, absent otherwise, and strictly **less than the ordered kg**.
- **One live issue per order**: a partial unique index (`status <> 'closed'`) allows one
  open/responded thread. An identical retry resolves to it; a *different* report is `409`
  naming the open issue; once closed, a follow-up issue about the same order is allowed.
- Cross-account access is order-level: another farmer's order, buyer's issue or
  transporter's shipment is `404`; the *right* party acting out of turn is `403`.

### How double taps are stopped

Three layers, none of which relies on the UI alone:

1. The database: `UNIQUE (order_id)` on receipts, and the one-live-issue partial index.
2. The service: an `IntegrityError` on insert rolls back to the statement's savepoint and
   returns the row that won, so the loser reads the winner's receipt instead of failing.
3. The client: the button is disabled while a request is in flight and `busy` guards a
   second tap that slips through.

Receipt confirmation takes the **order row lock** (the same order → shipment order used by
cancel and delivery), so it cannot interleave with a cancel. No lock is taken on the receipt
row itself: the uniqueness constraint is the serialisation point.

### Worked example

```bash
# 1) Farmer publishes a pickup window (09:00–12:00 IST on 16 Dec) and a landmark
curl -s -X PUT http://localhost:8000/api/v1/orders/14/pickup-details \
  -H "Authorization: Bearer $FARMER" -H 'Content-Type: application/json' \
  -d '{"pickup_from":"2026-12-16T03:30:00Z","pickup_to":"2026-12-16T06:30:00Z",
       "address":"Gate 2, Bhosari mandi, Nashik",
       "contact_note":"Call on arrival, ask for Ramesh"}'

# 2) The assigned transporter reads them (and sees them on GET /shipments/{id})
curl -s http://localhost:8000/api/v1/orders/14/pickup-details -H "Authorization: Bearer $TRANSPORTER"

# 3) The transporter delivers, then the buyer confirms receipt (idempotent)
curl -s -X POST http://localhost:8000/api/v1/orders/14/receipt -H "Authorization: Bearer $BUYER"
# 201 {"order_id":14,"buyer_id":24,"confirmed_at":"2026-12-16T09:05:11Z"}
curl -s -X POST http://localhost:8000/api/v1/orders/14/receipt -H "Authorization: Bearer $BUYER"
# 200 — the same receipt, no second row

# 4) Buyer reports a short quantity; farmer replies; buyer closes
curl -s -X POST http://localhost:8000/api/v1/orders/14/issues \
  -H "Authorization: Bearer $BUYER" -H 'Content-Type: application/json' \
  -d '{"category":"short_quantity",
       "description":"Only 85 kg arrived instead of 100 kg.",
       "quantity_short_kg":"15"}'
curl -s -X POST http://localhost:8000/api/v1/issues/1/respond \
  -H "Authorization: Bearer $FARMER" -H 'Content-Type: application/json' \
  -d '{"response":"I will send the missing 15 kg with the next truck."}'
curl -s -X POST http://localhost:8000/api/v1/issues/1/close -H "Authorization: Bearer $BUYER"
```

### Frontend

| Screen | What was added |
| --- | --- |
| Order screen (farmer) | A **Pickup details** card that opens an editor: from/until (`datetime-local`, labelled *India time (IST)*), address/landmark and contact instructions. Hidden once picked up, with a note saying so |
| Order screen (buyer) | The scheduled window in the summary, the full pickup card, and a **Confirm I received the goods** button that appears after delivery and is replaced by *You confirmed receipt · <time> IST* |
| Order screen (both) | A **Problems with this order** thread: the buyer's report form (category, shortfall field only for *Short quantity*, description), the farmer's single reply box, and the buyer's **Close this issue** button |
| Transporter | The shipment card shows the full pickup window, address and contact instructions, and *Buyer confirmed receipt* once it exists |
| Order lists | An amber **n open** badge on buyer and farmer rows, from `issue_counts` |
| Notifications | `pickup_details` links to the transporter's shipment, issue notifications open `/orders/:id` with the thread in view, and each new kind has its own line |

The new screens are English-only, like the Phase 5 screens; the Phase 4 Hindi dictionary is
unchanged. Times use `Asia/Kolkata` formatting, so the window reads
`16 Dec, 9:00 am – 12:00 pm IST`.

---

## Prerequisites

- **Python 3.12** (`python3.12 --version`)
- **Docker** with Compose (local PostgreSQL) **or** a Supabase project (dev database)
- `pip` (bundled with Python 3.12)

## Setup (exact commands)

All commands run from the `backend/` directory.

### 1. Create the virtual environment and install dependencies

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install --upgrade pip
pip install -e ".[dev]"                  # or: pip install -r requirements.lock  (exact versions)
```

### 2. Configure environment variables

```bash
cp .env.example .env
```

Then edit `.env` and set a real secret:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
# paste the output as JWT_SECRET_KEY in .env
```

The app refuses to start if `JWT_SECRET_KEY` is missing or shorter than 32 characters.

| Variable | Default (from `.env.example`) | Purpose |
| --- | --- | --- |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | `krishima` | Credentials created by Docker Compose |
| `POSTGRES_HOST` / `POSTGRES_PORT` | `localhost` / `5432` | Where the API connects (local mode) |
| `DATABASE_URL` | *(commented placeholder)* | Full SQLAlchemy URL; when set it **overrides** `POSTGRES_*` (use for Supabase) |
| `SUPPORT_OPERATOR_IDS` | *(empty — desk closed)* | Comma-separated user ids allowed on `/api/v1/support/*` and `/support` (Phase 9) |
| `MODERATOR_USER_IDS` | *(empty — moderation closed)* | Comma-separated user ids allowed on `/api/v1/moderation/*` and `/moderation` (Phase 12) |
| `JWT_SECRET_KEY` | *(required)* | HMAC signing secret, ≥ 32 chars |
| `JWT_ALGORITHM` | `HS256` | JWT signing algorithm |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Access token lifetime |

> Using a PostgreSQL server instead of Docker? Create the role/database and point the
> variables at it, e.g.
> `DATABASE_URL=postgresql+psycopg://krishima:krishima@localhost:5432/krishima`.
> To use the Supabase dev database instead, see [Supabase dev database](#supabase-dev-database).

### 3. Start PostgreSQL

**Option A — local PostgreSQL (default).** Leave `DATABASE_URL` commented out in `.env`.

```bash
docker compose up -d
docker compose ps          # wait until krishima-db reports "healthy"
```

To reset the database completely: `docker compose down -v && docker compose up -d`.

**Option B — Supabase dev database.** Set `DATABASE_URL` in `.env` (see the next section)
and skip Docker entirely.

### 4. Apply migrations

```bash
alembic upgrade head
# alembic current  ->  0016_harvest_lots (head)
```

Roll back one revision with `alembic downgrade -1` (the Phase 15 `harvest_lots` table and
its `crop_listings` columns), or a specific revision, e.g.
`alembic downgrade 0010_pilot_feedback`.

### 5. Run FastAPI

```bash
uvicorn app.main:app --reload --port 8000
```

- Swagger UI: <http://localhost:8000/docs>
- ReDoc: <http://localhost:8000/redoc>
- OpenAPI schema: <http://localhost:8000/openapi.json>
- Health probe: <http://localhost:8000/health> → `{"status":"ok","database":"ok"}`;
  returns **503** with `{"status":"unhealthy","database":"unavailable"}` when PostgreSQL
  is unreachable (try `docker compose stop db`).

---

## Supabase dev database

The app reads a single `DATABASE_URL`; nothing else changes when you switch from local
PostgreSQL to Supabase. The driver must stay `postgresql+psycopg` (psycopg 3).

### 1. Get the connection string

Supabase Dashboard → **Project Settings → Database → Connection string**. Use the
**Session pooler** (port `5432`) — the direct `db.<project-ref>.supabase.co` host is
IPv6-only and will time out on IPv4 networks.

```dotenv
# backend/.env
DATABASE_URL=postgresql+psycopg://postgres.<project-ref>:<db-password>@aws-1-ap-south-1.pooler.supabase.com:5432/postgres
```

Replace `<project-ref>` and `<db-password>` with your project's values. If the password
contains reserved URL characters, percent-encode them (`@` → `%40`, `#` → `%23`,
`/` → `%2F`). Never commit the filled-in `.env` — it is already in `.gitignore`.

`DATABASE_URL` is validated at startup and **fails fast** rather than silently falling back
to local PostgreSQL when it is unusable:

| Value | Result |
| --- | --- |
| unset or empty | uses the `POSTGRES_*` local defaults |
| `postgresql+psycopg://…` (or `postgresql://…`) | used as the database URL |
| `https://<ref>.supabase.co` (project URL) | rejected — that is the REST/Auth API, not the database |
| still contains `<db-password>` | rejected — replace the placeholder |

Notes for Supabase Postgres:

- Pooler hosts come in two forms, `aws-0-…pooler.supabase.com` and
  `aws-1-…pooler.supabase.com`. They are **not** interchangeable — copy the host shown in
  the dashboard for your project. (The current KRISHIMA dev project uses `aws-0`.)
- TLS is encrypted but not verified by default. To enforce verification, append
  `?sslmode=verify-full&channel_binding=require` (psycopg 3 supports `channel_binding`).
- Supabase sets `search_path = "$user", public, extensions`, so Alembic manages tables in
  `public` and uses `public.alembic_version` for revision tracking.
- Use a **dev/branch** project. Running migrations on production is a manual, reviewed step.

### 2. Verify the connection without starting the API

```bash
python - <<'PY'
from sqlalchemy import text
from app.db.session import engine
with engine.connect() as c:
    print(c.execute(text("select current_database(), current_user, version()")).one())
PY
```

### 3. Apply migrations against Supabase

```bash
# Make sure no shell-level DATABASE_URL is shadowing .env (env vars win over the file)
unset DATABASE_URL

alembic current            # prints nothing meaningful on a fresh Supabase project
alembic upgrade head       # creates every table through the current head
alembic current            # -> 0016_harvest_lots (head)
alembic check              # -> "No new upgrade operations detected."
```

If `alembic current` reports a revision but `public.users` is missing, the
schema was created by a different tool. Inspect `public.alembic_version` and the
`public` schema before changing anything; do not hand-edit the revision table.

### 4. Run the API against Supabase

```bash
uvicorn app.main:app --reload --port 8000
curl -s http://localhost:8000/health      # {"status":"ok","database":"ok"}
```

### 5. Tests

Point tests at a **separate** Supabase database (or a schema-isolated branch) so the
rollback-wrapped suite never touches dev data:

```bash
export TEST_DATABASE_URL="postgresql+psycopg://postgres.<project-ref>:<db-password>@aws-1-ap-south-1.pooler.supabase.com:5432/postgres"
unset DATABASE_URL
# migrate that target first, then run the suite
DATABASE_URL="$TEST_DATABASE_URL" alembic upgrade head
pytest -v
```

---

## Using Swagger with the bearer token

1. Open <http://localhost:8000/docs>.
2. `POST /api/v1/auth/register` → **Try it out** → execute.
3. `POST /api/v1/auth/login` → copy `access_token` from the response.
4. Click **Authorize** (top right), paste the token **without** the `Bearer ` prefix,
   click **Authorize** → **Close**.
5. `GET /api/v1/users/me` → **Try it out** → **Execute**.

## Sample registration and login flow (curl)

```bash
# 1. Register a farmer who also transports goods (INR, kg/quintals pilot)
curl -s -X POST http://localhost:8000/api/v1/auth/register \
  -H 'Content-Type: application/json' \
  -d '{
        "name": "Ramesh Kumar",
        "email": "ramesh@example.com",
        "password": "S3cure-Passw0rd",
        "roles": ["farmer", "transporter"]
      }'
# 201 Created
# {"id":1,"name":"Ramesh Kumar","email":"ramesh@example.com",
#  "roles":["farmer","transporter"],"created_at":"2026-12-01T10:00:00Z"}

# 2. Log in and capture the token
TOKEN=$(curl -s -X POST http://localhost:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"ramesh@example.com","password":"S3cure-Passw0rd"}' \
  | python -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')

# 3. Call the protected profile endpoint
curl -s http://localhost:8000/api/v1/users/me -H "Authorization: Bearer $TOKEN"
```

### Endpoint reference

| Method | Path | Auth | Success | Errors |
| --- | --- | --- | --- | --- |
| `GET` | `/health` | — | `200` `{"status":"ok","database":"ok"}` | `503` DB down |
| `POST` | `/api/v1/auth/register` | — | `201` user | `409` duplicate email, `422` invalid body/role |
| `POST` | `/api/v1/auth/login` | — | `200` `{access_token, token_type, expires_in}` | `401` bad credentials |
| `GET` | `/api/v1/users/me` | Bearer | `200` user + roles | `401` missing/invalid/expired token |

Registration body: `name` (1–120 chars), `email`, `password` (8–128 chars),
`roles` (≥ 1 of the eight values; duplicates are collapsed).

---

## Running the tests

Tests use a **real PostgreSQL database** because the behaviour under test (unique email,
unique user/role pairs, role `CHECK` constraint, timezone-aware timestamps) lives in the
migration. Each test runs inside a transaction that is rolled back, so data is never lost.

```bash
# one-time: a separate database for tests
createdb -h localhost -U krishima krishima_test     # or: docker compose exec db createdb -U krishima krishima_test

# Alembic reads DATABASE_URL (or POSTGRES_*), so point it at the test database
export DATABASE_URL="postgresql+psycopg://krishima:krishima@localhost:5432/krishima_test"
alembic upgrade head

export TEST_DATABASE_URL="$DATABASE_URL"
pytest -v
```

With Docker Compose only:

```bash
docker compose exec db createdb -U krishima krishima_test
export DATABASE_URL="postgresql+psycopg://krishima:krishima@localhost:5432/krishima_test"
alembic upgrade head
export TEST_DATABASE_URL="$DATABASE_URL"
pytest -v
```

`pytest` skips (rather than fails) when `TEST_DATABASE_URL`/`DATABASE_URL` is unset or the
database has no `alembic_version` table, so a fresh checkout never fails for the wrong reason.

Covered cases: successful registration with multiple roles, all eight roles, email
normalization/duplicate email (409), invalid role (422), missing roles (422), short
password (422), Argon2id hashing, valid login (JWT claims), wrong password (401),
unknown email (401), protected profile (200), missing/invalid/expired token (401),
token for a non-existent user (401), `require_roles` allow/deny/anonymous, and
`/health` returning 200, 503, plus DB-backed endpoints returning 503 (not 500) during
an outage.

Phase 2 adds 34 listing tests: quintal→kg conversion (including `quintal`, `quintals`,
`QTL`, `q` aliases), kg input stored as-is, `Decimal` price serialised as a string,
3-decimal price rejection, crop/district normalisation, unknown crop/district (422),
past pickup date (422), zero quantity (422), non-farmer publish (403), anonymous (401),
buyer and retailer search, district/price filters, closed listings excluded from search,
farmer blocked from marketplace search (403), pagination, owner edit, **other farmer
edit/close → 404**, edit-after-close (409), double close (409), empty update (422),
quantity-update-without-unit (422), closed-listing visibility (buyer 404 / owner 200),
`/mine` scoping, catalogue endpoints, and a direct DB assertion that `quantity_kg` and
`price_per_kg` are `numeric`, not float.

Total suite: **267 tests** (23 auth + 6 config + 34 listings + 42 orders + 35 warehouses + 48 hiring + 39 equipment + 40 posts).
The current total at `0016_harvest_lots` is **489 passed, 1 skipped** (490 collected) —
Phases 3 onwards add to this baseline; each phase's count is recorded in its own
verification log, and the current per-file breakdown is in the
[Phases 10–15 verification log](#verification-log--phases-1015).

Phase 3 adds 41 order/delivery tests: request leaves stock unchanged, price snapshot is
immutable after a listing edit, quintal requests normalised, retailer can order, farmer
cannot order (403), over-request (422), closed listing (409), confirm deducts, repeated
confirm deducts once, insufficient stock (409), other farmer confirm (404), buyer confirm
(403), confirm after close (409), quantity edits preserve committed stock, reduction below
committed (409), buyer/farmer cancel, release once on cancel, cancel after pickup (409),
cancel cancels an assigned shipment, stranger cancel (404), `/mine` and `/received`
scoping, transporter assignment rules, one shipment per order, full delivery flow,
four invalid transitions (409), terminal shipment, non-assigned transporter (404),
farmer/buyer read shipment history, completed order not cancellable, **delivered stock
counts against quantity edits** (`test_delivered_stock_counts_against_quantity_edits`:
2000 kg listing, 500 kg delivered, edit to 1800 kg leaves 1300 kg; below 500 kg → 409),
plus **real cross-connection concurrency tests** (below).

Concurrency tests use an `isolated_client` fixture that lets each HTTP request commit on
its own pooled connection (`TRUNCATE` before/after keeps it self-contained):

| Test | Setup | Expectation |
| --- | --- | --- |
| `test_concurrent_confirmation_only_one_wins` | 500 kg, two 300 kg requests confirmed in parallel | exactly one `200`, one `409`, **200 kg remains** |
| `test_concurrent_cancel_and_pickup` | cancel and pickup racing | one wins, stock released at most once, loser gets `409` |
| `test_stock_never_goes_negative_under_load` | 500 kg, five 200 kg confirmations | exactly two succeed, **100 kg remains** |

The concurrency test was validated by temporarily removing the row lock and stock guard:
it then failed with both confirmations returning `200` and one request silently lost.

Phase 5A adds 35 warehouse tests: operator-only listing creation (403 for other roles),
invalid storage type (422), district/storage-type filters, inactive warehouses hidden,
cross-operator edit (404), rate and total snapshot (7 nights x 300 kg x 0.75 = 1575.00,
unchanged after a later rate edit), requests reserving nothing, past start date (422),
`end_date <= start_date` (422), quantity above total capacity (422), confirmation
reserving capacity, overlapping confirmations (409), **non-overlapping consecutive days
both confirming with 200 kg free per day**, ranges that only touch at the boundary,
idempotent confirmation, requester confirm (403), cross-operator confirm (404),
cancellation releasing capacity, operator cancellation, repeat cancel (409), cancel on
or after the start date (409, clock-independent), stranger cancel (404), capacity
reduction below peak (409), **capacity edits measured by peak not sum**, capacity
increase unblocking a pending request, `/mine` and `/operator` scoping, half-open
availability days, and two **real cross-connection concurrency tests**:

| Test | Setup | Expectation |
| --- | --- | --- |
| `test_concurrent_confirmation_only_one_wins` | 500 kg warehouse, two overlapping 300 kg requests confirmed in parallel | exactly one `200`, one `409`, peak occupancy 300 kg / 200 kg free |
| `test_concurrent_confirm_and_cancel_never_overbooks` | confirm of B racing cancel of A | never exceeds capacity; occupancy 0 or 300 kg |

Validated the same way: removing the warehouse row lock made both confirmations succeed
and overbooked a 500 kg warehouse to 600 kg.

Phase 5B adds 48 hiring tests: worker profile create/upsert/patch (403 for non-workers,
404 when absent), skill normalisation and dedup, district validation, job publishing
(farmer and warehouse operator; 403 for workers), `end_date <= start_date` (422) and past
start (422), district+skill search, closed jobs excluded, application snapshots terms
(unchanged after the job changes), **duplicate application (409)**, apply to closed job,
`/applications/mine` scoping, cross-account reads (404), hire fills a position, second
applicant for the filled position (409), idempotent hire, **worker double-booked on
overlapping jobs (409)**, **adjacent jobs both accepted**, cross-employer hire (404),
self-hire (403), hire into a closed job, reject (idempotent), rejected-cannot-be-hired,
withdraw pending (409 on repeat, 409 for a hire), hire cancellation releasing the
position (and only once), employer cancellation, cancelled hire unblocking an overlapping
job, cancel after start (409, clock-independent), closed job keeps hires visible, and
employer-only applicant listing.

Three **real cross-connection concurrency tests**:

| Test | Setup | Expectation |
| --- | --- | --- |
| `test_two_applicants_race_for_last_position` | 1 position, two applicants hired in parallel | exactly one `200`/one `409`; `hired_count == 1` |
| `test_two_employers_race_to_hire_same_worker` | overlapping dates, two employers | exactly one hire succeeds |
| `test_concurrent_hire_and_cancel_never_double_books` | cancel of one hire racing a new hire | never two overlapping active hires |

Validated by sabotage: removing the user-row and job-row locks made **both applicants
hired into a single position** and **the same worker double-booked**.

Phase 5C adds 39 equipment tests: owner-only publishing (403 for other roles), invalid
equipment type, edit and pause/reactivate, cross-owner edit (404), paused machines hidden
from search, type/district filters, search excluding machines booked in the window,
date-pair validation, buyer cannot search (403), **availability exposing only date ranges**
(no renter id/price), quote snapshot (3 days x 1200 = 3600.00) unchanged after a rate
edit, **pending requests leaving the calendar free**, request on booked dates (409),
`end_date <= start_date` (422), past start (422), owner cannot rent their own machine
(403), confirmation booking dates, idempotent confirmation, overlapping confirm (409),
**adjacent rentals both confirming**, cross-owner confirm (404), renter confirm (403),
paused machine blocking confirmation, pausing keeping confirmations visible,
cancellation releasing dates, owner cancellation, cancel-once, cannot cancel a pending
request, cancel after start (409, clock-independent), stranger cancel (404), `/mine` and
`/owner` scoping, owner-only calendar, and the types endpoint.

Two **real cross-connection concurrency tests**:

| Test | Setup | Expectation |
| --- | --- | --- |
| `test_concurrent_confirmation_only_one_wins` | two overlapping rentals confirmed in parallel | exactly one `200`/one `409`; one booked range |
| `test_concurrent_confirm_and_cancel_never_double_books` | cancel racing a confirm | never two confirmed rentals on one machine |

Validated by sabotage: removing the equipment row lock made **both overlapping
confirmations succeed on the same machine**.

Phase 5D adds 40 post tests: a Farmer and a Content Creator can publish, all four
signed-in roles can author, anonymous cannot, text posts need a body, video posts need a
caption, unknown category/language rejected, **draft hidden from other accounts (404)
and absent from the feed**, published visible to every role, **cross-account edit,
publish, unpublish and delete all 404**, `/mine` includes drafts, title search,
category and language filters, unknown filter values rejected, unpublish removing the
post from the feed and from direct view, unpublish-a-draft (409), re-publish keeping the
first publication time, catalogue endpoints, the signed-upload ticket (server-generated
path, 25 MB limit, `video/mp4`), **publish blocked before verification (409)** in both
the no-upload and ticket-only states, publish allowed after verification,
**oversized file (422)**, **wrong media type (422)**, **non-MP4 content (422)**,
**missing object (422)**, text posts cannot request an upload, cross-account upload
requests (404), playback URL for published video, **draft preview only for the author**,
unpublish stopping new playback links, storage-disabled 503, re-upload deleting the
replaced object, and author-only delete cleaning up the stored file.

Verification uses a **fake storage layer** for deterministic size/format branches, plus
one `test_live_storage_roundtrip` against real Supabase Storage (signed upload, verify,
publish, playback, cleanup) that runs when storage is configured and skips otherwise. 

Phase 6A adds 22 voice-draft tests against a **fake AI provider** (`tests/test_voice_draft.py`,
audiotape served by `stub_ai_server.py`): farmer-only access (403 for buyer/retailer/
transporter/anonymous), Hindi transcription, Hinglish transcription, quintal→kg conversion
(20 → 2000), per-quintal→per-kg price conversion (2400 → 24.00), crop and district matched
against the catalogues (`Pyaz` → onion, `Nashik` → Nashik), **unclear price unit flagged**,
**relative pickup date flagged**, missing fields reported, a fully specified clip producing
no missing/ambiguous entries, unsupported MIME (`text/plain`), non-audio content, oversized
file (11 MB → 413), clip over the duration limit (422), provider error → 503 with a
human-readable message, provider timeout → 503, provider returning non-JSON → 503,
`Decimal` output serialised as strings, temp file removed in every branch (success and
failure), and **zero listings created after a draft**.

One `test_live_ai_smoke` runs a short synthetic Hindi clip against the real provider when
`AI_API_KEY` is set and **skips otherwise** (it skipped in this run — no dev key). 

## Retailer Workspace (backend, Phase 1 + 2)

On top of Phase 24/25 (shops, products, farm-supply orders, low-stock), this sprint adds the
seller-side machinery a shop needs to run a counter. **UI is deliberately out of scope.**

**Shop profile.** `POST /shops` and `PATCH /shops/{id}` now take `address`, `latitude`/`longitude`
(a pin is all-or-nothing), `contact_phone`, `opening_hours` (a day map, partial weeks allowed),
`opening_hours_note`, `payment_mode` (`cash`/`upi`/`bank_transfer`/`pay_later`) and
`payment_reference`. `verification_status` exists and is always `unverified` — there is no
reviewer yet. The payment instruction is snapshotted on each order as `payment_instruction`;
the platform still moves no money.

**Batches.** `POST/GET /shop/products/{id}/batches`. Sellable stock is
`stock_units` (the untracked pool) **+ units in every non-expired batch**; expired units are
reported as `expired_units` and are never sellable and never allocated. Existing products have
no batches and behave exactly as before, so **old stock stays sellable**. The owner's
`stock_units` edits touch only the pool, so a stale product form cannot erase a receipt.
Low-stock (`low_stock=true`, the notification and the dashboard count) uses the same sellable
number. Allocation at confirmation is **first-expiry-first-out**, batches before the pool, and
every unit taken is written to `shop_order_allocations` so cancellation restores that exact
batch. A batch expires at the end of its `expiry_date`, on the **India** calendar
(`india_today`), the same date the crop calendar uses.

**Fulfilment.** `fulfilment` is `pickup` or `delivery` (`delivery_requested` still works).
Pickup: requested → confirmed → collected. Delivery: requested → confirmed → delivered, and
delivery completes the order (`collected`). The table is one dict in `app/core/storefront.py`
and each order reports `allowed_actions`.

**Agreed pricing.** Quantity, unit price and total are snapshotted on the order (as before).
`POST /shop-orders/{id}/price` corrects quantity/price on a **requested** order only; it
recomputes the total server-side and appends the replaced agreement to
`shop_order_price_revisions`, which the single-order read returns as `history`. The product's
price and every other order are untouched — a later edit never rewrites a farmer's purchase.

**Dashboard, customers, reports.** `GET /retailer/dashboard` (actionable requests, stock,
low-stock, expired and expiring counts, today's totals), `GET /retailer/reports/sales`
(`granularity=day|month|year`, explicit `start`/`end` or `period=this_month&offset=-1`),
`GET /retailer/customers` and `/retailer/customers/{farmer_id}` (this shop only), and
`GET/POST /retailer/orders/{id}/payments` for **recorded** payments. **Order value** counts
sales (`confirmed`/`collected`) dated by `confirmed_at`; **payments received** counts receipts
dated by `received_at`. They are reported separately and never summed; requests, cancellations
and declines are counted as exclusions, not revenue.

Tests: `tests/test_retailer_workspace.py` (52 cases) covers profile round-tripping and
validation, owner isolation, unbatched stock, expiry exclusion, FIFO allocation, pool fallback,
same-batch restore, a **concurrent confirmation race over batch units**, both transition sets,
price history isolation, dashboard/sales/customer scoping, and payment scoping. The Phase 24/25
suites (`test_shops`, `test_shop_orders`, `test_low_stock`, `test_low_stock_notifications`,
`test_farm_supplies`) pass unchanged.

### Verification log — Retailer Workspace (Phase 1 + 2)

Run against a **disposable local PostgreSQL** (Homebrew PostgreSQL 16 on `127.0.0.1:5433`,
database `krishima_retailer_test`, freshly created and migrated). The harness needs *both*
`DATABASE_URL` and `TEST_DATABASE_URL` pointed at this database — some suites import
`SessionLocal` directly, which binds to `settings.sqlalchemy_database_uri` (`DATABASE_URL`),
not to the conftest engine (`TEST_DATABASE_URL`). Pointing only the latter leaves those tests
hitting whatever `.env` names (here, Supabase), which is a harness mistake, not a code fault.

| Check | Result |
| --- | --- |
| `alembic upgrade head` (from empty) | reaches `0039_retailer_workspace` cleanly |
| `alembic downgrade -1` → `upgrade head` | round-trips to `99fb92c09315` and back; `alembic check` then reports *No new upgrade operations detected* |
| Retailing suites (`test_retailer_workspace`, `test_shops`, `test_shop_orders`, `test_low_stock`, `test_low_stock_notifications`, `test_farm_supplies`, `test_warehouse_stock`) | **190 passed, 0 failed** |
| Full backend suite | **1159 ran — 0 failed, 4 skipped** (`PYTEST_EXIT=0`); the 4 skips are the live-AI and live-photo-storage smoke tests that need provider credentials |
| `openapi.json` re-dumped from the app | byte-identical to the committed copy (only a trailing newline differs); `openapi-typescript` regenerates `src/api/schema.d.ts` with **no diff** — types are in sync |

One pre-existing test outside this sprint, `tests/test_attendance.py::test_workday_uses_ist_not_utc`,
hardcoded `date(2026, 12, 4)` as "tomorrow" and started failing once the real date reached
2026-12-05 (the server correctly refused a past `start_date`). It was made date-relative
(freezing "now" to 20:30 UTC of the previous day so the IST date is today), preserving the
UTC→IST boundary check; the attendance file then passes 15/15.

## Operational notes

- `/health` runs `SELECT 1` on the application's engine; a DB outage returns `503`.
- Any `OperationalError` during a request (e.g. DB stopped mid-flight) is mapped to
  `503 {"detail": "Database unavailable"}` by an app-level exception handler, and
  `pool_pre_ping=True` reconnects automatically when PostgreSQL comes back.
- The app fails fast at startup if `JWT_SECRET_KEY` is missing or shorter than 32 chars.
- The app fails fast when `DATABASE_URL` is malformed (e.g. a Supabase `https://` project
  URL or an unreplaced `<db-password>` placeholder) instead of quietly using local Postgres.
- Bcrypt is not used; only Argon2id hashes are produced (`$argon2id$...`).
- Timestamps are stored as `TIMESTAMPTZ` (PostgreSQL `timestamp with time zone`).
- Listing quantities and prices are `NUMERIC` end-to-end (never `float`/`DOUBLE`), and
  the API serialises them as strings so JSON parsers cannot round them.
- `available_kg` is `quantity_kg` minus stock committed to confirmed orders (and drops on
delivery). The `available_kg <= quantity_kg` / `available_kg >= 0` `CHECK` constraints
  guard every transition.
- Order money and quantities are `NUMERIC`; `total_amount` is computed server-side from the
  snapshotted `price_per_kg` and never accepted from the client.

---

## Roadmap

- **Phase 2 — Crop listings and search. ✅ Done** — farmers publish/edit/close their own
  listings; buyers and retailers search active listings by crop and district; kg/quintal
  input converted to kg; `NUMERIC`/`Decimal` for quantities and money.
- **Phase 3 — Orders, stock, and delivery. ✅ Done** — price snapshots, transactional
  confirmation with row locking, single-release cancellation, listing edits that preserve
  committed stock, transporter assignment, forward-only shipment states with history, and
  distinct order/shipment statuses.
- **Phase 4 — React frontend. ✅ Done** — Vite + React + TypeScript + Tailwind,
  mobile-first, TypeScript types generated from the OpenAPI schema, one authenticated
  API client, dev proxy, and verified end to end in a browser.
- **Phase 5A — Warehouse listings and storage bookings. ✅ Done** — storage listings,
  half-open booking dates, peak-concurrent capacity with row-locked confirmation,
  cancellation before the start date, and capacity edits validated against confirmed
  bookings.
- **Phase 5B — Worker profiles and job hiring. ✅ Done** — worker profiles, job publishing
  with half-open work dates, applications with snapshotted terms, capacity and
  availability enforced under a consistent lock order, withdraw/cancel, and closed jobs
  that keep hires visible.
- **Phase 5C — Equipment listings and rentals. ✅ Done** — one listing per machine,
  half-open rental dates, quoted totals, exclusive-date confirmation under a row lock,
  cancellation before the start date, and pause/reactivate with existing bookings kept.
- **Phase 5D — Farming posts and in-app video. ✅ Done** — a Learn feed for all eight
  account types, drafts with author-only preview, MP4 uploads via signed Supabase Storage
  URLs with server-side verification, and short-lived signed playback links.
- **Phase 6A — Hindi voice-to-listing draft. ✅ Done** — farmer-only `POST
  /api/v1/ai/listing-draft`, backend-configured transcription and extraction, catalogue
  normalisation, decimal unit and price conversion, ambiguity flags, and a review-first
  voice recorder in the listing form. No listing is published by the AI call.
- **Phase 6B+ — further AI.** A permission-checked order assistant, sourced mandi price
  comparisons, and demand forecasting once enough completed orders exist.
- **Phase 8A — Pickup details, delivery receipt, and order issues. ✅ Done** — the farmer
  publishes a pickup window, address and contact instructions that stay editable until
  pickup; the assigned transporter and the buyer see what they need, in India time; the
  buyer confirms receipt after delivery (one receipt per order, double taps harmless);
  and the buyer can report a delay, short quantity, quality or other problem that the
  farmer answers and the buyer closes. Five new notification kinds, all idempotent.
- **Phase 9 — Pilot feedback and the operator support desk. ✅ Done** — a **Give feedback**
  form on every screen (screen pre-filled, optionally linked to one of the caller's own
  orders), a private *My feedback* list, and a support desk that only user ids listed in
  `SUPPORT_OPERATOR_IDS` can open: an unreviewed queue with one-tap *Mark reviewed*, a
  read-only view of existing order issues, and queue counts. Configuration, not a role;
  an ordinary account is `403` on every `/support/*` route.
- **Phase 10 — Manual payment tracking. ✅ Done** — farmer-set delivery charge, buyer
  submission with method/reference and a stale-total guard (`409`), farmer confirmation,
  an append-only payment event log, derived `next_action`, and a read-only operator
  reconciliation view. No gateway; no money moves.
- **Phase 11 — Transport quotes and delivery proof. ✅ Done** — the assigned transporter
  quotes a trip charge (farmer accepts/declines, one open quote, superseded on revision)
  and attaches a server-verified delivery photo when marking the goods delivered.
- **Phase 12 — Reporting and moderation. ✅ Done** — any account can report a post;
  moderators listed in `MODERATOR_USER_IDS` (configuration, not a role) dismiss reports
  and hide/restore posts, with a full audit trail.
- **Phase 13 — Farms and crop cycles. ✅ Done** — farms with acres/hectares and crop
  cycles under them, a land-fit rule enforced under a farm row lock, and marking a cycle
  harvested with its real date.
- **Phase 14 — Crop calendar and activities. ✅ Done** — scheduled farm tasks per cycle,
  calendar views computed against the India date, idempotent complete/cancel, and per-crop
  history.
- **Phase 15 — Harvest lots and harvest-linked listings. ✅ Done** — record what was
  harvested from a cycle (kg or quintals, stored in kg), list only from that stock under a
  row lock, release unsold stock on close, and return a cancelled order's stock to the lot
  exactly once.
- **Phase 27 — Government schemes catalog. ✅ Done** — a staff-managed catalog of government
  schemes with **national / state (+ district) coverage**, a farmer-facing directory filtered
  by state, district and category, a single derived action per scheme, a read-only document
  checklist, official source + last-verified date, and a per-account **saved** list. An entry
  cannot be published without an official source URL and a verification date. No personal
  documents are collected.
- **Worker Account sprint (backend). ✅ Done** — employer **invitations** (distinct `invited`
  status, reusing the same hire pipeline), worker **availability** windows that block a
  conflicting hire, **My Work** (current/upcoming/completed), a worker **dashboard** and
  **earnings** (pending vs received, daily + monthly, hourly with 0.25 h half-up rounding),
  `experience_years` on the profile, category + date filters on job search, an *active-claim*-
  only duplicate rule, and a private **worker support desk** (`worker_cases` thread). Migration
  `0040_worker_account`; `tests/test_worker_account.py` adds 22 tests.

---

## What is in the Worker Account sprint

The **backend** worker experience, built additively on Phase 5B (worker profiles, jobs,
applications) and the attendance/wage pipeline. It reuses the existing assignment record
(`job_applications`) so an invitation and an application feed the *same* hire, attendance and
wage path — no parallel tables and no double hiring. Business dates are **Asia/Kolkata**
(`india_today`); event instants stay UTC. Migration **`0040_worker_account`** (applied from
`0039_retailer_workspace`).

| Area | Delivered |
| --- | --- |
| Profile experience | `worker_profiles.experience_years` (nullable, `0–70`; out of range → `422`) alongside the existing skills, district, expected daily rate and bio |
| Job search | `/jobs` gains a `category` filter (crop-activity vocabulary mapped to the skill slugs) and an `available_from` / `available_to` date window (half-open overlap) |
| Duplicate rule | Only an **active** claim (`applied` / `invited` / `hired`) blocks a second application — enforced by a partial unique index. A withdrawn or rejected row is revived on re-apply, so there is still one row per job/worker |
| Invitations | Employer invites a worker to a job they own (`source='invitation'`, status `invited`); the worker accepts (becomes a hire through the *same* capacity/overlap/availability checks) or declines. Idempotent re-invite; a non-worker is `422`; another employer's job is `404` |
| Availability | `worker_availability_blocks`, half-open `[start, end)`. A hire whose dates overlap a block is refused (`409`); **unlisted dates stay bookable**, preserving current behaviour |
| My Work | `GET /hiring/my-work` groups the worker's hires into **current / upcoming / completed** against the India date |
| Dashboard | `GET /hiring/dashboard` — available jobs, pending invitations/applications, current/upcoming/completed assignments, pending/received wages, unread notifications |
| Earnings | `GET /hiring/earnings` — pending vs received totals plus **daily** and **monthly** buckets; `earned` is dated by the IST workday, `received` by `paid_at`, pending = earned − received (floored at 0) |
| Hourly wages | Assignments persist `rate_unit` (`daily` / `hourly`) and `agreed_rate`; `WagePayment` computes hourly pay as `agreed_rate × payable_hours`, where hours = check-out − check-in **rounded to the nearest 0.25 h, half-up**. An overnight shift is attributed entirely to the check-in workday. Daily wages remain `rate × approved_days` |
| Support desk | `worker_cases` (+ an append-only `worker_case_messages` thread) raised against the worker's **own** assignment. Private to the worker and support staff; the employer and other workers get `404`/`403`. A support reply may resolve the case; a worker reply reopens it |
| Notifications | New hiring notifier (no order FK) with kinds `job_invitation`, `invitation_decided`, `attendance_approved`, `wage_paid`, `worker_case_reply` — all idempotent on the event key |

### Endpoints

| Method | Path | Who | Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/v1/hiring/jobs/{id}/invitations` | employer | Invite a worker (`409` when closed/full/already claimed, `422` for a non-worker) |
| `GET` | `/api/v1/hiring/jobs/{id}/invitations` | employer | Pending invitations on your job |
| `GET` | `/api/v1/hiring/invitations/mine` | worker | Invitations waiting for your answer (`?only_pending=`) |
| `POST` | `/api/v1/hiring/invitations/{id}/accept` | invited worker | Accept → becomes a hire (same capacity/overlap checks) |
| `POST` | `/api/v1/hiring/invitations/{id}/decline` | invited worker | Decline |
| `GET` | `/api/v1/hiring/availability` | worker | Your unavailability windows |
| `PUT` | `/api/v1/hiring/availability` | worker | Add a window (`409` on an identical one) |
| `DELETE` | `/api/v1/hiring/availability/{id}` | worker | Remove a window |
| `GET` | `/api/v1/hiring/my-work` | worker | current / upcoming / completed |
| `GET` | `/api/v1/hiring/dashboard` | worker | Summary counts and wage totals |
| `GET` | `/api/v1/hiring/earnings` | worker | Pending/received, daily + monthly |
| `POST` | `/api/v1/hiring/worker-cases` | worker | Raise a case on your own assignment |
| `GET` | `/api/v1/hiring/worker-cases` | worker | Your cases (`?status=`, paging) |
| `GET` | `/api/v1/hiring/worker-cases/{id}` | worker | One case with its thread |
| `POST` | `/api/v1/hiring/worker-cases/{id}/reply` | worker | Reply (reopens a resolved case) |
| `GET` | `/api/v1/support/worker-cases` | support staff | Queue (`?status=`, `?category=`, paging) |
| `GET` | `/api/v1/support/worker-cases/{id}` | support staff | One case with its thread |
| `POST` | `/api/v1/support/worker-cases/{id}/reply` | support staff | Reply (`?resolve=true` marks it resolved) |

Worker-case categories: `wage`, `attendance`, `workplace`, `other`.

### Worked example — invite → accept → pay

```bash
# Employer invites a worker to a job they own (201, status 'invited', source 'invitation')
curl -s -X POST http://localhost:8000/api/v1/hiring/jobs/1/invitations \
  -H "Authorization: Bearer $FARMER" -H 'Content-Type: application/json' \
  -d '{"worker_id":42,"message":"Please join the harvest"}'

# The worker sees it, then accepts -> status 'hired'
curl -s http://localhost:8000/api/v1/hiring/invitations/mine -H "Authorization: Bearer $WORKER"
curl -s -X POST http://localhost:8000/api/v1/hiring/invitations/7/accept \
  -H "Authorization: Bearer $WORKER"

# After attendance is approved and the wage recorded, the worker's earnings show it
curl -s http://localhost:8000/api/v1/hiring/earnings -H "Authorization: Bearer $WORKER"
# {"pending_total":"0.00","received_total":"450.00","daily":[...],"monthly":[...], ...}
```

### Verification log — Worker Account

Run against a **disposable local PostgreSQL** (Homebrew PostgreSQL 16 on `127.0.0.1:5433`,
database `krishima_test`, freshly created and migrated). Both `DATABASE_URL` and
`TEST_DATABASE_URL` point at it, so suites that import `SessionLocal` directly also hit the
disposable database; `tests/conftest.py` refuses to run when they differ.

| Check | Result |
| --- | --- |
| `alembic upgrade head` (from empty) | reaches `0040_worker_account` cleanly |
| `alembic downgrade 0039_retailer_workspace` → `upgrade head` | round-trips; `alembic check` then reports *No new upgrade operations detected* |
| New file `tests/test_worker_account.py` | **22 passed** — profile experience; category + date search; duplicate/idempotency; both lifecycles end-to-end; availability block; concurrent accept for the last position = one `200` / one `409`; hourly rounding (97 min → 1.50 h → ₹180.00); pending vs received with no double count; cross-account isolation; private support desk; rating requires completion and is not duplicated |
| Full backend suite | **1181 collected, exit 0 — 0 failed, 4 skipped** (the live-provider smoke tests) |
| `openapi.json` re-dumped | includes the invitation, availability, my-work, dashboard, earnings and worker-case endpoints; `frontend/src/api/schema.d.ts` regenerated to match |

The 4 skips are the pre-existing live-provider smoke tests (AI and photo storage) that need
provider credentials.
