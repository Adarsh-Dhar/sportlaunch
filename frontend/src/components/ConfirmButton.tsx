import { useState } from "react";
import { AlertTriangle, X } from "lucide-react";
import { Button } from "./Inputs";

export function ConfirmButton({
  onConfirm,
  children,
  className,
  confirmTitle,
  confirmBody,
  variant = "secondary",
}: {
  onConfirm: () => void | Promise<void>;
  children: React.ReactNode;
  className?: string;
  confirmTitle: string;
  confirmBody: string;
  variant?: "secondary" | "danger" | "primary" | "success";
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  return (
    <>
      <Button
        variant={variant}
        className={className}
        onClick={() => setOpen(true)}
      >
        {children}
      </Button>
      {open && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <div
            className="absolute inset-0 bg-navy-950/50"
            onClick={() => !busy && setOpen(false)}
          />
          <div className="relative w-full max-w-md rounded-xl bg-white p-6 shadow-xl">
            <button
              className="absolute top-3 right-3 text-slate-400 hover:text-slate-600"
              onClick={() => setOpen(false)}
              disabled={busy}
            >
              <X className="h-4 w-4" />
            </button>
            <div className="flex items-center gap-2">
              <AlertTriangle className="h-5 w-5 text-amberl-600" />
              <h3 className="text-sm font-semibold text-navy-900">
                {confirmTitle}
              </h3>
            </div>
            <p className="mt-2 text-sm text-slate-600">{confirmBody}</p>
            <div className="mt-5 flex justify-end gap-2">
              <Button
                variant="secondary"
                onClick={() => setOpen(false)}
                disabled={busy}
              >
                Cancel
              </Button>
              <Button
                variant={variant === "secondary" ? "primary" : variant}
                onClick={async () => {
                  setBusy(true);
                  try {
                    await onConfirm();
                  } finally {
                    setBusy(false);
                    setOpen(false);
                  }
                }}
                disabled={busy}
              >
                {busy ? "Working…" : "Confirm"}
              </Button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
