/* ---------------------------------------------------------------------
   Loads the Google Maps JavaScript API (Places library) on demand.

   Uses Places API (New) — AutocompleteSuggestion + Place — which is what
   Google enables for new Cloud projects; the legacy
   google.maps.places.Autocomplete widget is not available to them.

   The key is NEXT_PUBLIC_GOOGLE_MAPS_API_KEY: a browser key, public by
   design, protected by an HTTP-referrer (website) restriction in Google
   Cloud. It is NOT the server's GOOGLE_MAPS_SERVER_API_KEY.

   Only the handful of API shapes FlagFix uses are typed here, rather than
   adding @types/google.maps as a dependency for one component.
   ------------------------------------------------------------------ */

interface FormattableText {
  text: string;
}

export interface LatLngLike {
  lat(): number;
  lng(): number;
}

export interface GooglePlace {
  id: string;
  displayName?: string | null;
  formattedAddress?: string | null;
  location?: LatLngLike | null;
  fetchFields(options: { fields: string[] }): Promise<{ place: GooglePlace }>;
}

export interface PlacePrediction {
  placeId: string;
  text: FormattableText;
  mainText: FormattableText | null;
  secondaryText: FormattableText | null;
  toPlace(): GooglePlace;
}

/** Opaque — Google never exposes the token's value. */
export type AutocompleteSessionToken = object;

export interface PlacesLibrary {
  AutocompleteSessionToken: new () => AutocompleteSessionToken;
  AutocompleteSuggestion: {
    fetchAutocompleteSuggestions(request: {
      input: string;
      sessionToken?: AutocompleteSessionToken;
      language?: string;
    }): Promise<{ suggestions: { placePrediction: PlacePrediction | null }[] }>;
  };
}

type MapsWindow = Window & {
  google?: { maps?: { importLibrary?: (name: string) => Promise<unknown> } };
  __flagfixMapsReady?: () => void;
  gm_authFailure?: () => void;
};

export class MapsNotConfiguredError extends Error {
  constructor() {
    super("Google Maps is not configured (NEXT_PUBLIC_GOOGLE_MAPS_API_KEY is missing).");
  }
}

/** Set when Google rejects the key (wrong key, API not enabled, or this
 * domain not in the key's allowed websites). Google reports that only
 * through this global callback, never through a rejected promise. */
let authFailed = false;

export function mapsAuthFailed(): boolean {
  return authFailed;
}

export function googleMapsConfigured(): boolean {
  return Boolean(process.env.NEXT_PUBLIC_GOOGLE_MAPS_API_KEY?.trim());
}

let loading: Promise<PlacesLibrary> | null = null;

export function loadPlacesLibrary(): Promise<PlacesLibrary> {
  if (loading) return loading;

  const key = process.env.NEXT_PUBLIC_GOOGLE_MAPS_API_KEY?.trim();
  if (!key) return Promise.reject(new MapsNotConfiguredError());

  const w = window as MapsWindow;

  loading = new Promise<void>((resolve, reject) => {
    if (w.google?.maps?.importLibrary) {
      resolve();
      return;
    }
    w.gm_authFailure = () => {
      authFailed = true;
    };
    w.__flagfixMapsReady = () => resolve();

    const params = new URLSearchParams({
      key,
      v: "weekly",
      loading: "async",
      callback: "__flagfixMapsReady",
      language: "en",
    });
    const script = document.createElement("script");
    script.src = `https://maps.googleapis.com/maps/api/js?${params.toString()}`;
    script.async = true;
    script.onerror = () => {
      script.remove();
      reject(new Error("Could not load Google Maps. Check your connection and try again."));
    };
    document.head.appendChild(script);
  }).then(async () => {
    const importLibrary = w.google?.maps?.importLibrary;
    if (!importLibrary) throw new Error("Google Maps loaded without its library loader.");
    return (await importLibrary("places")) as PlacesLibrary;
  });

  // A failed load (offline, blocked) should be retryable, not cached forever.
  loading.catch(() => {
    loading = null;
  });
  return loading;
}

/** Google's documented, stable "open this place" link. */
export function googleMapsPlaceUrl(placeId: string, label: string): string {
  const params = new URLSearchParams({ api: "1", query: label, query_place_id: placeId });
  return `https://www.google.com/maps/search/?${params.toString()}`;
}
