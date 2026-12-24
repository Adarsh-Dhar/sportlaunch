import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Radio } from "lucide-react";
import { programmeApi } from "../api/endpoints";
import { Button, Input } from "../components/Inputs";
import { Card, CardHeader } from "../components/Card";
import { Spinner } from "../components/Spinner";
import { fmtMoney } from "../lib/utils";

export function NewProgrammePage() {
  const [goal, setGoal] = useState("");
  const [budget, setBudget] = useState(1_000_000);
  const qc = useQueryClient();
  const navigate = useNavigate();

  const start = useMutation({
    mutationFn: () => programmeApi.start(goal.trim(), budget),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["programmes"] });
      navigate("/");
    },
  });

  return (
    <div className="mx-auto max-w-xl space-y-6 py-8">
      <div className="flex flex-col items-center gap-3 text-center">
        <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-pitch-500">
          <Radio className="h-6 w-6 text-white" />
        </div>
        <h1 className="text-xl font-bold text-navy-900">Create your first programme</h1>
        <p className="text-sm text-slate-500">
          Describe the goal — the Programme Director turns it into agent tasks.
          Simulator mode runs without external services.
        </p>
      </div>

      <Card>
        <CardHeader title="Programme details" />
        <form
          className="space-y-4 p-5"
          onSubmit={(e) => {
            e.preventDefault();
            start.mutate();
          }}
        >
          <label className="block text-sm font-medium text-slate-700">
            Goal
            <Input
              className="mt-1"
              required
              minLength={10}
              placeholder="e.g. Run an under-16 football tournament in Mumbai for 8 teams"
              value={goal}
              onChange={(e) => setGoal(e.target.value)}
            />
          </label>
          <label className="block text-sm font-medium text-slate-700">
            Budget (₹)
            <Input
              className="mt-1"
              type="number"
              min={0}
              step={10000}
              value={budget}
              onChange={(e) => setBudget(Number(e.target.value))}
            />
            <span className="mt-1 block text-xs text-slate-400">
              {fmtMoney(budget)} total across venue, medical, staffing,
              equipment and contingency
            </span>
          </label>
          {start.error && (
            <p className="rounded-lg bg-flare-100 px-3 py-2 text-sm text-flare-700">
              {start.error instanceof Error ? start.error.message : "Failed to start"}
            </p>
          )}
          <Button className="w-full" disabled={start.isPending || goal.trim().length < 10}>
            {start.isPending && <Spinner className="h-4 w-4" />}
            Launch programme
          </Button>
        </form>
      </Card>
    </div>
  );
}
