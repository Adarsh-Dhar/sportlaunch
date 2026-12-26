"use client";

import {
  authApi,
  v1,
  type Programme,
} from "@/lib/api";

import {
  Skeleton,
} from "@/components/ui";

import AppShell from "@/components/layout/AppShell";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useParams, useRouter } from "next/navigation";

import { useEffect } from "react";

export default function ProgrammeLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const params = useParams<{
    programmeId: string;
  }>();

  const pid = params.programmeId;

  const router = useRouter();
  const qc = useQueryClient();

  const me = useQuery({
    queryKey: ["me"],
    queryFn: authApi.me,
  });

  const programmes = useQuery({
    queryKey: ["programmes"],
    queryFn: v1.programmes,
  });

  const overview = useQuery({
    queryKey: ["overview", pid],
    queryFn: () => v1.overview(pid),
    refetchInterval: 10000,
  });

  const resume = useMutation({
    mutationFn: () => v1.resume(pid),
    onSuccess: () => {
      qc.invalidateQueries({
        queryKey: ["overview", pid],
      });
    },
  });

  useEffect(() => {
    if (me.isError) {
      router.replace("/login");
    }
  }, [me.isError, router]);

  if (me.isLoading || programmes.isLoading) {
    return (
      <div className="flex min-h-screen bg-slate-50">
        <div className="w-64 bg-[#111827] p-5">
          <Skeleton className="h-8 w-36 bg-slate-700" />
        </div>

        <div className="flex-1 space-y-5 p-8">
          <Skeleton className="h-8 w-64" />
          <Skeleton className="h-32 w-full" />
          <Skeleton className="h-64 w-full" />
        </div>
      </div>
    );
  }

  if (me.isError) return null;

  const programme = programmes.data?.find(
    (p: Programme) => p.id === pid
  );

  const isAdmin =
    me.data?.role === "admin" ||
    me.data?.tenant_id == null;

  const logout = async () => {
    await authApi.logout();
    router.replace("/login");
  };

  return (
    <AppShell
      pid={pid}
      email={me.data?.email}
      isAdmin={isAdmin}
      programme={programme}
      programmes={programmes.data ?? []}
      overview={overview.data}
      overviewError={overview.isError ? overview.error : undefined}
      resumePending={resume.isPending}
      resumeError={
        resume.isError ? (resume.error as Error).message : null
      }
      onResume={() => resume.mutate()}
      onSignOut={logout}
    >
      {children}
    </AppShell>
  );
}
