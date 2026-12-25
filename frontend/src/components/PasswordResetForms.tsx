"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { post } from "@/lib/api";

const field = "w-full rounded-lg border border-line bg-raise px-3 py-2 outline-none focus:border-accent";

export function ForgotPasswordForm() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await post("/api/auth/forgot-password", { email }, false);
      setSent(true);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (sent) {
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-semibold">Check your email</h1>
        <p className="text-sm text-muted">If that email exists, a password reset link has been sent.</p>
        <Link className="text-accent underline" href="/login">Back to sign in</Link>
      </div>
    );
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <h1 className="text-2xl font-semibold">Reset your password</h1>
      <div><label htmlFor="email" className="mb-1 block text-sm text-muted">Email</label>
        <input id="email" type="email" className={field} autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></div>
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      <button disabled={busy} className="w-full rounded-full bg-accent py-2.5 font-semibold text-ink disabled:opacity-50">
        {busy ? "Requesting…" : "Request reset link"}
      </button>
      <p className="text-center text-sm"><Link className="text-accent underline" href="/login">Back to sign in</Link></p>
    </form>
  );
}

export function ResetPasswordForm({ token }: { token: string }) {
  const [password, setPassword] = useState("");
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await post("/api/auth/reset-password", { token, password }, false);
      setDone(true);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-semibold">Password updated</h1>
        <p className="text-sm text-muted">Your existing sessions were signed out.</p>
        <Link className="text-accent underline" href="/login">Sign in</Link>
      </div>
    );
  }

  if (!token) {
    return <p className="text-sm text-danger">This reset link is missing its token.</p>;
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <h1 className="text-2xl font-semibold">Choose a new password</h1>
      <div><label htmlFor="password" className="mb-1 block text-sm text-muted">New password</label>
        <input id="password" type="password" className={field} autoComplete="new-password" required minLength={8} value={password} onChange={(e) => setPassword(e.target.value)} /></div>
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      <button disabled={busy} className="w-full rounded-full bg-accent py-2.5 font-semibold text-ink disabled:opacity-50">
        {busy ? "Updating…" : "Update password"}
      </button>
    </form>
  );
}

export function ResetPasswordPage() {
  const params = useSearchParams();
  return <ResetPasswordForm token={params.get("token") ?? ""} />;
}
