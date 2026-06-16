import { type FormEvent, useEffect, useMemo, useState } from "react";

const MAX_SCORE = 6;
const GOOD_SCORE_THRESHOLD = 5;
const CAPABILITIES = ["icu", "maternity", "emergency", "oncology", "trauma", "nicu"];
const SIGNAL_ORDER: Record<string, number> = {
  "strong evidence": 0,
  "partial evidence": 1,
  "weak evidence": 2,
  "no evidence": 3,
  "no claim": 3
};
const SIGNAL_CLASS: Record<string, string> = {
  "strong evidence": "strong",
  "partial evidence": "partial",
  "weak evidence": "weak",
  "no evidence": "none",
  "no claim": "none"
};
const SIGNAL_LABEL: Record<string, string> = {
  "strong evidence": "Strong",
  "partial evidence": "Partial",
  "weak evidence": "Weak"
};

type Theme = "dark" | "light";

type TrustRow = {
  unique_id: string | null;
  name: string | null;
  organization_type: string | null;
  facilityTypeId: string | null;
  address_city: string | null;
  address_stateOrRegion: string | null;
  address_zipOrPostcode: string | null;
  latitude: number | string | null;
  longitude: number | string | null;
  map_geojson: string | null;
  capability: string;
  trust_signal: string;
  score: number;
  evidence_count: number | null;
  strong_evidence_count: number | null;
  weak_evidence_count: number | null;
  suspicious_evidence_count: number | null;
  trust_explanation: string | null;
  search_text: string | null;
};

type EvidenceRow = {
  source_field: string | null;
  matched_text: string | null;
  match_strength: string | null;
  evidence_reason: string | null;
  score: number;
};

type ApiStatus = {
  sql_configured?: boolean;
  databricks_host_configured?: boolean;
  warehouse_configured?: boolean;
  using_token_auth?: boolean;
  using_sdk_auth?: boolean;
  tables?: Record<string, string>;
  row_limit?: number;
  show_debug_status?: boolean;
  show_debug_on_empty?: boolean;
  last_load?: Record<string, unknown>;
  [key: string]: unknown;
};

type FacilitySummary = {
  unique_id: string;
  name: string;
  organization_type: string;
  city: string;
  state: string;
  postcode: string;
  latitude: number | null;
  longitude: number | null;
  map_geojson: string | null;
  rows: TrustRow[];
};

type LocationRatingForm = {
  reviewer: string;
  rating: string;
  confidence: string;
  notes: string;
};

type SavedLocationRating = LocationRatingForm & {
  facilityId: string;
  facilityName: string;
  submittedAt: string;
};

const RATING_STORAGE_KEY = "trustLensLocationRatings";

function formatCount(value: number): string {
  return new Intl.NumberFormat().format(value);
}

function cappedScore(score: number | null | undefined): number {
  return Math.min(MAX_SCORE, Math.max(0, Number(score || 0)));
}

function toCoordinate(value: number | string | null | undefined, minimum: number, maximum: number): number | null {
  if (value === null || value === undefined || value === "") return null;
  const coordinate = Number(value);
  if (!Number.isFinite(coordinate) || coordinate < minimum || coordinate > maximum) return null;
  return coordinate;
}

function formatCoordinate(value: number): string {
  return value.toFixed(5);
}

function osmEmbedUrl(latitude: number, longitude: number): string {
  const delta = 0.012;
  const bbox = [longitude - delta, latitude - delta, longitude + delta, latitude + delta].map((value) => value.toFixed(5)).join(",");
  const params = new URLSearchParams({
    bbox,
    layer: "mapnik",
    marker: `${latitude.toFixed(5)},${longitude.toFixed(5)}`
  });
  return `https://www.openstreetmap.org/export/embed.html?${params.toString()}`;
}

function osmViewUrl(latitude: number, longitude: number): string {
  return `https://www.openstreetmap.org/?mlat=${latitude.toFixed(5)}&mlon=${longitude.toFixed(5)}#map=15/${latitude.toFixed(5)}/${longitude.toFixed(5)}`;
}

