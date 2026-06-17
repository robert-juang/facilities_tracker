import { Fragment, useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";

const MAX_SCORE = 6;
const GOOD_SCORE_THRESHOLD = 5;
const CAPABILITIES = ["icu", "maternity", "emergency", "oncology", "trauma", "nicu"];
const CAPABILITY_DESCRIPTIONS: Record<string, string> = {
  icu: "Intensive care services for critically ill patients who need close monitoring or life support.",
  maternity: "Pregnancy, labor, delivery, and postpartum care for mothers and newborns.",
  emergency: "Urgent care for acute illness, injury, or time-sensitive medical needs.",
  oncology: "Cancer-related diagnosis, treatment, or specialty care services.",
  trauma: "Care for serious injuries that may require rapid stabilization or surgery.",
  nicu: "Neonatal intensive care for premature or critically ill newborns."
};
const RELEVANT_FACILITY_COUNT = 3;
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
  reason: string | null;
  trust_explanation: string | null;
  search_text: string | null;
};

type EvidenceRow = {
  source_field: string | null;
  matched_text: string | null;
  match_strength: string | null;
  evidence_reason: string | null;
  relevant_evidence_items: string[] | string | null;
  relevant_evidence_labels: string[] | string | null;
  relevant_evidence_source: string | null;
  score: number;
};

type ChatMessage = {
  role: "assistant" | "user";
  content: string;
  query?: string;
};

