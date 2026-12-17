import { t } from "@shared/i18n";
import { createContext, startTransition, useCallback, useContext, useEffect, useLayoutEffect, useRef, useState, type PropsWithChildren } from "react";
import { ApiError, getAuthAccessToken, getErrorMessage, setAuthAccessToken, subscribeUnauthorized } from "@shared/api/httpClient";
import { updatePwaAppBadge } from "@shared/lib/pwaAppBadge";
import { authApi } from "@entities/auth";
import type { AuthLoginResult, AuthSession, LoginInput } from "@entities/auth";
import { disableForDevice, syncPushSubscription } from "@entities/employee-push/lib/pushSubscription";

type AuthStatus = "loading" | "authenticated" | "unauthenticated";

type AuthContextValue = {
  status: AuthStatus;
  session: AuthSession | null;
  bootstrapError: string | null;
  passwordChanged: boolean;
  completePasswordChange: () => void;
  login: (input: LoginInput) => Promise<AuthSession>;
  logout: () => Promise<void>;
  refreshSession: () => Promise<void>;
  replaceLoginResult: (result: AuthLoginResult) => void;
  setManagerWorkspaceMode: (mode: "pc" | "phone") => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);
const AUTH_TOKEN_STORAGE_KEY = "gf3.auth.access-token";

function readStoredAccessToken() {
  if (typeof window === "undefined") {
    return null;
  }

  try {
    const storedValue = window.localStorage.getItem(AUTH_TOKEN_STORAGE_KEY);
    return storedValue && storedValue.trim().length > 0 ? storedValue.trim() : null;
  } catch {
    return null;
  }
}

function persistAccessToken(token: string | null) {
  if (typeof window === "undefined") {
    return;
  }

  try {
    if (token && token.trim().length > 0) {
      window.localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, token.trim());
    } else {
      window.localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
    }
  } catch {
    // The session remains usable in memory when storage is unavailable.
  }
}

