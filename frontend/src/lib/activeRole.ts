import { dashboardsFor, type Role } from '../api/types'

/**
 * Which role the caller is acting as, derived from the page they are on.
 *
 * The same account may hold several roles (a farmer who also transports), and the
 * pilot needs that to be obvious rather than implied: the header names the active
 * role and the menu switches it in one tap.
 */
const ROLE_FOR_PATH: { prefix: string; roles: Role[] }[] = [
  { prefix: '/farmer', roles: ['farmer'] },
  { prefix: '/transporter', roles: ['transporter'] },
  { prefix: '/market', roles: ['buyer', 'retailer'] },
  { prefix: '/orders', roles: ['buyer', 'retailer'] },
  { prefix: '/warehouse', roles: ['warehouse_operator'] },
  { prefix: '/worker', roles: ['worker'] },
  { prefix: '/equipment-owner', roles: ['equipment_owner'] },
  { prefix: '/creator', roles: ['content_creator'] },
]

export function activeRole(pathname: string, roles: Role[]): Role | null {
  for (const entry of ROLE_FOR_PATH) {
    if (pathname.startsWith(entry.prefix)) {
      return entry.roles.find((r) => roles.includes(r)) ?? entry.roles[0]
    }
  }
  return dashboardsFor(roles)[0]?.role ?? null
}