type ChatResponse = {
  answer: string;
  source: string;
  context_count: number;
};
const INITIAL_CHAT_MESSAGE: ChatMessage = {
  role: "assistant",
  content: "Hi! How may I help you today?"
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

function capabilityDescription(capability: string): string {
  return CAPABILITY_DESCRIPTIONS[capability] || "Hospital capability identified from available evidence.";
}

function formatReasonColumn(column: string): string {
  return column
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function reasonColumnClass(column: string): string {
  const normalized = column.replace(/[^a-z0-9]+/gi, "").toLowerCase();
  if (normalized.includes("capability")) return "capability";
  if (normalized.includes("special")) return "specialties";
  if (normalized.includes("equipment")) return "equipment";
  if (normalized.includes("procedure")) return "procedure";
  if (normalized.includes("description")) return "description";
  if (normalized.includes("facilitytype") || normalized.includes("organization")) return "facility";
  if (normalized.includes("website") || normalized.includes("sourceurl")) return "source";
  if (normalized.includes("name")) return "name";
  return "default";
}

function ReasonChips({ row }: { row: TrustRow }) {
  const columns = String(row.reason || "")
    .split(",")
    .map((column) => column.trim())
    .filter(Boolean);

  if (!columns.length) return <span className="reason-empty">No contributing columns</span>;

  return (
    <span className="reason-chips" aria-label={`Contributing columns: ${columns.join(", ")}`}>
      {columns.map((column) => (
        <span className={`reason-chip reason-chip-${reasonColumnClass(column)}`} key={column} title={column}>
          {formatReasonColumn(column)}
        </span>
      ))}
    </span>
  );
}

function titleCase(value: string): string {
  return value.replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function formatReasonText(value: string | null | undefined, fallback: string): string {
  const text = String(value || fallback).trim();
  return titleCase(text);
}

function evidenceKey(row: EvidenceRow, index: number): string {
  return `${row.source_field || "unknown"}-${row.match_strength || "match"}-${row.evidence_reason || "reason"}-${index}`;
}

function compactEvidenceItem(item: string): string {
  const maxWords = 8;
  const maxCharacters = 96;
  const cleaned = item.replace(/\s+/g, " ").trim();
  const words = cleaned.split(/\s+/);
  const wordLimited = words.length > maxWords ? words.slice(0, maxWords).join(" ") : cleaned;
  return wordLimited.length > maxCharacters ? wordLimited.slice(0, maxCharacters).trim() : wordLimited;
}

function parseRelevantEvidenceItems(row: EvidenceRow): string[] {
  const raw = row.relevant_evidence_items;
  const items = Array.isArray(raw) ? raw : String(raw || "").split("|");
  const seen = new Set<string>();
  const compacted: string[] = [];
  for (const item of items) {
    const compact = compactEvidenceItem(String(item));
    const key = compact.toLowerCase();
    if (!compact || seen.has(key)) continue;
    seen.add(key);
    compacted.push(compact);
  }
  return compacted;
}

function parseRelevantEvidenceLabels(row: EvidenceRow, items: string[]): string[] {
  const raw = row.relevant_evidence_labels;
  const labels = Array.isArray(raw) ? raw : String(raw || "").split("|");
  return items.map((item, index) => compactEvidenceItem(String(labels[index] || item)));
}

function firstHighlightFallback(text: string): string {
  const firstUsefulWord = text.match(/[A-Za-z0-9][A-Za-z0-9/-]{2,}/);
  return firstUsefulWord?.[0] || text.split(/\s+/)[0] || "";
}

function evidenceExcerpt(text: string | null, items: string[]): { text: string; highlights: string[] } {
  if (!text) return { text: "", highlights: [] };
  const fallbackWords = 32;
  const contextWords = 2;
  const maxSnippets = 4;
  const fallback = text.split(/\s+/).slice(0, fallbackWords).join(" ");
  const fallbackHighlight = firstHighlightFallback(fallback);
  if (!items.length) return { text: fallback, highlights: fallbackHighlight ? [fallbackHighlight] : [] };

  const lowerText = text.toLowerCase();
  const words = Array.from(text.matchAll(/\S+/g)).map((match) => ({
    text: match[0],
    start: match.index || 0,
    end: (match.index || 0) + match[0].length
  }));
  const ranges = items
    .map((item): { range: [number, number]; item: string } | null => {
      const itemStart = lowerText.indexOf(item.toLowerCase());
      if (itemStart < 0) return null;
      const itemEnd = itemStart + item.length;
      const firstWordIndex = words.findIndex((word) => word.end > itemStart);
      if (firstWordIndex < 0) return null;
      let lastWordIndex = firstWordIndex;
      for (let index = words.length - 1; index >= firstWordIndex; index -= 1) {
        if (words[index].start < itemEnd) {
          lastWordIndex = index;
          break;
        }
      }
      return {
        range: [Math.max(0, firstWordIndex - contextWords), Math.min(words.length - 1, lastWordIndex + contextWords)],
        item
      };
    })
    .filter((entry): entry is { range: [number, number]; item: string } => entry !== null && entry.range[0] <= entry.range[1])
    .sort((left, right) => left.range[0] - right.range[0]);

  if (!ranges.length) return { text: fallback, highlights: fallbackHighlight ? [fallbackHighlight] : [] };

  const selectedHighlights = Array.from(new Set(ranges.slice(0, maxSnippets).map((entry) => entry.item)));
  const merged = ranges.reduce<Array<[number, number]>>((snippets, entry) => {
    const range = entry.range;
    const previous = snippets[snippets.length - 1];
    if (previous && range[0] <= previous[1] + 1) {
      previous[1] = Math.max(previous[1], range[1]);
    } else if (snippets.length < maxSnippets) {
      snippets.push([...range]);
    }
    return snippets;
  }, []);

  const excerpt = merged
    .map(([start, end]) => words.slice(start, end + 1).map((word) => word.text).join(" "))
    .join(" | ");
  return { text: excerpt, highlights: selectedHighlights.length ? selectedHighlights : [firstHighlightFallback(excerpt)].filter(Boolean) };
}

function highlightedEvidenceText(text: string | null, items: string[]): ReactNode {
  if (!text) return "No matched text available.";
  const terms = Array.from(new Set(items.map((item) => item.trim()).filter(Boolean))).sort((left, right) => right.length - left.length);
  if (!terms.length) return text;

  const lowerText = text.toLowerCase();
  const ranges: Array<[number, number]> = [];
  for (const term of terms) {
    const lowerTerm = term.toLowerCase();
    let start = lowerText.indexOf(lowerTerm);
    while (start !== -1) {
      ranges.push([start, start + lowerTerm.length]);
      start = lowerText.indexOf(lowerTerm, start + lowerTerm.length);
    }
  }
  if (!ranges.length) return text;

  const merged = ranges
    .sort((left, right) => left[0] - right[0] || right[1] - left[1])
    .reduce<Array<[number, number]>>((items, range) => {
      const previous = items[items.length - 1];
      if (previous && range[0] <= previous[1]) {
        previous[1] = Math.max(previous[1], range[1]);
      } else {
        items.push([...range]);
      }
      return items;
    }, []);

  const nodes: ReactNode[] = [];
  let cursor = 0;
  merged.forEach(([start, end], index) => {
    if (cursor < start) nodes.push(text.slice(cursor, start));
    nodes.push(<mark key={`${start}-${end}-${index}`}>{text.slice(start, end)}</mark>);
    cursor = end;
  });
  if (cursor < text.length) nodes.push(text.slice(cursor));
  return nodes;
}

function chatHighlightTerms(query: string | undefined): string[] {
  if (!query) return [];
  const stopWords = new Set(["about", "what", "which", "where", "when", "why", "how", "does", "with", "from", "have", "hospital", "facility", "result", "results"]);
  return Array.from(
    new Set(
      query
        .toLowerCase()
        .match(/[a-z0-9]+/g)
        ?.filter((term) => term.length >= 3 && !stopWords.has(term)) || []
    )
  ).sort((left, right) => right.length - left.length);
}

function highlightedChatText(text: string, query?: string): ReactNode {
  const terms = chatHighlightTerms(query);
  if (!terms.length) return text;
  const lowerText = text.toLowerCase();
  const ranges: Array<[number, number]> = [];
  for (const term of terms) {
    let start = lowerText.indexOf(term);
    while (start !== -1) {
      ranges.push([start, start + term.length]);
      start = lowerText.indexOf(term, start + term.length);
    }
  }
  if (!ranges.length) return text;

  const merged = ranges
    .sort((left, right) => left[0] - right[0] || right[1] - left[1])
    .reduce<Array<[number, number]>>((items, range) => {
      const previous = items[items.length - 1];
      if (previous && range[0] <= previous[1]) {
        previous[1] = Math.max(previous[1], range[1]);
      } else {
        items.push([...range]);
      }
      return items;
    }, []);

  const nodes: ReactNode[] = [];
  let cursor = 0;
  merged.forEach(([start, end], index) => {
    if (cursor < start) nodes.push(text.slice(cursor, start));
    nodes.push(<mark key={`${start}-${end}-${index}`}>{text.slice(start, end)}</mark>);
    cursor = end;
  });
  if (cursor < text.length) nodes.push(text.slice(cursor));
  return nodes;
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

function searchMatches(row: TrustRow, term: string): boolean {
  if (!term) return true;
  return [
    row.name,
    row.address_city,
    row.address_stateOrRegion,
    row.organization_type,
    row.facilityTypeId,
    row.capability,
    displayTrustSignal(row),
    row.search_text
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase()
    .includes(term);
}

function capabilityRelevanceScore(row: TrustRow): number {
  const signal = displayTrustSignal(row);
  if (signal === "no evidence") return 0;
  const signalWeight = signal === "strong evidence" ? 1000 : signal === "partial evidence" ? 100 : 10;
  return signalWeight + cappedScore(row.score) * 4 + Number(row.evidence_count || 0);
}

function facilityRelevanceScore(facility: FacilitySummary): number {
  return facility.rows.reduce((total, row) => total + capabilityRelevanceScore(row), 0);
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

function StarIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="m12 2.8 2.8 5.7 6.3.9-4.5 4.4 1 6.2-5.6-3-5.6 3 1-6.2-4.5-4.4 6.3-.9L12 2.8z" />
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
        </div>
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

function EvidenceLoadingState() {
  return (
    <div className="evidence-loading" role="status" aria-live="polite">
      <span className="evidence-loading-icon" aria-hidden="true">
        <svg width="24" height="24" viewBox="0 0 24 24" fill="none">
          <path d="M5 4.5h14v15H5z" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" />
          <path d="M8 8h8M8 11.5h5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
          <path className="loading-icon-spin" d="M17.8 14.4v2.4h2.4" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
          <path className="loading-icon-spin" d="M20.3 16.8a3.3 3.3 0 1 1-.9-2.3" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
        </svg>
      </span>
      <span>Loading evidence</span>
    </div>
  );
}

function CapabilitySignalBadge({ row }: { row: TrustRow }) {
  const signal = displayTrustSignal(row);
  return (
    <span className={`signal ${signalClass(signal)}`} title={capabilityDescription(row.capability)}>
      {row.capability.toUpperCase()}
    </span>
  );
}

function EvidenceDropdowns({ rows }: { rows: EvidenceRow[] }) {
  return (
    <div className="evidence-dropdowns">
      {rows.map((row, index) => {
        const relevantItems = parseRelevantEvidenceItems(row);
        const relevantLabels = parseRelevantEvidenceLabels(row, relevantItems);
        const excerpt = evidenceExcerpt(row.matched_text, relevantItems);
        return (
        <details className="evidence-dropdown" key={evidenceKey(row, index)} open={index === 0}>
          <summary>
            <span className="evidence-caret" aria-hidden="true">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none">
                <path d="m8 10 4 4 4-4" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </span>
            <span className="evidence-summary-main">
              <strong>{row.source_field || "Unknown source"}</strong>
              <span>{formatReasonText(row.evidence_reason, "Evidence used for this signal.")}</span>
            </span>
          </summary>
          <div className="evidence-dropdown-body">
            <div className="matched-evidence">
              <span>Matched</span>
              {relevantItems.length > 0 && (
                <div className="matched-evidence-items" aria-label="Relevant evidence">
                  {relevantLabels.map((label, labelIndex) => (
                    <mark key={`${label}-${labelIndex}`} title={relevantItems[labelIndex] || label}>{label}</mark>
                  ))}
                </div>
              )}
              <p>{highlightedEvidenceText(excerpt.text, excerpt.highlights)}</p>
            </div>
          </div>
        </details>
        );
      })}
    </div>
  );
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
  const [capabilityFilters, setCapabilityFilters] = useState<string[]>([]);
  const [selectedFacilityId, setSelectedFacilityId] = useState<string | null>(null);
  const [selectedCapability, setSelectedCapability] = useState("icu");
  const [expandedCapability, setExpandedCapability] = useState<string | null>(null);
  const [evidence, setEvidence] = useState<EvidenceRow[]>([]);
  const [evidenceLoading, setEvidenceLoading] = useState(false);
  const [toast, setToast] = useState(false);
  const [toastMessage, setToastMessage] = useState("");
  const [debugStatus, setDebugStatus] = useState<ApiStatus | null>(null);
  const [chatOpen, setChatOpen] = useState(false);
  const [chatInput, setChatInput] = useState("");
  const [chatLoading, setChatLoading] = useState(false);
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([INITIAL_CHAT_MESSAGE]);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("facilityTrustDeskTheme", theme);
  }, [theme]);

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
      if (capabilityFilters.length > 0 && !capabilityFilters.includes(row.capability)) return false;
      const signal = displayTrustSignal(row);
      if (signal === "no evidence") return false;
      return searchMatches(row, term);
    }).sort(compareTrustRows);
  }, [capabilityFilters, rows, search, stateFilter]);

  const baseFacilities = useMemo<FacilitySummary[]>(() => {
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

  const relevantFacilityIds = useMemo(
    () =>
      new Set(
        baseFacilities
          .map((facility) => ({ facility, score: facilityRelevanceScore(facility) }))
          .filter(({ score }) => score > 0)
          .sort((left, right) => right.score - left.score || left.facility.name.localeCompare(right.facility.name))
          .slice(0, RELEVANT_FACILITY_COUNT)
          .map(({ facility }) => facility.unique_id)
      ),
    [baseFacilities]
  );

  const facilities = useMemo(() => {
    if (capabilityFilters.length === 0) return baseFacilities;
    return baseFacilities.slice().sort((left, right) => {
      const relevantDiff = Number(relevantFacilityIds.has(right.unique_id)) - Number(relevantFacilityIds.has(left.unique_id));
      if (relevantDiff !== 0) return relevantDiff;
      return facilityRelevanceScore(right) - facilityRelevanceScore(left) || left.name.localeCompare(right.name);
    });
  }, [baseFacilities, capabilityFilters.length, relevantFacilityIds]);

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
    setExpandedCapability(null);
  }, [selectedFacilityId]);

  useEffect(() => {
    if (expandedCapability && !selectedRows.some((row) => row.capability === expandedCapability)) {
      setExpandedCapability(null);
    }
  }, [expandedCapability, selectedRows]);

  useEffect(() => {
    if (!selectedFacilityId || !selectedCapability) {
      setEvidence([]);
      setEvidenceLoading(false);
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
    setCapabilityFilters([]);
    setSelectedCapability("icu");
    setExpandedCapability(null);
    setToastMessage("Filters reset");
    setToast(true);
    window.setTimeout(() => setToast(false), 1500);
  }

  function toggleCapabilityFilter(capability: string) {
    setCapabilityFilters((current) =>
      current.includes(capability) ? current.filter((item) => item !== capability) : [...current, capability]
    );
  }

  function toggleCapabilityEvidence(capability: string) {
    const willExpand = expandedCapability !== capability;
    setSelectedCapability(capability);
    setExpandedCapability(willExpand ? capability : null);
    if (willExpand && selectedCapability !== capability) {
      setEvidence([]);
      setEvidenceLoading(true);
    }
  }

  function submitChat(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const question = chatInput.trim();
    if (!question || chatLoading) return;
    setChatInput("");
    setChatMessages((current) => [...current, { role: "user", content: question }]);
    setChatLoading(true);
    fetchJson<ChatResponse>("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question,
        selected_facility_id: selectedFacility?.unique_id || null,
        selected_capability: selectedCapability || null
      })
    })
      .then((data) => {
        setChatMessages((current) => [...current, { role: "assistant", content: data.answer, query: question }]);
        if (data.source === "databricks_ai") {
          console.info("[TrustLens Health] chat_answered_with_databricks", { contextCount: data.context_count });
        }
      })
      .catch((caught: Error) => {
        console.error("[TrustLens Health] chat_failed", caught);
        setChatMessages((current) => [
          ...current,
          { role: "assistant", content: "I could not answer that right now because the result data or Databricks chat endpoint was unavailable.", query: question }
        ]);
      })
      .finally(() => setChatLoading(false));
  }

  function resetChat() {
    setChatInput("");
    setChatLoading(false);
    setChatMessages([INITIAL_CHAT_MESSAGE]);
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
        </div>
      </header>

      <section className="toolbar" aria-label="Filters">
        <div className="field">
          <label htmlFor="search">Search</label>
          <div className="search-control">
            <input id="search" type="search" placeholder="Facility, city, source field" value={search} onChange={(event) => setSearch(event.target.value)} />
            <button className="icon-button" type="button" title="Reset filters" aria-label="Reset filters" onClick={resetFilters}>
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                <path d="M4 12a8 8 0 1 0 2.3-5.7L4 8.6M4 4v4.6h4.6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          </div>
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
          <label>Capability</label>
          <div className="capability-filter" aria-label="Capability filters">
            {CAPABILITIES.map((capability) => {
              const selected = capabilityFilters.includes(capability);
              return (
                <span className="filter-chip-wrap" key={capability}>
                  <button
                    className={`filter-chip ${selected ? "active" : ""}`}
                    type="button"
                    aria-pressed={selected}
                    aria-describedby={`capability-tip-${capability}`}
                    aria-label={`${capability.toUpperCase()}: ${capabilityDescription(capability)}`}
                    onClick={() => toggleCapabilityFilter(capability)}
                  >
                    {capability.toUpperCase()}
                  </button>
                  <span className="capability-tooltip" id={`capability-tip-${capability}`} role="tooltip">
                    <span className="capability-tooltip-icon" aria-hidden="true">
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none">
                        <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="2" />
                        <path d="M12 11v5M12 8h.01" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
                      </svg>
                    </span>
                    <span>{capabilityDescription(capability)}</span>
                  </span>
                </span>
              );
            })}
          </div>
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
              const relevant = relevantFacilityIds.has(facility.unique_id);
              const starTitle = capabilityFilters.length > 0 ? "Most relevant for selected capabilities" : "Most relevant hospital";
              return (
                <button
                  className={`facility-row ${facility.unique_id === selectedFacilityId ? "active" : ""} ${relevant ? "relevant" : ""}`}
                  type="button"
                  key={facility.unique_id}
                  onClick={() => setSelectedFacilityId(facility.unique_id)}
                >
                  <span className="facility-name-line">
                    <strong>{facility.name}</strong>
                    {relevant && (
                      <span className="facility-star" title={starTitle}>
                        <StarIcon />
                      </span>
                    )}
                  </span>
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
          </div>

          <FacilityMap facility={selectedFacility} />

          <div className="matrix">
            <table>
              <thead>
                <tr>
                  <th style={{ width: "18%" }}>Capability</th>
                  <th style={{ width: "24%" }}>Signal</th>
                  <th style={{ width: "18%" }}>Score</th>
                  <th>Reason</th>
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
                  const expanded = expandedCapability === row.capability;
                  return (
                    <Fragment key={`${row.unique_id}-${row.capability}`}>
                      <tr
                        className={`matrix-row ${row.capability === selectedCapability ? "selected-row" : ""} ${expanded ? "expanded-row" : ""}`}
                        onClick={() => toggleCapabilityEvidence(row.capability)}
                        aria-expanded={expanded}
                      >
                        <td>
                          <button
                            className="capability-toggle"
                            type="button"
                            aria-expanded={expanded}
                            title={capabilityDescription(row.capability)}
                            aria-label={`${row.capability.toUpperCase()}: ${capabilityDescription(row.capability)}`}
                            onClick={(event) => {
                              event.stopPropagation();
                              toggleCapabilityEvidence(row.capability);
                            }}
                          >
                            <span className="matrix-caret" aria-hidden="true">
                              <svg width="15" height="15" viewBox="0 0 24 24" fill="none">
                                <path d="m8 10 4 4 4-4" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
                              </svg>
                            </span>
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
                        <td>
                          <ReasonChips row={row} />
                        </td>
                      </tr>
                      {expanded && (
                        <tr className="matrix-evidence-row" key={`${row.unique_id}-${row.capability}-evidence`}>
                          <td colSpan={4}>
                            <div className="matrix-evidence-panel">
                              {evidenceLoading && <EvidenceLoadingState />}
                              {!evidenceLoading && evidence.length === 0 && <div className="evidence-empty">No matched internal evidence for this facility and capability.</div>}
                              {!evidenceLoading && evidence.length > 0 && <EvidenceDropdowns rows={evidence} />}
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      </main>
      )}
      <div className={`toast ${toast ? "show" : ""}`} role="status" aria-live="polite">
        {toastMessage}
      </div>
      <div className={`chat-widget ${chatOpen ? "open" : ""}`}>
        {chatOpen && (
          <section className="chat-panel" aria-label="TrustLens Health chatbot">
            <div className="chat-head">
              <div className="chat-title">
                <span className="chat-title-icon" aria-hidden="true">
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none">
                    <path d="M4 5.5A3.5 3.5 0 0 1 7.5 2h9A3.5 3.5 0 0 1 20 5.5v7A3.5 3.5 0 0 1 16.5 16H12l-4.7 4.1A.8.8 0 0 1 6 19.5V16A3.5 3.5 0 0 1 4 12.8z" stroke="currentColor" strokeWidth="1.9" strokeLinejoin="round" />
                    <path d="M8 8h8M8 11h5" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" />
                  </svg>
                </span>
                <strong>TrustLens Assistant</strong>
              </div>
              <button className="chat-refresh" type="button" aria-label="Clear chat history" title="Clear chat history" onClick={resetChat}>
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                  <path d="M4 12a8 8 0 1 0 2.3-5.7L4 8.6M4 4v4.6h4.6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </button>
            </div>
            <div className="chat-messages" aria-live="polite">
              {chatMessages.map((message, index) => (
                <div className={`chat-message ${message.role}`} key={`${message.role}-${index}`}>
                  {message.role === "assistant" ? highlightedChatText(message.content, message.query) : message.content}
                </div>
              ))}
              {chatLoading && (
                <div className="chat-message assistant loading">
                  <Spinner label="Loading chat answer" />
                  Checking results.
                </div>
              )}
            </div>
            <form className="chat-form" onSubmit={submitChat}>
              <input
                aria-label="Ask about the results"
                placeholder="Ask about a hospital, signal, or capability"
                value={chatInput}
                onChange={(event) => setChatInput(event.target.value)}
              />
              <button className="primary-button" type="submit" disabled={chatLoading || !chatInput.trim()}>
                Ask
              </button>
            </form>
          </section>
        )}
        <button
          className="chat-launcher"
          type="button"
          aria-label={chatOpen ? "Close chatbot" : "Open chatbot"}
          aria-expanded={chatOpen}
          onClick={() => setChatOpen((current) => !current)}
        >
          <svg width="23" height="23" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M4 5.5A3.5 3.5 0 0 1 7.5 2h9A3.5 3.5 0 0 1 20 5.5v7A3.5 3.5 0 0 1 16.5 16H12l-4.7 4.1A.8.8 0 0 1 6 19.5V16A3.5 3.5 0 0 1 4 12.8z" stroke="currentColor" strokeWidth="1.9" strokeLinejoin="round" />
            <path d="M8 8h8M8 11h5" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" />
          </svg>
        </button>
      </div>
    </div>
  );
}

export default App;
