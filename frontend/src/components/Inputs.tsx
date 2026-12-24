import { forwardRef } from "react";
import { cn } from "../lib/utils";

export const Input = forwardRef<
  HTMLInputElement,
  React.InputHTMLAttributes<HTMLInputElement>
>(function Input({ className, ...props }, ref) {
  return (
    <input
      ref={ref}
      className={cn(
        "h-10 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm text-navy-900 placeholder:text-slate-400",
        "focus:border-navy-500 focus:ring-2 focus:ring-navy-500/20 focus:outline-none",
        "disabled:cursor-not-allowed disabled:bg-slate-50",
        className,
      )}
      {...props}
    />
  );
});

export function Select({
  className,
  children,
  ...props
}: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select
      className={cn(
        "h-10 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm text-navy-900",
        "focus:border-navy-500 focus:ring-2 focus:ring-navy-500/20 focus:outline-none",
        className,
      )}
      {...props}
    >
      {children}
    </select>
  );
}

export function Textarea({
  className,
  ...props
}: React.TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <textarea
      className={cn(
        "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-navy-900 placeholder:text-slate-400",
        "focus:border-navy-500 focus:ring-2 focus:ring-navy-500/20 focus:outline-none",
        className,
      )}
      {...props}
    />
  );
}

type ButtonVariant = "primary" | "secondary" | "danger" | "ghost" | "success";

const VARIANTS: Record<ButtonVariant, string> = {
  primary:
    "bg-navy-800 text-white hover:bg-navy-700 focus-visible:ring-navy-500",
  success:
    "bg-pitch-600 text-white hover:bg-pitch-700 focus-visible:ring-pitch-500",
  secondary:
    "bg-white text-navy-800 ring-1 ring-slate-300 ring-inset hover:bg-slate-50 focus-visible:ring-navy-500",
  danger:
    "bg-flare-600 text-white hover:bg-flare-700 focus-visible:ring-flare-600",
  ghost:
    "text-slate-600 hover:bg-slate-100 hover:text-navy-900 focus-visible:ring-navy-500",
};

export function Button({
  variant = "primary",
  className,
  children,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant;
}) {
  return (
    <button
      className={cn(
        "inline-flex h-10 items-center justify-center gap-2 rounded-lg px-4 text-sm font-medium transition-colors",
        "focus-visible:ring-2 focus-visible:ring-offset-2 focus-visible:outline-none",
        "disabled:pointer-events-none disabled:opacity-50",
        VARIANTS[variant],
        className,
      )}
      {...props}
    >
      {children}
    </button>
  );
}
