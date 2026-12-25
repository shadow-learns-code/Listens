import { Suspense } from "react";
import { ResetPasswordPage } from "@/components/PasswordResetForms";

export default function Page() {
  return (
    <Suspense fallback={<p className="text-sm text-muted">Loading reset link…</p>}>
      <ResetPasswordPage />
    </Suspense>
  );
}
