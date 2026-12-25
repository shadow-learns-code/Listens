"use client";

import { useEffect, useState } from "react";
import { PageSkeleton } from "@/components/Loaders";
import TrackList, { PlayAllButton } from "@/components/TrackList";
import { get } from "@/lib/api";
import type { Track } from "@/lib/types";

export default function LikedSongsPage() {
  const [tracks, setTracks] = useState<Track[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    get<Track[]>("/api/catalogue/likes").then(setTracks).catch((e) => setError(e.message));
  }, []);

  if (error) return <p role="alert" className="text-danger">{error}</p>;
  if (!tracks) return <PageSkeleton />;

  return (
    <div className="space-y-6">
      <header className="space-y-3">
        <h1 data-testid="page-title" className="text-3xl font-semibold tracking-tight">Liked songs</h1>
        <p className="text-sm text-muted">
          {tracks.length} track{tracks.length === 1 ? "" : "s"}
        </p>
        <PlayAllButton tracks={tracks} />
      </header>
      {tracks.length === 0 ? (
        <div className="rounded-xl border border-dashed border-line p-8 text-center text-muted">
          No liked songs yet. Like a track from Home or Search to add it here.
        </div>
      ) : (
        <TrackList tracks={tracks} />
      )}
    </div>
  );
}
