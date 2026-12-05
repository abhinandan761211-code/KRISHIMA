# Staff permissions: support and moderation

Internal capabilities are stored in the database, not in the environment.

| Capability | Table row | Opens |
|---|---|---|
| `support` | `user_staff_permissions.permission = 'support'` | Support Desk (`/api/v1/support/*`) **and** Payment Review (`/api/v1/support/payments/reconciliation`) |
| `moderation` | `user_staff_permissions.permission = 'moderation'` | Post moderation (`/api/v1/moderation/*`) |

They are deliberately independent: support-only staff cannot moderate, and
moderation-only staff cannot open Payment Review.

## How access is resolved

On **every request**, `app.api.deps` reads the caller's permissions from the database:

1. A **Super Admin** holds both permissions implicitly.
2. Otherwise, the permissions granted to the account directly.

The JWT carries only the account id, so revoking a permission blocks the very next
request even if the token is still valid. No re-login is needed, and nothing is cached.

`GET /api/v1/users/me` reports the result as `support.is_operator` and
`support.is_moderator`, so a client can hide links it cannot use. Those flags are
computed the same way, on the same request.

## Migrating the old allowlists

Before this change, access came from two environment variables:

- `SUPPORT_OPERATOR_IDS`
- `MODERATOR_USER_IDS`

They are **still honoured** as a compatibility source, so existing operators keep
working immediately after deploying. Move them onto database permissions before
switching environments, then remove them.

### Before the switch

1. Deploy this revision (`0027_staff_permissions`) to the target environment. The
   allowlists remain in effect, so nobody loses access during the move.
2. For each id in `SUPPORT_OPERATOR_IDS`, grant the `support` permission.
3. For each id in `MODERATOR_USER_IDS`, grant the `moderation` permission.
4. Verify with `GET /api/v1/users/me` on each account: `is_operator` /
   `is_moderator` must still be `true`.
5. Only then remove the ids from the environment variables.

### Granting

A Super Admin (see `python -m app.cli bootstrap-super-admin --email …`) calls:

```bash
curl -X POST "$BASE/api/v1/staff/permissions/support/42" \
  -H "Authorization: Bearer $SUPER_ADMIN_TOKEN"

curl -X POST "$BASE/api/v1/staff/permissions/moderation/42" \
  -H "Authorization: Bearer $SUPER_ADMIN_TOKEN"
```

`{permission}` is `support` or `moderation`; `{user_id}` is the account's numeric id
(the value listed in the old environment variable).

Revoking is the same URL with `-X DELETE`.

Both calls are idempotent: repeating one returns `200` with `"changed": false` and
writes no second audit event.

### Finding ids from the old allowlists

The allowlists hold numeric user ids. To confirm which account an id belongs to:

```sql
SELECT id, name, email FROM users WHERE id = ANY('{1,2,3}');
```

### Auditing the migration

Every grant lands in `staff_role_audit` with `role = 'support'` or `'moderation'`,
`action = 'grant'`, the acting Super Admin, the target user and a timestamp. Read it at:

```
GET /api/v1/staff/audit?limit=100
```

An `actor_source` of `api` means it came from the API; `cli` means the bootstrap
command created the first Super Admin.

## Removing the allowlists

Once every operator has a database permission, delete `SUPPORT_OPERATOR_IDS` and
`MODERATOR_USER_IDS` from the environment. After that, the database is the only source
of access, and `has_support` / `has_moderation` reduce to the permission check alone.

If an environment is left with a stale id in the allowlist, that account keeps access
regardless of the database. Check with:

```sql
SELECT u.id, u.email
FROM users u
LEFT JOIN user_staff_permissions p
  ON p.user_id = u.id AND p.permission IN ('support', 'moderation')
WHERE p.id IS NULL;
```

and compare against the environment variables.
