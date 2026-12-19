import { useEffect, useMemo, useRef } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getAuthGeneration } from "@shared/api/httpClient";
import { employeeHeroThemeApi } from "../api/employeeHeroThemeApi";
import { DEFAULT_HERO_THEME_ID } from "./heroThemes";
import { watchHeroDay } from "./watchHeroDay";

export function useEmployeeHeroTheme(identity: string | null) {
  const client = useQueryClient();
  const generation = getAuthGeneration();
  const queryKey = useMemo(() => ["employee-schedule-hero-theme", generation, identity] as const, [generation, identity]);
  const pending = useRef(false);
  const query = useQuery({
    queryKey,
    queryFn: ({ signal }) => employeeHeroThemeApi.read(signal),
    enabled: identity !== null,
    cancelOnUnmount: true,
    staleTime: 0,
    retry: 0,
  });
  const nextChange = query.data?.nextChangeAtUtc;
  useEffect(() => {
    if (identity === null || !nextChange) return;
    return watchHeroDay(nextChange, () => client.invalidateQueries({ queryKey, exact: true }));
  }, [client, identity, nextChange, queryKey]);
  const mutation = useMutation({
    mutationFn: async (id: string) => {
      if (identity === null || generation !== getAuthGeneration()) throw new Error("Employee session changed.");
      const saved = await employeeHeroThemeApi.save(id);
      if (generation !== getAuthGeneration()) throw new Error("Employee session changed.");
      // GF's query client will not let a GET started before this update overwrite the saved value.
      client.setQueryData(queryKey, saved);
    },
  });
  function saveTheme(id: string): Promise<void> {
    if (pending.current) return Promise.reject(new Error("Schedule theme is already being saved."));
    pending.current = true;
    return new Promise<void>((resolve, reject) => {
      mutation.mutate(id, { onSuccess: () => resolve(), onError: reject });
    }).finally(() => { pending.current = false; });
  }
  return {
    themeId: query.data?.themeId ?? DEFAULT_HERO_THEME_ID,
    activeThemeId: query.data?.activeThemeId ?? DEFAULT_HERO_THEME_ID,
    autoThemeId: query.data?.autoThemeId,
    saveTheme,
    isLoading: query.isLoading,
    isSaving: mutation.isPending,
    isLoadError: query.isError,
    refetch: () => client.invalidateQueries({ queryKey, exact: true }),
  };
}
