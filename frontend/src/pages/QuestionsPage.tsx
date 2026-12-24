import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { MessageCircleQuestion, Send } from "lucide-react";
import { programmeApi } from "../api/endpoints";
import { useApp } from "../context";
import { Badge } from "../components/Badge";
import { Card, CardHeader, EmptyState } from "../components/Card";
import { Button, Textarea } from "../components/Inputs";
import { PageLoader } from "../components/Spinner";
import { shortId } from "../lib/utils";
import type { Question } from "../api/types";

export function QuestionsPage() {
  const ctx = useApp();
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: ["state"] });

  const answer = useMutation({
    mutationFn: (v: { id: string; text: string }) =>
      programmeApi.answer(ctx.selected, v.id, v.text),
    onSuccess: refresh,
  });

  if (!ctx.state) return <PageLoader />;
  const questions = ctx.state.questions.slice().reverse();
  const open = questions.filter((q) => !q.answer);
  const answered = questions.filter((q) => q.answer);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-bold text-navy-900">Agent questions</h1>
        <p className="text-sm text-slate-500">
          When an agent is unsure, it asks here. Your answer unblocks its task.
        </p>
      </div>

      {open.length === 0 ? (
        <Card>
          <EmptyState
            icon={<MessageCircleQuestion className="h-8 w-8" />}
            title="No open questions"
            hint="Agents ask questions when they hit ambiguity they cannot resolve with tools."
          />
        </Card>
      ) : (
        <div className="space-y-4">
          {open.map((q) => (
            <QuestionCard
              key={q.id}
              q={q}
              busy={answer.isPending}
              error={answer.error instanceof Error ? answer.error.message : null}
              onAnswer={(text) => answer.mutate({ id: q.id, text })}
            />
          ))}
        </div>
      )}

      {answered.length > 0 && (
        <Card>
          <CardHeader
            title="Answered"
            subtitle="Questions already resolved"
          />
          <ul className="divide-y divide-slate-100">
            {answered.map((q) => (
              <li key={q.id} className="px-5 py-3 text-sm">
                <p className="font-medium text-navy-900">{q.text}</p>
                <p className="mt-1 text-slate-600">{q.answer}</p>
                <p className="mt-1 text-xs text-slate-400">{shortId(q.id)}</p>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}

function QuestionCard({
  q,
  onAnswer,
  busy,
  error,
}: {
  q: Question;
  onAnswer: (text: string) => void;
  busy: boolean;
  error: string | null;
}) {
  const [text, setText] = useState("");
  return (
    <Card>
      <CardHeader
        title={q.text}
        subtitle={`From ${q.agent ?? "agent"} · ${shortId(q.id)}`}
        action={<Badge tone="amber">Awaiting answer</Badge>}
      />
      <div className="space-y-3 px-5 py-4">
        <Textarea
          rows={3}
          placeholder="Type your answer… the agent resumes with this information."
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
        {error && (
          <p className="rounded-lg bg-flare-100 px-3 py-2 text-sm text-flare-700">
            {error}
          </p>
        )}
        <div className="flex justify-end">
          <Button
            variant="success"
            disabled={busy || !text.trim()}
            onClick={() => onAnswer(text.trim())}
          >
            <Send className="h-4 w-4" /> Send answer
          </Button>
        </div>
      </div>
    </Card>
  );
}
