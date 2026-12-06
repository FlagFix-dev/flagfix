"use client";

import { useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Alert } from "@/components/ui/alert";
import { FullPageSpinner } from "@/components/ui/spinner";
import { useAuth } from "@/components/auth/auth-provider";
import { PlacePicker, type PickedPlace } from "@/components/places/place-picker";
import { ApiError, authApi, orgsApi } from "@/lib/api";
import { ADMIN_ROLES, ORG_TYPE_LABELS, ROLE_LABELS } from "@/lib/constants";
import { formatDateTime } from "@/lib/utils";
import type { OrgProfileResponse, UserProfile } from "@/lib/types";

export default function ProfilePage() {
  const { claims } = useAuth();
  const searchParams = useSearchParams();
  const isAdmin = claims ? ADMIN_ROLES.includes(claims.role) : false;
  const isOwner = claims?.role === "owner";

  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [org, setOrg] = useState<OrgProfileResponse | null>(null);
  const [regenerating, setRegenerating] = useState(false);
  const [codeCopied, setCodeCopied] = useState(false);

  useEffect(() => {
    authApi
      .getProfile()
      .then((p) => {
        setProfile(p);
        setName(p.name);
        setPhone(p.phone ?? "");
      })
      .catch((err) => setError(err instanceof ApiError ? err.message : "Could not load your profile."));
  }, []);

  useEffect(() => {
    if (!isAdmin) return;
    orgsApi.getProfile().then(setOrg).catch(() => undefined);
  }, [isAdmin]);

  // The account menu links here with ?tab=staff-code; scroll that section
  // into view so the click lands where the person expected it to.
  useEffect(() => {
    if (searchParams.get("tab") !== "staff-code" || !org) return;
    document.getElementById("staff-code")?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [searchParams, org]);

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSaved(false);
    setSaving(true);
    try {
      const updated = await authApi.updateProfile({ name, phone: phone.trim() || null });
      setProfile(updated);
      setSaved(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save your profile.");
    } finally {
      setSaving(false);
    }
  }

  async function handleRegenerate() {
    setRegenerating(true);
    try {
      setOrg(await orgsApi.regenerateStaffCode());
    } catch {
      // Non-critical: the existing code stays valid and on screen.
    } finally {
      setRegenerating(false);
    }
  }

  function copyCode() {
    if (!org?.staff_code) return;
    navigator.clipboard?.writeText(org.staff_code).then(() => {
      setCodeCopied(true);
      setTimeout(() => setCodeCopied(false), 1500);
    });
  }

  if (!profile) return <FullPageSpinner />;

  return (
    <div className="mx-auto max-w-2xl space-y-6">
      <div>
        <h1 className="text-xl font-bold text-ink-900">My profile</h1>
        <p className="mt-1 text-sm text-ink-600">
          Your details at {profile.org_name}
          {org ? ` · ${ORG_TYPE_LABELS[org.type]}` : ""}.
        </p>
      </div>

      {error && <Alert tone="error">{error}</Alert>}
      {saved && <Alert tone="success">Profile saved.</Alert>}

      <Card>
        <CardHeader>
          <CardTitle>Your details</CardTitle>
        </CardHeader>
        <CardBody>
          <form onSubmit={handleSave} className="space-y-4">
            <div>
              <Label htmlFor="name">Full name</Label>
              <Input id="name" required maxLength={150} value={name} onChange={(e) => setName(e.target.value)} />
            </div>

            <div>
              <Label htmlFor="phone">Phone number</Label>
              <Input
                id="phone"
                type="tel"
                maxLength={20}
                placeholder="e.g. +91 98765 43210"
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
              />
              <p className="mt-1 text-xs text-ink-500">
                Optional — helps staff reach you quickly about a report.
              </p>
            </div>

            <div>
              <Label htmlFor="email">Email</Label>
              <Input id="email" value={profile.email ?? ""} disabled readOnly />
              <p className="mt-1 text-xs text-ink-500">
                Your email is how you log in, so it can't be changed here yet — that needs an email
                verification step we haven't built. Ask your admin if it's wrong.
              </p>
            </div>

            <Button type="submit" loading={saving}>
              Save changes
            </Button>
          </form>
        </CardBody>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Account</CardTitle>
        </CardHeader>
        <CardBody>
          <dl className="grid grid-cols-2 gap-4 text-sm">
            <div>
              <dt className="text-ink-500">Role</dt>
              <dd className="mt-0.5 font-medium text-ink-900">{ROLE_LABELS[profile.role]}</dd>
            </div>
            <div>
              <dt className="text-ink-500">Institution</dt>
              <dd className="mt-0.5 font-medium text-ink-900">{profile.org_name}</dd>
            </div>
            <div>
              <dt className="text-ink-500">Workspace URL</dt>
              <dd className="mt-0.5 font-mono text-ink-900">{profile.org_slug}</dd>
            </div>
            <div>
              <dt className="text-ink-500">Member since</dt>
              <dd className="mt-0.5 text-ink-900">{formatDateTime(profile.created_at)}</dd>
            </div>
          </dl>
        </CardBody>
      </Card>

      {isAdmin && org && <InstitutionLocationCard org={org} isOwner={isOwner} onSaved={setOrg} />}

      {isAdmin && org?.staff_code && (
        <Card id="staff-code" elevated className="bg-brand-gradient text-white">
          <CardBody className="space-y-3">
            <div>
              <p className="text-xs font-medium uppercase tracking-wide text-white/70">
                Institute staff code
              </p>
              <p className="mt-1 font-mono text-3xl font-bold tracking-widest">{org.staff_code}</p>
            </div>
            <p className="max-w-lg text-sm text-white/80">
              Give this only to your staff. When they sign up and choose "Staff", they must enter it
              — which is what stops a student from granting themselves access to the full reports
              queue. Students never need it.
            </p>
            <div className="flex flex-wrap gap-2 pt-1">
              <Button variant="secondary" size="sm" onClick={copyCode}>
                {codeCopied ? "Copied!" : "Copy code"}
              </Button>
              {isOwner && (
                <Button variant="secondary" size="sm" loading={regenerating} onClick={handleRegenerate}>
                  Generate a new code
                </Button>
              )}
            </div>
            {isOwner && (
              <p className="text-xs text-white/70">
                Generating a new code immediately stops the old one working — use it if the code has
                been shared too widely.
              </p>
            )}
          </CardBody>
        </Card>
      )}
    </div>
  );
}

/* ---------------------------------------------------------------------
   The institution's Google Maps location. Admins can see it; only the
   owner can change it (PATCH /api/orgs/me is owner-only). The server
   re-fetches the address from Google for the picked place, so what is
   saved is Google's data, not what the browser displayed.
   ------------------------------------------------------------------ */

function InstitutionLocationCard({
  org,
  isOwner,
  onSaved,
}: {
  org: OrgProfileResponse;
  isOwner: boolean;
  onSaved: (org: OrgProfileResponse) => void;
}) {
  const saved: PickedPlace | null = org.google_place_id
    ? {
        placeId: org.google_place_id,
        name: org.place_name ?? org.name,
        address: org.address ?? "",
        lat: org.latitude,
        lng: org.longitude,
      }
    : null;

  const [pending, setPending] = useState<PickedPlace | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const dirty = pending !== null && pending.placeId !== saved?.placeId;
  // Only ever link to a Google Maps https URL we stored ourselves.
  const mapsUrl = org.google_maps_url?.startsWith("https://") ? org.google_maps_url : null;

  async function save() {
    if (!pending) return;
    setSaving(true);
    setError(null);
    setDone(false);
    try {
      onSaved(await orgsApi.updateProfile({ place: { place_id: pending.placeId } }));
      setPending(null);
      setDone(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save the location.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Institution location</CardTitle>
      </CardHeader>
      <CardBody className="space-y-4">
        {error && <Alert tone="error">{error}</Alert>}
        {done && <Alert tone="success">Location saved.</Alert>}

        {!saved && (
          <Alert tone="info">
            {org.address ? (
              <>
                Your address was typed in before Google Maps locations existed
                {` ("${[org.address, org.city, org.state].filter(Boolean).join(", ")}")`}.{" "}
              </>
            ) : (
              <>No location is saved yet. </>
            )}
            {isOwner
              ? "Search for your institution below and pick it, so staff and visitors can find the exact spot."
              : "Ask the owner to set it from their Profile page."}
          </Alert>
        )}

        {isOwner ? (
          <>
            <PlacePicker
              id="org-place"
              value={pending ?? saved}
              onChange={(p) => {
                setDone(false);
                setPending(p);
              }}
              placeholder="Search for your institution by name"
              disabled={saving}
            />
            {saved && (org.pincode || mapsUrl) && !dirty && (
              <p className="text-xs text-ink-500">
                {org.pincode && <>Pincode {org.pincode}</>}
                {org.pincode && mapsUrl && " · "}
                {mapsUrl && (
                  <a href={mapsUrl} target="_blank" rel="noopener noreferrer" className="font-medium text-brand-600 hover:underline">
                    Saved Google Maps link ↗
                  </a>
                )}
              </p>
            )}
            {dirty && (
              <div className="flex gap-2">
                <Button type="button" loading={saving} onClick={save}>
                  Save location
                </Button>
                <Button type="button" variant="ghost" disabled={saving} onClick={() => setPending(null)}>
                  Cancel
                </Button>
              </div>
            )}
          </>
        ) : (
          saved && (
            <dl className="grid gap-4 text-sm sm:grid-cols-2">
              <div className="sm:col-span-2">
                <dt className="text-ink-500">Place</dt>
                <dd className="mt-0.5 font-medium text-ink-900">{saved.name}</dd>
                <dd className="text-ink-600">{saved.address}</dd>
              </div>
              {org.pincode && (
                <div>
                  <dt className="text-ink-500">Pincode</dt>
                  <dd className="mt-0.5 text-ink-900">{org.pincode}</dd>
                </div>
              )}
              {saved.lat !== null && saved.lng !== null && (
                <div>
                  <dt className="text-ink-500">Coordinates</dt>
                  <dd className="mt-0.5 font-mono text-ink-900">
                    {saved.lat.toFixed(5)}, {saved.lng.toFixed(5)}
                  </dd>
                </div>
              )}
              {mapsUrl && (
                <div className="sm:col-span-2">
                  <a href={mapsUrl} target="_blank" rel="noopener noreferrer" className="text-sm font-medium text-brand-600 hover:underline">
                    Open in Google Maps ↗
                  </a>
                </div>
              )}
            </dl>
          )
        )}
      </CardBody>
    </Card>
  );
}
