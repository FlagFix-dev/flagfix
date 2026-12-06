"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Spinner } from "@/components/ui/spinner";
import {
  type AutocompleteSessionToken,
  googleMapsConfigured,
  googleMapsPlaceUrl,
  loadPlacesLibrary,
  mapsAuthFailed,
  type PlacePrediction,
  type PlacesLibrary,
} from "@/lib/google-maps";
import { cn } from "@/lib/utils";

/** A place the user picked from Google Maps search. Only `placeId` is sent
 * to the server, which re-fetches the address from Google itself; the
 * rest is what we show the user so they can confirm it is the right spot. */
export interface PickedPlace {
  placeId: string;
  name: string;
  address: string;
  lat: number | null;
  lng: number | null;
}

interface PlacePickerProps {
  id: string;
  value: PickedPlace | null;
  onChange: (place: PickedPlace | null) => void;
  placeholder?: string;
  disabled?: boolean;
}

const MIN_QUERY = 3;
const DEBOUNCE_MS = 300;

function friendlyError(err: unknown): string {
  if (mapsAuthFailed()) {
    return "Google Maps rejected this site's key. Location search is unavailable until it is fixed.";
  }
  return err instanceof Error && err.message
    ? err.message
    : "Location search failed. Please try again.";
}

export function PlacePicker({ id, value, onChange, placeholder, disabled }: PlacePickerProps) {
  const listId = useId();
  const inputRef = useRef<HTMLInputElement>(null);

  const [editing, setEditing] = useState(value === null);
  const [query, setQuery] = useState("");
  const [suggestions, setSuggestions] = useState<PlacePrediction[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [searching, setSearching] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const libRef = useRef<PlacesLibrary | null>(null);
  // One token per "search until pick" so Google bills it as one session.
  const sessionRef = useRef<AutocompleteSessionToken | null>(null);
  // Ignores responses to keystrokes the user has already typed past.
  const requestSeq = useRef(0);

  const configured = googleMapsConfigured();

  // Keep the editing state in step when the parent loads or clears a value.
  useEffect(() => {
    if (value) setEditing(false);
  }, [value]);

  const ensureLibrary = useCallback(async () => {
    if (!libRef.current) libRef.current = await loadPlacesLibrary();
    if (!sessionRef.current) sessionRef.current = new libRef.current.AutocompleteSessionToken();
    return libRef.current;
  }, []);

  // Debounced search.
  useEffect(() => {
    if (!editing || !configured) return;
    const input = query.trim();
    if (input.length < MIN_QUERY) {
      requestSeq.current++; // drop any search still in flight
      setSuggestions([]);
      setSearching(false);
      return;
    }

    const seq = ++requestSeq.current;
    setSearching(true);
    const timer = window.setTimeout(async () => {
      try {
        const lib = await ensureLibrary();
        const { suggestions: found } = await lib.AutocompleteSuggestion.fetchAutocompleteSuggestions({
          input,
          sessionToken: sessionRef.current ?? undefined,
          language: "en",
        });
        if (seq !== requestSeq.current) return;
        setSuggestions(
          found.map((s) => s.placePrediction).filter((p): p is PlacePrediction => p !== null)
        );
        setActive(-1);
        setOpen(true);
        setError(null);
      } catch (err) {
        if (seq !== requestSeq.current) return;
        setSuggestions([]);
        setError(friendlyError(err));
      } finally {
        if (seq === requestSeq.current) setSearching(false);
      }
    }, DEBOUNCE_MS);

    return () => window.clearTimeout(timer);
  }, [query, editing, configured, ensureLibrary]);

  async function choose(prediction: PlacePrediction) {
    setOpen(false);
    setSelecting(true);
    setError(null);
    try {
      // Fetching the place's details also ends the autocomplete session.
      const { place } = await prediction.toPlace().fetchFields({
        fields: ["displayName", "formattedAddress", "location"],
      });
      sessionRef.current = null;
      onChange({
        placeId: place.id || prediction.placeId,
        name: place.displayName || prediction.mainText?.text || prediction.text.text,
        address: place.formattedAddress || prediction.text.text,
        lat: place.location ? place.location.lat() : null,
        lng: place.location ? place.location.lng() : null,
      });
      setEditing(false);
      setQuery("");
      setSuggestions([]);
    } catch (err) {
      setError(friendlyError(err));
    } finally {
      setSelecting(false);
    }
  }

  function startChange() {
    setEditing(true);
    setQuery("");
    setSuggestions([]);
    setError(null);
    // Focus after the input renders.
    window.setTimeout(() => inputRef.current?.focus(), 0);
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (!open || suggestions.length === 0) {
      if (e.key === "Escape" && value) {
        setEditing(false);
      }
      return;
    }
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((i) => (i + 1) % suggestions.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((i) => (i <= 0 ? suggestions.length - 1 : i - 1));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const pick = suggestions[active >= 0 ? active : 0];
      if (pick) void choose(pick);
    } else if (e.key === "Escape") {
      setOpen(false);
    }
  }

  if (!configured) {
    return (
      <Alert tone="error">
        Location search isn&rsquo;t set up yet, so the location can&rsquo;t be chosen right now.
        Please try again later.
      </Alert>
    );
  }

  // ---- A place is chosen: show it clearly, with a way to change it. ----
  if (value && !editing) {
    return (
      <div className="rounded-xl border border-brand-200 bg-brand-50/60 p-4">
        <div className="flex items-start gap-3">
          <span
            aria-hidden="true"
            className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-brand-gradient text-white"
          >
            <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M12 21s-7-6.2-7-11.5A7 7 0 0 1 19 9.5C19 14.8 12 21 12 21z" />
              <circle cx="12" cy="9.5" r="2.5" />
            </svg>
          </span>
          <div className="min-w-0 flex-1">
            <p className="text-sm font-semibold text-ink-900">{value.name}</p>
            <p className="mt-0.5 text-sm text-ink-600">{value.address}</p>
            {value.lat !== null && value.lng !== null && (
              <p className="mt-1 font-mono text-xs text-ink-500">
                {value.lat.toFixed(5)}, {value.lng.toFixed(5)}
              </p>
            )}
            <a
              href={googleMapsPlaceUrl(value.placeId, value.name)}
              target="_blank"
              rel="noopener noreferrer"
              className="mt-2 inline-block text-xs font-medium text-brand-600 hover:underline"
            >
              Check it on Google Maps ↗
            </a>
          </div>
          <Button type="button" variant="secondary" size="sm" onClick={startChange} disabled={disabled}>
            Change
          </Button>
        </div>
      </div>
    );
  }

  // ---- Searching. ----
  const showList = open && query.trim().length >= MIN_QUERY && !searching;

  return (
    <div className="relative">
      <div className="relative">
        <Input
          ref={inputRef}
          id={id}
          role="combobox"
          aria-expanded={showList}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={active >= 0 ? `${listId}-${active}` : undefined}
          autoComplete="off"
          placeholder={placeholder ?? "Search on Google Maps"}
          value={query}
          disabled={disabled || selecting}
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
          }}
          onFocus={() => {
            // Warm the script up as soon as someone means to search.
            ensureLibrary().catch((err) => setError(friendlyError(err)));
            if (suggestions.length) setOpen(true);
          }}
          onBlur={() => window.setTimeout(() => setOpen(false), 150)}
          onKeyDown={onKeyDown}
          className="pr-10"
        />
        {(searching || selecting) && (
          <span className="pointer-events-none absolute inset-y-0 right-3 flex items-center">
            <Spinner className="h-4 w-4" />
          </span>
        )}
      </div>

      {showList && (
        <ul
          id={listId}
          role="listbox"
          className="absolute z-20 mt-1.5 max-h-72 w-full overflow-auto rounded-xl border border-ink-100 bg-surface py-1 shadow-card"
        >
          {suggestions.length === 0 ? (
            <li className="px-3 py-2.5 text-sm text-ink-500">
              No places found. Try the full name, or add the area or city.
            </li>
          ) : (
            suggestions.map((s, i) => (
              <li
                key={s.placeId}
                id={`${listId}-${i}`}
                role="option"
                aria-selected={i === active}
                // mousedown, not click: it fires before the input's blur
                // closes the list.
                onMouseDown={(e) => {
                  e.preventDefault();
                  void choose(s);
                }}
                onMouseEnter={() => setActive(i)}
                className={cn(
                  "cursor-pointer px-3 py-2.5",
                  i === active ? "bg-brand-50" : "hover:bg-ink-50"
                )}
              >
                <p className="text-sm font-medium text-ink-900">{s.mainText?.text ?? s.text.text}</p>
                {s.secondaryText?.text && (
                  <p className="mt-0.5 text-xs text-ink-500">{s.secondaryText.text}</p>
                )}
              </li>
            ))
          )}
          <li aria-hidden="true" className="px-3 pb-1 pt-2 text-right text-[0.65rem] text-ink-400">
            Powered by Google
          </li>
        </ul>
      )}

      {error ? (
        <p role="alert" className="mt-1.5 text-xs text-red-600">
          {error}
        </p>
      ) : (
        <p className="mt-1 text-xs text-ink-500">
          {selecting
            ? "Getting the full address from Google…"
            : "Type the name and pick it from the list, so staff and visitors can find the exact spot."}
        </p>
      )}

      {value && (
        <button
          type="button"
          onClick={() => setEditing(false)}
          className="mt-1.5 text-xs font-medium text-ink-500 hover:text-ink-700"
        >
          Keep {value.name}
        </button>
      )}
    </div>
  );
}
