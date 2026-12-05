import { useCallback, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { api, ApiError, getToken, setToken, setUnauthorizedHandler } from '../api/client'
import type { Role, User } from '../api/types'
import { AuthContext, type AuthState } from './context'

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [loading, setLoading] = useState(true)
  const [sessionExpired, setSessionExpired] = useState(false)

  const logout = useCallback(() => {
    setToken(null)
    setUser(null)
  }, [])

  // Roles come from the API, never from client-side guesses.
  const refresh = useCallback(async () => {
    if (!getToken()) {
      setUser(null)
      setLoading(false)
      return
    }
    try {
      setUser(await api.me())
    } catch (err) {
      if (err instanceof ApiError && err.code === 'expired') setSessionExpired(true)
      setUser(null)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setUser(null)
      setSessionExpired(true)
    })
    void refresh()
    return () => setUnauthorizedHandler(null)
  }, [refresh])

  const login = useCallback(async (email: string, password: string) => {
    const token = await api.login(email, password)
    setToken(token.access_token)
    const me = await api.me()
    setUser(me)
    setSessionExpired(false)
    return me
  }, [])

  const register = useCallback(
    async (input: { name: string; email: string; password: string; roles: Role[] }) => {
      await api.register(input)
      return login(input.email, input.password)
    },
    [login],
  )

  const value = useMemo<AuthState>(
    () => ({
      user,
      loading,
      sessionExpired,
      login,
      register,
      logout,
      refresh,
      clearSessionNotice: () => setSessionExpired(false),
    }),
    [user, loading, sessionExpired, login, register, logout, refresh],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
