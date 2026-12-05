import { useContext } from 'react'
import { AuthContext, type AuthState } from './context'

/** Access the signed-in user, their roles, and auth actions. */
export function useAuth(): AuthState {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>')
  return ctx
}
