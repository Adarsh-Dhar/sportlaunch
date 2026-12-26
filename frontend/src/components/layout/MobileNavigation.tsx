"use client";

export default function MobileNavigation({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  if (!open) return null;

  return (
    <button
      type="button"
      aria-label="Close sidebar"
      className="fixed inset-0 z-40 bg-slate-950/40 lg:hidden"
      onClick={onClose}
    />
  );
}
