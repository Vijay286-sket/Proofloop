"use client";

import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { apiRequest, UserProfile } from "@/lib/api";

interface AuthContextValue {
  token: string | null;
  user: UserProfile | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, fullName: string, password: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);
const TOKEN_KEY = "proofloop_access_token";

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(null);
  const [user, setUser] = useState<UserProfile | null>(null);
  const [loading, setLoading] = useState(true);

  const loadUser = useCallback(async (tok: string) => {
    try {
      const profile = await apiRequest<UserProfile>("/api/v1/auth/me", { token: tok });
      setUser(profile);
      setToken(tok);
    } catch {
      sessionStorage.removeItem(TOKEN_KEY);
      setToken(null);
      setUser(null);
    }
  }, []);

  useEffect(() => {
    const stored = typeof window !== "undefined" ? sessionStorage.getItem(TOKEN_KEY) : null;
    if (stored) {
      loadUser(stored).finally(() => setLoading(false));
    } else {
      setLoading(false);
    }
  }, [loadUser]);

  const login = useCallback(
    async (email: string, password: string) => {
      const res = await apiRequest<{ access_token: string }>("/api/v1/auth/login", {
        method: "POST",
        body: { email, password },
      });
      sessionStorage.setItem(TOKEN_KEY, res.access_token);
      await loadUser(res.access_token);
    },
    [loadUser],
  );

  const register = useCallback(
    async (email: string, fullName: string, password: string) => {
      await apiRequest<UserProfile>("/api/v1/auth/register", {
        method: "POST",
        body: { email, full_name: fullName, password },
      });
      await login(email, password);
    },
    [login],
  );

  const logout = useCallback(() => {
    sessionStorage.removeItem(TOKEN_KEY);
    setToken(null);
    setUser(null);
  }, []);

  return (
    <AuthContext.Provider value={{ token, user, loading, login, register, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}
