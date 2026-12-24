import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { authApi, programmeApi } from "./api/endpoints";
import type { User } from "./api/types";
import { AppContext } from "./context";
import { PageLoader } from "./components/Spinner";
import { LoginPage } from "./pages/LoginPage";
import { AppRoutes } from "./routes";

/**
 * Single polling source of truth: fetch /api/state for the selected
 * programme every 4s, plus mail state for the comms page. Auth is a
 * cookie session — /api/me decides login vs app.
 */
export default function App() {
  const me = useQuery({
    queryKey: ["me"],
    queryFn: authApi.me,
    retry: false,
    staleTime: 60_000,
  });

  if (me.isLoading) return <PageLoader />;
  if (me.isError || !me.data) return <LoginPage onDone={() => me.refetch()} />;
  return <AuthedApp user={me.data} />;
}

function AuthedApp({ user }: { user: User }) {
  const programmes = useQuery({
    queryKey: ["programmes"],
    queryFn: programmeApi.list,
    refetchInterval: 15_000,
  });
  const [selected, setSelected] = useState<string>("");

  const list = programmes.data ?? [];
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!selected && list.length) setSelected(list[0].id);
  }, [list, selected]);

  const state = useQuery({
    queryKey: ["state", selected],
    queryFn: () => programmeApi.state(selected),
    enabled: !!selected,
    refetchInterval: 4_000,
    retry: (count, error) =>
      error instanceof Error && !error.message.includes("404") && count < 2,
  });

  const current = useMemo(
    () => list.find((p) => p.id === selected),
    [list, selected],
  );

  if (programmes.isLoading) return <PageLoader />;

  return (
    <AppContext.Provider
      value={{
        user,
        programmes: list,
        selected,
        onSelect: setSelected,
        state: state.data,
        stateError: state.error instanceof Error ? state.error.message : null,
        running: state.data?.running ?? false,
        programme: current,
      }}
    >
      <AppRoutes />
    </AppContext.Provider>
  );
}

