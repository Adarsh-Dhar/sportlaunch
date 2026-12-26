"use client";

import { authApi } from "@/lib/api";
import { Button, Card, CardContent, Input } from "@/components/ui";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [mfa, setMfa] = useState<{ enroll: boolean; uri?: string; secret?: string } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function signIn(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      const res = await authApi.login(email, password);
      if (res.mfa_required) {
        let enrollInfo: { uri?: string; secret?: string } | undefined;
        if (res.mfa_enroll) {
          const enr = await authApi.mfaEnroll();
          enrollInfo = { uri: enr.otpauth_uri, secret: enr.secret };
        }
        setMfa({ enroll: !!res.mfa_enroll, ...enrollInfo });
        return;
      }
      router.replace("/programmes");
      router.refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "login failed");
    } finally {
      setBusy(false);
    }
  }

  async function verifyMfa(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      await authApi.mfaVerify(code);
      router.replace("/programmes");
      router.refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "verification failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-100 p-4">
      <Card className="w-full max-w-sm">
        <CardContent className="p-6">
          <h1 className="mb-1 text-xl font-semibold text-slate-900">SportLaunch</h1>
          <p className="mb-5 text-sm text-slate-500">Sign in to your workspace</p>
          {!mfa ? (
            <form onSubmit={signIn} className="space-y-3">
              <Input
                type="email"
                placeholder="Email"
                autoComplete="username"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
              <Input
                type="password"
                placeholder="Password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
              {error && <p className="text-sm text-red-600">{error}</p>}
              <Button type="submit" className="w-full" disabled={busy}>
                {busy ? "Signing in…" : "Sign in"}
              </Button>
            </form>
          ) : (
            <form onSubmit={verifyMfa} className="space-y-3">
              <p className="text-sm text-slate-600">Two-factor authentication</p>
              {mfa.enroll && mfa.uri && (
                <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-xs text-amber-800">
                  <p className="mb-1 font-medium">First-time setup</p>
                  <p className="break-all">Add this to your authenticator app:</p>
                  <code className="mt-1 block break-all">{mfa.uri}</code>
                  <p className="mt-1">Secret: <code>{mfa.secret}</code></p>
                </div>
              )}
              <Input
                placeholder="6-digit code"
                inputMode="numeric"
                autoComplete="one-time-code"
                value={code}
                onChange={(e) => setCode(e.target.value)}
                required
              />
              {error && <p className="text-sm text-red-600">{error}</p>}
              <Button type="submit" className="w-full" disabled={busy}>
                {busy ? "Verifying…" : "Verify"}
              </Button>
            </form>
          )}
          {!mfa && (
            <p className="mt-4 text-center text-sm text-slate-500">
              New here?{" "}
              <Link href="/signup" className="text-brand-600 hover:underline">Create an account</Link>
            </p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
