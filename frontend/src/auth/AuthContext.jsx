import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { authLogin, authLogout, authMe, authRegister } from '../services/api.js';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [status, setStatus] = useState('checking');
  const [csrfToken, setCsrfToken] = useState('');

  const restore = useCallback(async (signal) => {
    try {
      const result = await authMe({ signal });
      setUser(result.user);
      setCsrfToken(result.csrf_token || '');
      setStatus('ready');
      return result.user;
    } catch (error) {
      if (error.name !== 'AbortError') {
        setUser(null);
        setCsrfToken('');
        setStatus('ready');
      }
      return null;
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    restore(controller.signal);
    return () => controller.abort();
  }, [restore]);

  const login = useCallback(async (credentials) => {
    const result = await authLogin(credentials);
    setUser(result.user);
    setCsrfToken(result.csrf_token || '');
    return result.user;
  }, []);

  const register = useCallback(async (details) => {
    const result = await authRegister(details);
    setUser(result.user);
    setCsrfToken(result.csrf_token || '');
    return result.user;
  }, []);

  const logout = useCallback(async () => {
    try {
      await authLogout(csrfToken);
    } finally {
      setUser(null);
      setCsrfToken('');
    }
  }, [csrfToken]);

  const value = useMemo(() => ({ user, status, login, register, logout, restore }), [user, status, login, register, logout, restore]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used inside AuthProvider.');
  return context;
}