function signalClass(signal: string): string {
  return SIGNAL_CLASS[signal] || "none";
}

function displayTrustSignal(row: TrustRow): string {
  if (cappedScore(row.score) >= GOOD_SCORE_THRESHOLD) return "strong evidence";
  return row.trust_signal === "no claim" ? "no evidence" : row.trust_signal;
}

function signalLabel(signal: string): string {
  return SIGNAL_LABEL[signal] || "Weak";
}

function titleCase(value: string): string {
  return value.replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function rowRisk(row: TrustRow): number {
  return SIGNAL_ORDER[displayTrustSignal(row)] ?? 4;
}

function compareTrustRows(left: TrustRow, right: TrustRow): number {
  const signalDiff = rowRisk(left) - rowRisk(right);
  if (signalDiff !== 0) return signalDiff;
  const scoreDiff = cappedScore(right.score) - cappedScore(left.score);
  if (scoreDiff !== 0) return scoreDiff;
  return CAPABILITIES.indexOf(left.capability) - CAPABILITIES.indexOf(right.capability);
}

function strongSignalCount(rows: TrustRow[]): number {
  return rows.filter((row) => displayTrustSignal(row) === "strong evidence").length;
}

function rowKey(row: TrustRow): string {
  const facilityId = row.unique_id || `${row.name || "unknown"}-${row.address_city || ""}-${row.address_zipOrPostcode || ""}`;
  return `${facilityId}::${row.capability}`;
}

function betterTrustRow(left: TrustRow, right: TrustRow): TrustRow {
  const scoreDiff = cappedScore(right.score) - cappedScore(left.score);
  const evidenceDiff = Number(right.evidence_count || 0) - Number(left.evidence_count || 0);
  const selected = scoreDiff > 0 || (scoreDiff === 0 && evidenceDiff > 0) ? right : left;
  const searchText = Array.from(new Set([left.search_text, right.search_text].filter(Boolean))).join(" ");
  return { ...selected, search_text: searchText || selected.search_text };
}

function dedupeTrustRows(data: TrustRow[]): TrustRow[] {
  const byKey = new Map<string, TrustRow>();
  for (const row of data) {
    const key = rowKey(row);
    const current = byKey.get(key);
    byKey.set(key, current ? betterTrustRow(current, row) : row);
  }
  return Array.from(byKey.values());
}

function loadSavedRatings(): Record<string, SavedLocationRating> {
  try {
    const raw = localStorage.getItem(RATING_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return typeof parsed === "object" && parsed !== null ? parsed : {};
  } catch {
    return {};
  }
}

function ThemeIcon({ theme }: { theme: Theme }) {
  if (theme === "dark") {
    return (
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <path d="M21 14.8A8.5 8.5 0 0 1 9.2 3a7 7 0 1 0 11.8 11.8z" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" />
      </svg>
    );
  }
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M12 4V2M12 22v-2M4.9 4.9 3.5 3.5M20.5 20.5l-1.4-1.4M4 12H2M22 12h-2M4.9 19.1l-1.4 1.4M20.5 3.5l-1.4 1.4" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
      <circle cx="12" cy="12" r="4" stroke="currentColor" strokeWidth="2" />
    </svg>
  );
}

function MapPinIcon() {
  return (
    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M12 21s6-5.3 6-11a6 6 0 1 0-12 0c0 5.7 6 11 6 11z" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" />
      <circle cx="12" cy="10" r="2.2" stroke="currentColor" strokeWidth="2" />
    </svg>
  );
}

function FacilityMap({ facility }: { facility: FacilitySummary | null }) {
  if (!facility) return null;
  const latitude = toCoordinate(facility.latitude, -90, 90);
  const longitude = toCoordinate(facility.longitude, -180, 180);
  const hasLocation = latitude !== null && longitude !== null;

  return (
    <section className={`location-panel ${hasLocation ? "" : "missing"}`} aria-label="Facility location map">
      <div className="location-panel-head">
        <div>
          <div className="eyebrow">Location</div>
          <strong>{facility.city || facility.state || "Facility coordinates"}</strong>
        </div>
        <span className="location-chip">
          <MapPinIcon />
          {hasLocation ? `${formatCoordinate(latitude)}, ${formatCoordinate(longitude)}` : "Coordinates unavailable"}
        </span>
      </div>
      {hasLocation ? (
        <>
          <iframe
            className="location-map-frame"
            title={`${facility.name} map`}
            src={osmEmbedUrl(latitude, longitude)}
            loading="lazy"
            referrerPolicy="no-referrer-when-downgrade"
          />
          <div className="location-foot">
            <a href={osmViewUrl(latitude, longitude)} target="_blank" rel="noreferrer">
              Open larger map
            </a>
          </div>
        </>
      ) : (
        <div className="location-empty">Location unavailable for this hospital.</div>
      )}
    </section>
  );
}

function SignalBadge({ signal }: { signal: string }) {
  return <span className={`signal ${signalClass(signal)}`}>{signalLabel(signal)}</span>;
}

function Spinner({ label = "Loading" }: { label?: string }) {
  return <span className="spinner" role="status" aria-label={label} />;
}

function LoadingWorkspace() {
  return (
    <main className="workspace loading-workspace" aria-busy="true" aria-live="polite">
      <div className="loading-panel" role="status">
        <div className="loading-icon" aria-hidden="true">
          <svg width="34" height="34" viewBox="0 0 24 24" fill="none">
            <path d="M4 7c0-2 3.6-3.5 8-3.5S20 5 20 7s-3.6 3.5-8 3.5S4 9 4 7z" stroke="currentColor" strokeWidth="1.8" />
            <path d="M4 7v5c0 2 3.6 3.5 8 3.5 1.2 0 2.4-.1 3.4-.4M4 12v5c0 2 3.6 3.5 8 3.5.8 0 1.6-.1 2.3-.2" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
            <path className="loading-icon-spin" d="M18 14.5v3.2h3.2" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
            <path className="loading-icon-spin" d="M21 17.7a4.2 4.2 0 1 1-1.2-3" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
          </svg>
        </div>
        <div>
          <strong>Loading facility data</strong>
        </div>
      </div>
    </main>
  );
}

function CapabilitySignalBadge({ row }: { row: TrustRow }) {
  const signal = displayTrustSignal(row);
  return <span className={`signal ${signalClass(signal)}`}>{row.capability.toUpperCase()}</span>;
}

function EvidenceStrengthBadge({ strength }: { strength: string | null }) {
  return <SignalBadge signal={strength === "strong" ? "strong evidence" : "weak evidence"} />;
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const started = performance.now();
  console.info("[TrustLens Health] request_start", { url });
  const response = await fetch(url, init);
  const text = await response.text();
  let data: unknown = null;

  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }

  const elapsedMs = Math.round(performance.now() - started);
  console.info("[TrustLens Health] request_done", {
    url,
    status: response.status,
    ok: response.ok,
    elapsedMs,
    body: data
  });

  if (!response.ok) {
    const detail = typeof data === "object" && data !== null && "detail" in data ? String((data as { detail?: unknown }).detail) : text;
    throw new Error(`${url} returned ${response.status}${detail ? `: ${detail}` : ""}`);
  }

  return data as T;
}

