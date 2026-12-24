import { Navigate, Route, Routes } from "react-router-dom";
import { useApp } from "./context";
import { Shell } from "./components/Shell";
import { PageLoader } from "./components/Spinner";
import { OverviewPage } from "./pages/OverviewPage";
import { AgentsPage } from "./pages/AgentsPage";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { QuestionsPage } from "./pages/QuestionsPage";
import { CommsPage } from "./pages/CommsPage";
import { AuditPage } from "./pages/AuditPage";
import { NewProgrammePage } from "./pages/NewProgrammePage";
import { ErrorState } from "./components/Card";

export function AppRoutes() {
  const ctx = useApp();
  return (
    <Shell
      user={ctx.user}
      programmes={ctx.programmes}
      selected={ctx.selected}
      onSelect={ctx.onSelect}
      running={ctx.running}
      liveMode={ctx.programme?.mode === "live"}
    >
      {ctx.programmes.length === 0 ? (
        <Routes>
          <Route path="/new" element={<NewProgrammePage />} />
          <Route path="*" element={<NewProgrammePage />} />
        </Routes>
      ) : (
        <Routes>
          <Route path="/" element={<OverviewPage />} />
          <Route path="/agents" element={<AgentsPage />} />
          <Route path="/approvals" element={<ApprovalsPage />} />
          <Route path="/questions" element={<QuestionsPage />} />
          <Route path="/comms" element={<CommsPage />} />
          <Route path="/audit" element={<AuditPage />} />
          <Route path="/new" element={<NewProgrammePage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      )}
      {ctx.stateError && <ErrorState message={ctx.stateError} />}
    </Shell>
  );
}

export function RequireData({ children }: { children: React.ReactNode }) {
  const ctx = useApp();
  if (!ctx.state) return <PageLoader />;
  return <>{children}</>;
}
