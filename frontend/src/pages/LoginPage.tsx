import { useState } from "react";
import { Radio, ShieldCheck } from "lucide-react";
import { authApi } from "../api/endpoints";
import { Button } from "../components/Inputs";
import { Spinner } from "../components/Spinner";

export function LoginPage({ onDone }: { onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [mfa, setMfa] = useState<{ enroll: boolean; info: string } | null>(
    null,
  );

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      const r = await authApi.login(email, password);
      if (r.mfa_required) {
        const enrolled = !r.mfa_enroll;
        let info = "Enter the 6-digit code from your authenticator app.";
        if (!enrolled) {
          const enr = await authApi.mfaEnroll();
          info = `First-time setup — add this to your authenticator app:\n${enr.otpauth_uri}\nsecret: ${enr.secret}`;
        }
        setMfa({ enroll: !enrolled, info });
      } else {
        onDone();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign in failed");
    } finally {
      setBusy(false);
    }
  };

  const verify = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      await authApi.mfaVerify(code);
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Verification failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-full items-center justify-center bg-navy-900 p-4">
      <div className="w-full max-w-sm">
        <div className="mb-8 flex flex-col items-center gap-3 text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-pitch-500">
            <Radio className="h-6 w-6 text-white" />
          </div>
          <h1 className="text-xl font-bold tracking-wide text-white">
            SPORTLAUNCH
          </h1>
          <p className="text-sm text-navy-300">
            Professional sports programme operations
          </p>
        </div>

        <form
          onSubmit={mfa ? verify : submit}
          className="space-y-4 rounded-2xl bg-white p-6 shadow-xl"
        >
          {mfa ? (
            <>
              <div className="flex items-center gap-2 text-navy-900">
                <ShieldCheck className="h-5 w-5 text-pitch-600" />
                <h2 className="text-sm font-semibold">
                  Two-factor verification
                </h2>
              </div>
              {mfa.enroll && (
                <pre className="max-h-32 overflow-auto rounded-lg bg-navy-50 p-3 text-[11px] break-all whitespace-pre-wrap text-navy-800">
                  {mfa.info}
                </pre>
              )}
              <label className="block text-sm font-medium text-slate-700">
                6-digit code
                <input
                  autoFocus
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  className="mt-1 h-10 w-full rounded-lg border border-slate-300 px-3 font-mono text-lg tracking-widest focus:border-navy-500 focus:ring-2 focus:ring-navy-500/20 focus:outline-none"
                  placeholder="000000"
                />
              </label>
            </>
          ) : (
            <>
              <h2 className="text-sm font-semibold text-navy-900">
                Sign in to your workspace
              </h2>
              <label className="block text-sm font-medium text-slate-700">
                Email
                <input
                  autoFocus
                  type="email"
                  required
                  autoComplete="username"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className="mt-1 h-10 w-full rounded-lg border border-slate-300 px-3 text-sm focus:border-navy-500 focus:ring-2 focus:ring-navy-500/20 focus:outline-none"
                />
              </label>
              <label className="block text-sm font-medium text-slate-700">
                Password
                <input
                  type="password"
                  required
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="mt-1 h-10 w-full rounded-lg border border-slate-300 px-3 text-sm focus:border-navy-500 focus:ring-2 focus:ring-navy-500/20 focus:outline-none"
                />
              </label>
            </>
          )}

          {error && (
            <p className="rounded-lg bg-flare-100 px-3 py-2 text-sm text-flare-700">
              {error}
            </p>
          )}

          <Button className="w-full" disabled={busy}>
            {busy && <Spinner className="h-4 w-4" />}
            {mfa ? "Verify code" : "Sign in"}
          </Button>
        </form>
      </div>
    </div>
  );
}