export function AuthProvider({ children }: PropsWithChildren) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [session, setSession] = useState<AuthSession | null>(null);
  const [sessionGeneration, setSessionGeneration] = useState(0);
  const [bootstrapError, setBootstrapError] = useState<string | null>(null);
  const [passwordChanged, setPasswordChanged] = useState(false);

  const generation = useRef(0);
  const modeExchangePending = useRef(false);
  const pushSyncController = useRef<AbortController | null>(null);
  const pushEmployeeId = status === "authenticated" && session?.role === "employee" ? (session.employeeId ?? null) : null;
  const previousBadgeEmployeeId = useRef<number | null>(null);
  useLayoutEffect(() => {
    if (status === "loading") return;
    if (pushEmployeeId === null || (previousBadgeEmployeeId.current !== null && previousBadgeEmployeeId.current !== pushEmployeeId)) {
      updatePwaAppBadge(0);
    }
    previousBadgeEmployeeId.current = pushEmployeeId;
  }, [status, pushEmployeeId]);
  useEffect(() => {
    if (!pushEmployeeId || sessionGeneration !== generation.current || !getAuthAccessToken()) return;
    const controller = new AbortController();
    pushSyncController.current = controller;
    void syncPushSubscription(pushEmployeeId, controller.signal, () => generation.current === sessionGeneration).catch(() => { /* Profile provides explicit retry. */ });
    return () => {
      controller.abort();
      if (pushSyncController.current === controller) pushSyncController.current = null;
    };
  }, [pushEmployeeId, sessionGeneration]);

  const applyUnauthenticatedState = useCallback((nextBootstrapError: string | null = null) => {
    startTransition(() => {
      setSession(null);
      setStatus("unauthenticated");
      setBootstrapError(nextBootstrapError);
    });
  }, []);

  const storeAccessToken = useCallback((token: string | null) => {
    const normalizedToken = token && token.trim().length > 0 ? token.trim() : null;
    if (getAuthAccessToken() !== normalizedToken) pushSyncController.current?.abort();
    setAuthAccessToken(normalizedToken);
    persistAccessToken(normalizedToken);
    return normalizedToken;
  }, []);

  const applyAuthenticatedState = useCallback((nextSession: AuthSession) => {
    const nextGeneration = generation.current;
    startTransition(() => {
      setPasswordChanged(false);
      setSession(nextSession);
      setSessionGeneration(nextGeneration);
      setStatus("authenticated");
      setBootstrapError(null);
    });
  }, []);

  const refreshSession = useCallback(async () => {
    const requestGeneration = ++generation.current;
    const activeToken = getAuthAccessToken() ?? readStoredAccessToken();
    if (!activeToken) {
      storeAccessToken(null);
      applyUnauthenticatedState(null);
      return;
    }

    storeAccessToken(activeToken);

    try {
      const nextSession = await authApi.session();
      if (requestGeneration !== generation.current) return;
      applyAuthenticatedState(nextSession);
    } catch (error) {
      if (requestGeneration !== generation.current) return;
      if (error instanceof ApiError && error.status === 401) {
        storeAccessToken(null);
        applyUnauthenticatedState(null);
        return;
      }

      applyUnauthenticatedState(getErrorMessage(error, t("Could not restore the current session.")));
    }
  }, [applyAuthenticatedState, applyUnauthenticatedState, storeAccessToken]);

  useEffect(() => subscribeUnauthorized(() => {
    generation.current++;
    storeAccessToken(null);
    applyUnauthenticatedState();
  }), [applyUnauthenticatedState, storeAccessToken]);

  useEffect(() => {
    void refreshSession();
    return () => { generation.current++; };
  }, [refreshSession]);

  useEffect(() => {
    const handleStorage = (event: StorageEvent) => {
      if (event.key !== AUTH_TOKEN_STORAGE_KEY && event.key !== null) return;
      generation.current++;
      setAuthAccessToken(null);
      applyUnauthenticatedState();
    };
    window.addEventListener("storage", handleStorage);
    return () => window.removeEventListener("storage", handleStorage);
  }, [applyUnauthenticatedState]);

  const login = async (input: LoginInput) => {
    const requestGeneration = ++generation.current;
    const result = await authApi.login(input);
    if (requestGeneration !== generation.current) throw new Error(t("Request was canceled."));
    storeAccessToken(result.accessToken);
    applyAuthenticatedState(result.session);
    return result.session;
  };

  const replaceLoginResult = (result: AuthLoginResult) => {
    generation.current++;
    storeAccessToken(result.accessToken);
    applyAuthenticatedState(result.session);
  };

  const logout = async () => {
    const logoutGeneration = ++generation.current;
    pushSyncController.current?.abort();
    if (session?.role === "employee") {
      try { await disableForDevice(() => generation.current === logoutGeneration); } catch { /* Local logout must finish when push is unavailable. */ }
    }
    if (logoutGeneration !== generation.current) return;
    storeAccessToken(null);
    applyUnauthenticatedState(null);
    try {
      await authApi.logout();
    } catch {
      // Local logout must finish even when the anonymous logout endpoint is unavailable.
    }
  };

  const setManagerWorkspaceMode = async (mode: "pc" | "phone") => {
    if (status !== "authenticated" || session?.role !== "manager" || modeExchangePending.current) {
      throw new Error(t("Mode change failed. Please try again."));
    }
    modeExchangePending.current = true;
    const requestGeneration = ++generation.current;
    try {
      const result = await authApi.changeManagerWorkspaceMode(mode);
      if (requestGeneration !== generation.current) throw new Error(t("Request was canceled."));
      replaceLoginResult(result);
    } finally {
      modeExchangePending.current = false;
    }
  };

  const completePasswordChange = () => {
    // The password reset has already revoked this token on the server.
    generation.current++;
    storeAccessToken(null);
    startTransition(() => {
      setPasswordChanged(true);
      applyUnauthenticatedState(null);
    });
  };

  return (
    <AuthContext.Provider
      value={{
        status,
        session,
        bootstrapError,
        passwordChanged,
        completePasswordChange,
        login,
        logout,
        refreshSession,
        replaceLoginResult,
        setManagerWorkspaceMode,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("AuthProvider is missing");
  }

  return context;
}