function DebugPanel({ status }: { status: ApiStatus | null }) {
  if (!status) return null;
  return (
    <details className="debug-panel" open>
      <summary>Debug status</summary>
      <pre>{JSON.stringify(status, null, 2)}</pre>
    </details>
  );
}

function App() {
  const [theme, setTheme] = useState<Theme>(() => (localStorage.getItem("facilityTrustDeskTheme") === "light" ? "light" : "dark"));
  const [rows, setRows] = useState<TrustRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [stateFilter, setStateFilter] = useState("all");
  const [capabilityFilter, setCapabilityFilter] = useState("all");
  const [signalFilter, setSignalFilter] = useState("all");
  const [selectedFacilityId, setSelectedFacilityId] = useState<string | null>(null);
  const [selectedCapability, setSelectedCapability] = useState("icu");
  const [evidence, setEvidence] = useState<EvidenceRow[]>([]);
  const [evidenceLoading, setEvidenceLoading] = useState(false);
  const [toast, setToast] = useState(false);
  const [toastMessage, setToastMessage] = useState("");
  const [debugStatus, setDebugStatus] = useState<ApiStatus | null>(null);
  const [ratingOpen, setRatingOpen] = useState(false);
  const [savedRatings, setSavedRatings] = useState<Record<string, SavedLocationRating>>(() => loadSavedRatings());
  const [ratingForm, setRatingForm] = useState<LocationRatingForm>({
    reviewer: "",
    rating: "4",
    confidence: "medium",
    notes: ""
  });

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("facilityTrustDeskTheme", theme);
  }, [theme]);

  useEffect(() => {
    if (!ratingOpen) return;

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setRatingOpen(false);
      }
    }

    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [ratingOpen]);

  useEffect(() => {
    let cancelled = false;

    async function loadStatus(phase: string) {
      try {
        const status = await fetchJson<ApiStatus>("/api/status");
        if (!cancelled) {
          setDebugStatus(status);
        }
        console.info("[TrustLens Health] status", { phase, status });
        return status;
      } catch (caught) {
        console.error("[TrustLens Health] status_failed", { phase, error: caught });
        return null;
      }
    }

    loadStatus("before_trust");
    fetchJson<TrustRow[]>("/api/trust")
      .then((data: TrustRow[]) => {
        if (cancelled) return;
        const prepared = dedupeTrustRows(data.map((row) => ({ ...row, score: cappedScore(row.score) }))).filter(
          (row) => displayTrustSignal(row) !== "no evidence"
        );
        console.info("[TrustLens Health] trust_rows_loaded", {
          rows: prepared.length,
          rawRows: data.length,
          facilities: new Set(prepared.map((row) => row.unique_id || `${row.name}-${row.address_city}`)).size,
          sample: prepared.slice(0, 3)
        });
        if (prepared.length === 0) {
          console.warn("[TrustLens Health] trust_rows_empty");
        }
        setRows(prepared);
        setLoading(false);
        loadStatus("after_trust_success");
      })
      .catch((caught: Error) => {
        if (cancelled) return;
        console.error("[TrustLens Health] trust_load_failed", caught);
        setError(caught.message);
        setLoading(false);
        loadStatus("after_trust_failure");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const states = useMemo(
    () => Array.from(new Set(rows.map((row) => row.address_stateOrRegion).filter(Boolean) as string[])).sort(),
    [rows]
  );

  const filteredRows = useMemo(() => {
    const term = search.trim().toLowerCase();
    return rows.filter((row) => {
      if (stateFilter !== "all" && row.address_stateOrRegion !== stateFilter) return false;
      if (capabilityFilter !== "all" && row.capability !== capabilityFilter) return false;
      const signal = displayTrustSignal(row);
      if (signal === "no evidence") return false;
      if (signalFilter !== "all" && signal !== signalFilter) return false;
      if (!term) return true;
      return [
        row.name,
        row.address_city,
        row.address_stateOrRegion,
        row.organization_type,
        row.facilityTypeId,
        row.capability,
        signal,
        row.search_text
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase()
        .includes(term);
    }).sort(compareTrustRows);
  }, [capabilityFilter, rows, search, signalFilter, stateFilter]);

  const facilities = useMemo<FacilitySummary[]>(() => {
    const grouped = new Map<string, FacilitySummary>();
    for (const row of filteredRows) {
      const id = row.unique_id || `${row.name}-${row.address_city}`;
      if (!grouped.has(id)) {
        grouped.set(id, {
          unique_id: id,
          name: row.name || "Unknown facility",
          organization_type: row.organization_type || row.facilityTypeId || "Unknown type",
          city: row.address_city || "",
          state: row.address_stateOrRegion || "",
          postcode: row.address_zipOrPostcode || "",
          latitude: toCoordinate(row.latitude, -90, 90),
          longitude: toCoordinate(row.longitude, -180, 180),
          map_geojson: row.map_geojson || null,
          rows: []
        });
      }
      const facility = grouped.get(id)!;
      if (facility.latitude === null) {
        facility.latitude = toCoordinate(row.latitude, -90, 90);
      }
      if (facility.longitude === null) {
        facility.longitude = toCoordinate(row.longitude, -180, 180);
      }
      if (!facility.map_geojson && row.map_geojson) {
        facility.map_geojson = row.map_geojson;
      }
      facility.rows.push(row);
    }
    return Array.from(grouped.values()).sort((left, right) => {
      const strongDiff = strongSignalCount(right.rows) - strongSignalCount(left.rows);
      if (strongDiff !== 0) return strongDiff;
      const leftRisk = Math.min(...left.rows.map(rowRisk));
      const rightRisk = Math.min(...right.rows.map(rowRisk));
      return leftRisk - rightRisk || left.name.localeCompare(right.name);
    });
  }, [filteredRows]);

  useEffect(() => {
    if (!facilities.length) {
      setSelectedFacilityId(null);
      return;
    }
    if (!selectedFacilityId || !facilities.some((facility) => facility.unique_id === selectedFacilityId)) {
      setSelectedFacilityId(facilities[0].unique_id);
    }
  }, [facilities, selectedFacilityId]);

  const selectedFacility = facilities.find((facility) => facility.unique_id === selectedFacilityId) || null;
  const selectedSavedRating = selectedFacility ? savedRatings[selectedFacility.unique_id] : null;
  const showDebugStatus = debugStatus?.show_debug_status === true;
  const showDebugOnEmpty = showDebugStatus && debugStatus?.show_debug_on_empty === true;
  const selectedRows = useMemo(() => {
    if (!selectedFacility) return [];
    return selectedFacility.rows.slice().sort(compareTrustRows);
  }, [selectedFacility]);

  useEffect(() => {
    if (!selectedRows.length) return;
    if (!selectedRows.some((row) => row.capability === selectedCapability)) {
      setSelectedCapability(selectedRows[0].capability);
    }
  }, [selectedCapability, selectedRows]);

  useEffect(() => {
    if (!selectedFacilityId || !selectedCapability) {
      setEvidence([]);
      return;
    }
    const controller = new AbortController();
    setEvidenceLoading(true);
    const params = new URLSearchParams({ unique_id: selectedFacilityId, capability: selectedCapability });
    const evidenceUrl = `/api/evidence?${params.toString()}`;
    fetchJson<EvidenceRow[]>(evidenceUrl, { signal: controller.signal })
      .then((data: EvidenceRow[]) => {
        const prepared = data.map((row) => ({ ...row, score: cappedScore(row.score) }));
        console.info("[TrustLens Health] evidence_rows_loaded", {
          uniqueId: selectedFacilityId,
          capability: selectedCapability,
          rows: prepared.length,
          sample: prepared.slice(0, 3)
        });
        setEvidence(prepared);
        setEvidenceLoading(false);
      })
      .catch((caught: Error) => {
        if (caught.name === "AbortError") return;
        console.error("[TrustLens Health] evidence_load_failed", {
          uniqueId: selectedFacilityId,
          capability: selectedCapability,
          error: caught
        });
        setEvidence([]);
        setEvidenceLoading(false);
      });
    return () => controller.abort();
  }, [selectedCapability, selectedFacilityId]);

  function resetFilters() {
    setSearch("");
    setStateFilter("all");
    setCapabilityFilter("all");
    setSignalFilter("all");
    setSelectedCapability("icu");
    setToastMessage("Filters reset");
    setToast(true);
    window.setTimeout(() => setToast(false), 1500);
  }

  function openRatingForm() {
    if (!selectedFacility) return;
    const saved = savedRatings[selectedFacility.unique_id];
    if (saved) {
      setRatingForm({
        reviewer: saved.reviewer,
        rating: saved.rating,
        confidence: saved.confidence,
        notes: saved.notes
      });
    } else {
      setRatingForm({
        reviewer: "",
        rating: "4",
        confidence: "medium",
        notes: ""
      });
    }
    setRatingOpen(true);
  }

  function updateRatingForm(field: keyof LocationRatingForm, value: string) {
    setRatingForm((current) => ({ ...current, [field]: value }));
  }

  function submitRating(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedFacility) return;
    console.info("[TrustLens Health] personalized_location_rating_submitted", {
      facility: {
        unique_id: selectedFacility.unique_id,
        name: selectedFacility.name,
        city: selectedFacility.city,
        state: selectedFacility.state,
        postcode: selectedFacility.postcode
      },
      rating: Number(ratingForm.rating),
      confidence: ratingForm.confidence,
      reviewer: ratingForm.reviewer.trim() || null,
      notes: ratingForm.notes.trim() || null
    });
    const savedRating: SavedLocationRating = {
      facilityId: selectedFacility.unique_id,
      facilityName: selectedFacility.name,
      reviewer: ratingForm.reviewer.trim(),
      rating: ratingForm.rating,
      confidence: ratingForm.confidence,
      notes: ratingForm.notes.trim(),
      submittedAt: new Date().toISOString()
    };
    setSavedRatings((current) => {
      const next = { ...current, [selectedFacility.unique_id]: savedRating };
      localStorage.setItem(RATING_STORAGE_KEY, JSON.stringify(next));
      return next;
    });
    setRatingOpen(false);
    setRatingForm({
      reviewer: "",
      rating: "4",
      confidence: "medium",
      notes: ""
    });
    setToastMessage("Personalized rating submitted");
    setToast(true);
    window.setTimeout(() => setToast(false), 1500);
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none">
              <path d="M12 3l7 3v5c0 4.7-2.8 8.1-7 10-4.2-1.9-7-5.3-7-10V6l7-3z" stroke="currentColor" strokeWidth="2" />
              <path d="M8 12h8M12 8v8" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            </svg>
          </div>
          <div>
            <h1>TrustLens Health</h1>
            <p>A tool for evaluating hospital medical capabilities</p>
          </div>
        </div>
        <div className="top-actions">
          <div className="theme-toggle" aria-label="Color theme">
            {(["dark", "light"] as Theme[]).map((option) => (
              <button
                className={`theme-option ${theme === option ? "active" : ""}`}
                type="button"
                aria-pressed={theme === option}
                key={option}
                onClick={() => setTheme(option)}
              >
                <ThemeIcon theme={option} />
                {titleCase(option)}
              </button>
            ))}
          </div>
          <button className="icon-button" type="button" title="Reset filters" aria-label="Reset filters" onClick={resetFilters}>
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M4 12a8 8 0 1 0 2.3-5.7L4 8.6M4 4v4.6h4.6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </button>
        </div>
      </header>

      <section className="toolbar" aria-label="Filters">
        <div className="field">
          <label htmlFor="search">Search</label>
          <input id="search" type="search" placeholder="Facility, city, source field" value={search} onChange={(event) => setSearch(event.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="stateFilter">State</label>
          <select id="stateFilter" value={stateFilter} onChange={(event) => setStateFilter(event.target.value)}>
            <option value="all">All states</option>
            {states.map((state) => (
              <option key={state} value={state}>
                {state}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="capabilityFilter">Capability</label>
          <select id="capabilityFilter" value={capabilityFilter} onChange={(event) => setCapabilityFilter(event.target.value)}>
            <option value="all">All capabilities</option>
            {CAPABILITIES.map((capability) => (
              <option key={capability} value={capability}>
                {capability.toUpperCase()}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="signalFilter">Signal</label>
          <select id="signalFilter" value={signalFilter} onChange={(event) => setSignalFilter(event.target.value)}>
            <option value="all">All signals</option>
            <option value="strong evidence">Strong</option>
            <option value="partial evidence">Partial</option>
            <option value="weak evidence">Weak</option>
          </select>
        </div>
      </section>

      {loading && !error ? (
        <LoadingWorkspace />
      ) : (
      <main className="workspace">
        <aside className="rail" aria-label="Facility review queue">
          <div className="rail-head">
            <div>
              <div className="eyebrow">Review queue</div>
              <div className="rail-status">
                {loading && <Spinner label="Loading review queue" />}
                <span>{loading ? "Loading trust rows" : "Sorted by strong signals"}</span>
              </div>
            </div>
            <span className="count-pill">{formatCount(facilities.length)}</span>
          </div>
          <div className="facility-list">
            {loading && !error && (
              <div className="empty-state loading-state">
                <Spinner label="Loading trust rows" />
                Loading trust rows.
              </div>
            )}
            {error && (
              <div className="empty-state">
                Unable to load trust rows: {error}
                {showDebugStatus && <DebugPanel status={debugStatus} />}
              </div>
            )}
            {!loading && !error && facilities.length === 0 && (
              <div className="empty-state">
                No facilities match the current filters.
                {showDebugOnEmpty && <DebugPanel status={debugStatus} />}
              </div>
            )}
            {facilities.map((facility) => {
              const visibleRows = facility.rows.slice(0, 3);
              return (
                <button
                  className={`facility-row ${facility.unique_id === selectedFacilityId ? "active" : ""}`}
                  type="button"
                  key={facility.unique_id}
                  onClick={() => setSelectedFacilityId(facility.unique_id)}
                >
                  <strong>{facility.name}</strong>
                  <span className="muted">
                    {[facility.city, facility.state, facility.organization_type].filter(Boolean).join(" | ") || "Unknown location"}
                  </span>
                  <span className="mini-signals">
                    {visibleRows.map((row) => <CapabilitySignalBadge key={row.capability} row={row} />)}
                  </span>
                </button>
              );
            })}
          </div>
        </aside>

        <section className="detail" aria-label="Facility evidence detail">
          <div className="facility-title">
            <div>
              <h2>{selectedFacility?.name || "Select a facility"}</h2>
              <p>
                {selectedFacility
                  ? [selectedFacility.city, selectedFacility.state, selectedFacility.postcode, selectedFacility.organization_type].filter(Boolean).join(" | ")
                  : "Evidence matrix will appear here."}
              </p>
            </div>
            <div className="facility-actions">
              <button className="primary-button" type="button" onClick={openRatingForm} disabled={!selectedFacility}>
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <path d="M4 5h16M4 12h10M4 19h7" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
                  <path d="M17 14l2 2 4-5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
                Review flagged
              </button>
              {selectedSavedRating && <span className="saved-rating">Rating {selectedSavedRating.rating} / 5</span>}
            </div>
          </div>

          <FacilityMap facility={selectedFacility} />

          <div className="matrix">
            <table>
              <thead>
                <tr>
                  <th style={{ width: "18%" }}>Capability</th>
                  <th style={{ width: "24%" }}>Signal</th>
                  <th style={{ width: "18%" }}>Score</th>
                  <th>Explanation</th>
                </tr>
              </thead>
              <tbody>
                {!selectedRows.length && (
                  <tr>
                    <td colSpan={4}>No facility capability rows are available for this selection.</td>
                  </tr>
                )}
                {selectedRows.map((row) => {
                  const score = cappedScore(row.score);
                  const signal = displayTrustSignal(row);
                  return (
                    <tr
                      className={row.capability === selectedCapability ? "selected-row" : ""}
                      key={`${row.unique_id}-${row.capability}`}
                      onClick={() => setSelectedCapability(row.capability)}
                    >
                      <td>
                        <button className="link-button" type="button" onClick={() => setSelectedCapability(row.capability)}>
                          {row.capability.toUpperCase()}
                        </button>
                      </td>
                      <td>
                        <SignalBadge signal={signal} />
                      </td>
                      <td>
                        <strong>{score} / 6</strong>
                        <div className={`score-bar score-bar-${signalClass(signal)}`} aria-hidden="true">
                          <span style={{ width: `${(score / MAX_SCORE) * 100}%` }} />
                        </div>
                      </td>
                      <td>{row.trust_explanation || "No explanation available."}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <section className="evidence" aria-label="Selected capability evidence">
            <div className="section-head">
              <div className="eyebrow">Evidence detail</div>
              <div className="muted">{selectedFacility ? `${selectedFacility.name} | ${selectedCapability.toUpperCase()}` : "Select a capability row in the matrix"}</div>
            </div>
            {evidenceLoading && <div className="evidence-empty">Loading evidence.</div>}
            {!evidenceLoading && evidence.length === 0 && <div className="evidence-empty">No matched internal evidence for this facility and capability.</div>}
            {!evidenceLoading && evidence.length > 0 && (
              <table>
                <thead>
                  <tr>
                    <th style={{ width: "16%" }}>Source field</th>
                    <th style={{ width: "18%" }}>Match strength</th>
                    <th style={{ width: "12%" }}>Score</th>
                    <th style={{ width: "24%" }}>Reason</th>
                    <th>Matched text</th>
                  </tr>
                </thead>
                <tbody>
                  {evidence.map((row, index) => (
                    <tr key={`${row.source_field}-${index}`}>
                      <td>{row.source_field || "Unknown"}</td>
                      <td>
                        <EvidenceStrengthBadge strength={row.match_strength} />
                      </td>
                      <td>{cappedScore(row.score)} / 6</td>
                      <td>{row.evidence_reason || "No reason provided."}</td>
                      <td>{row.matched_text || ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
        </section>
      </main>
      )}
      {ratingOpen && selectedFacility && (
        <div className="modal-backdrop" role="presentation" onMouseDown={() => setRatingOpen(false)}>
          <div className="modal" role="dialog" aria-modal="true" aria-labelledby="ratingModalTitle" onMouseDown={(event) => event.stopPropagation()}>
            <div className="modal-head">
              <div>
                <div className="eyebrow">Personalized rating</div>
                <h3 id="ratingModalTitle">{selectedFacility.name}</h3>
                <p>{[selectedFacility.city, selectedFacility.state, selectedFacility.postcode].filter(Boolean).join(" | ") || "Location details unavailable"}</p>
              </div>
              <button className="icon-button" type="button" title="Close rating form" aria-label="Close rating form" onClick={() => setRatingOpen(false)}>
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <path d="M6 6l12 12M18 6 6 18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
                </svg>
              </button>
            </div>
            <form className="rating-form" onSubmit={submitRating}>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="ratingReviewer">Reviewer</label>
                  <input
                    id="ratingReviewer"
                    value={ratingForm.reviewer}
                    onChange={(event) => updateRatingForm("reviewer", event.target.value)}
                    placeholder="Optional"
                  />
                </div>
                <div className="field">
                  <label htmlFor="ratingScore">Rating</label>
                  <select id="ratingScore" value={ratingForm.rating} onChange={(event) => updateRatingForm("rating", event.target.value)}>
                    <option value="5">5 - Excellent</option>
                    <option value="4">4 - Strong</option>
                    <option value="3">3 - Moderate</option>
                    <option value="2">2 - Limited</option>
                    <option value="1">1 - Poor</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="ratingConfidence">Confidence</label>
                  <select id="ratingConfidence" value={ratingForm.confidence} onChange={(event) => updateRatingForm("confidence", event.target.value)}>
                    <option value="medium">Medium</option>
                    <option value="high">High</option>
                    <option value="low">Low</option>
                  </select>
                </div>
                <div className="field field-wide">
                  <label htmlFor="ratingNotes">Notes</label>
                  <textarea
                    id="ratingNotes"
                    value={ratingForm.notes}
                    onChange={(event) => updateRatingForm("notes", event.target.value)}
                    rows={5}
                    placeholder="Add local context, visit notes, or known service details"
                  />
                </div>
              </div>
              <div className="modal-actions">
                <button className="secondary-button" type="button" onClick={() => setRatingOpen(false)}>
                  Cancel
                </button>
                <button className="primary-button" type="submit">
                  Submit rating
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
      <div className={`toast ${toast ? "show" : ""}`} role="status" aria-live="polite">
        {toastMessage}
      </div>
    </div>
  );
}

export default App;
