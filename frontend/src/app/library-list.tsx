"use client";
import { useMemo, useState } from "react";
import { SelectMenu } from "./select-menu";

type Entry = { id: string; name: string; detail: string; status: string; updatedAt: string; createdAt: string; removed?: boolean; authority?: string; sourceClass?: string };
function authorityBadges(entry: Entry): string[] {
  const badges: string[] = [];
  if (entry.authority && entry.authority !== "current" && entry.authority !== "unknown") badges.push(entry.authority);
  if (entry.sourceClass && entry.sourceClass !== "unknown") badges.push(entry.sourceClass);
  return badges;
}
export function LibraryList({ kind, entries, onOpen, onAdd }: { kind: "knowledge" | "questionnaires"; entries: Entry[]; onOpen: (id: string) => void; onAdd: () => void }) {
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("all");
  const [sort, setSort] = useState("recent");
  const options = useMemo(() => [...new Set(entries.map((item) => item.status))].sort(), [entries]);
  const filtered = useMemo(() => entries.filter((item) => `${item.name} ${item.detail}`.toLowerCase().includes(query.toLowerCase()) && (status === "all" || item.status === status)).sort((a, b) => sort === "name" ? a.name.localeCompare(b.name) : Date.parse(sort === "oldest" ? a.createdAt : b.updatedAt) - Date.parse(sort === "oldest" ? b.createdAt : a.updatedAt)), [entries, query, status, sort]);
  return <main className="library-page"><div className="library-heading"><div><p className="eyebrow">Your workspace</p><h1>{kind === "knowledge" ? "Knowledge library" : "Questionnaires"}</h1><p>{kind === "knowledge" ? "The sources behind your answers, all in one place." : "Track your questions from first draft to final review."}</p></div><button className="app-button app-button-primary" onClick={onAdd}>{kind === "knowledge" ? "+ Add knowledge" : "+ New questionnaire"}</button></div><section className="library-card"><div className="library-toolbar"><label className="library-search"><span aria-hidden="true">⌕</span><input aria-label={`Search ${kind}`} value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search by name" /></label><SelectMenu label="Filter by status" value={status} onChange={setStatus} options={[{ value: "all", label: "All statuses" }, ...options.map((option) => ({ value: option, label: option.replaceAll("_", " ") }))]} /><SelectMenu label="Sort list" value={sort} onChange={setSort} options={[{ value: "recent", label: "Recently updated" }, { value: "oldest", label: "Oldest first" }, { value: "name", label: "Name A–Z" }]} /></div><div className="library-table"><div className="library-table-head"><span>Name</span><span>Status</span><span>Details</span><span>Updated</span></div>{filtered.map((entry) => <button className="library-row" key={entry.id} onClick={() => onOpen(entry.id)}><span className="library-name"><i>{kind === "knowledge" ? "▤" : "☷"}</i><strong>{entry.name}</strong></span><span className="library-status"><b className="library-badge">{entry.status.replaceAll("_", " ")}</b>{authorityBadges(entry).map((badge) => <b key={badge} className={`library-badge library-badge-${badge}`}>{badge}</b>)}</span><span>{entry.detail}</span><span>{new Date(entry.updatedAt || entry.createdAt).toLocaleDateString()}</span></button>)}{!filtered.length && <p className="library-empty">No {kind} match your filters.</p>}</div><div className="library-count">{filtered.length} of {entries.length} shown</div></section></main>;
}
