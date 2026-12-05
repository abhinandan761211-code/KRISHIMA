import { createContext } from 'react'
import type { Role, User } from '../api/types'

export interface AuthState {
  user: User | null
  loading: boolean
  /** Set when the backend reported an expired/invalid session. */
  sessionExpired: boolean
  login: (email: string, password: string) => Promise<User>
  register: (input: { name: string; email: string; password: string; roles: Role[] }) => Promise<User>
  logout: () => void
  refresh: () => Promise<void>
  clearSessionNotice: () => void
}

export const AuthContext = createContext<AuthState | null>(null)
