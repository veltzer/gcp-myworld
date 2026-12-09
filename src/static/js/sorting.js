// Sorting a list, and the tools over it.

import { CARDS } from "./cards.js";
import { updateViewChecks } from "./checks.js";
import { $ } from "./core.js";
import { renderEntries, state } from "./library.js";
import { MAPPED } from "./map.js";
import { pagerOff, renderWorld } from "./paging.js";
import { FILTERED_VIEWS, WORLDS, canChange, sharedLockedWhy } from "./worlds.js";

// view -> the fields it can be sorted by: [key, label, value of an item, first direction].
// The first field is the default. A view with none still shows the (disabled) control.
const SORTS = {
	library: [
		["updated", "Recently changed", (e) => e.updated_at, "desc"],
		["title", "Title", (e) => e.title, "asc"],
		["creator", "Creator", (e) => e.creator, "asc"],
		["year", "Year", (e) => e.year, "desc"],
		["status", "Status", (e) => state.config.statuses[e.status] || e.status, "asc"],
		["rating", "Rating", (e) => e.rating, "desc"],
		["started", "Started", (e) => e.started_on, "desc"],
		["finished", "Finished", (e) => e.finished_on, "desc"],
	],
	concerts: [
		["date", "Date", (c) => c.date_sort, "desc"],
		["name", "Name", (c) => c.name, "asc"],
		["place", "Place", (c) => c.place?.name, "asc"],
		["city", "City", (c) => c.place?.city?.name, "asc"],
		["genre", "Genre", (c) => c.genre, "asc"],
		["tickets", "Tickets", (c) => c.tickets, "desc"],
	],
	museums: [
		["date", "Date", (m) => m.date_sort, "desc"],
		["name", "Name", (m) => m.name, "asc"],
		["city", "City", (m) => m.city?.name, "asc"],
		["rating", "Rating", (m) => m.rating, "desc"],
		["visits", "Visits", (m) => m.visits.length, "desc"],
	],
	"audio-courses": [
		["date", "Finished", (c) => c.date_sort, "desc"],
		["name", "Name", (c) => c.name, "asc"],
		["lecturer", "Lecturer", (c) => c.lecturers[0]?.name, "asc"],
		["rating", "Rating", (c) => c.rating, "desc"],
		["started", "Started", (c) => c.started, "desc"],
	],
	"audio-books-heard": [
		// when a version of it was finished, else came into the library
		["date", "Date", (b) => b.date_sort, "desc"],
		["name", "Title", (b) => b.name, "asc"],
		["author", "Author", (b) => b.authors, "asc"],
		["rating", "Rating", (b) => b.rating, "desc"],
		["versions", "Versions heard", (b) => b.listens.length, "desc"],
	],
	"audio-book-listens": [
		// when finished, else when it came into the library
		["date", "Date", (b) => b.date_sort, "desc"],
		["name", "Title", (b) => b.name, "asc"],
		["author", "Author", (b) => b.authors, "asc"],
		["kind", "Kind", (b) => b.kind_name, "asc"],
		["heard", "Heard", (b) => (b.finished ? 100 : b.percent_heard), "desc"],
		["length", "Length", (b) => b.minutes, "desc"],
		["released", "Released", (b) => b.released, "desc"],
		["source_rating", "Rating there", (b) => b.source_rating, "desc"],
	],
	"audio-books": [
		["name", "Title", (b) => b.name, "asc"],
		["author", "Author", (b) => b.authors, "asc"],
		["versions", "Versions", (b) => b.versions.length, "desc"],
	],
	"audio-book-versions": [
		["name", "Title", (v) => v.name, "asc"],
		["author", "Author", (v) => v.authors, "asc"],
		["kind", "Kind", (v) => v.kind_name, "asc"],
		["length", "Length", (v) => v.minutes, "desc"],
		["released", "Released", (v) => v.released, "desc"],
		["source_rating", "Rating there", (v) => v.source_rating, "desc"],
	],
	podcasts: [
		["name", "Name", (p) => p.name, "asc"],
		// the newest episode's publishing
		["published", "Latest episode", (p) => p.published, "desc"],
		["episodes", "Episodes", (p) => p.episodes, "desc"],
		["heard", "Heard", (p) => p.heard, "desc"],
	],
	"podcast-episodes": [
		["published", "Published", (e) => e.published, "desc"],
		["name", "Title", (e) => e.name, "asc"],
		["podcast", "Podcast", (e) => e.podcast?.name, "asc"],
		["number", "Number", (e) => e.number, "asc"],
		["duration", "Length", (e) => e.duration, "desc"],
		["heard", "Heard", (e) => e.heard?.date_sort ?? null, "desc"],
	],
	"podcasts-heard": [
		// when an episode of it was last heard
		["date", "Last heard", (p) => p.date_sort, "desc"],
		["name", "Name", (p) => p.name, "asc"],
		["rating", "Rating", (p) => p.rating, "desc"],
		["episodes", "Episodes heard", (p) => p.episodes.length, "desc"],
		["duration", "Time heard", (p) => p.duration, "desc"],
	],
	"episodes-heard": [
		["date", "Heard", (e) => e.date_sort, "desc"],
		["name", "Title", (e) => e.name, "asc"],
		["podcast", "Podcast", (e) => e.podcast?.name, "asc"],
		["published", "Published", (e) => e.published, "desc"],
		["number", "Number", (e) => e.number, "asc"],
		["duration", "Length", (e) => e.duration, "desc"],
		["rating", "Rating", (e) => e.rating, "desc"],
	],
	films: [
		["name", "Title", (f) => f.name, "asc"],
		["year", "Year", (f) => f.year, "desc"],
		["director", "Director", (f) => f.directors, "asc"],
		// how many times, and when last
		["watched", "Times watched", (f) => f.watches.length, "desc"],
		["seen", "Last seen", (f) => f.date_sort, "desc"],
	],
	"film-watches": [
		["date", "Watched", (w) => w.date_sort, "desc"],
		["name", "Title", (w) => w.name, "asc"],
		["year", "Year", (w) => w.year, "desc"],
		["director", "Director", (w) => w.directors, "asc"],
		["rating", "Rating", (w) => w.rating, "desc"],
		["status", "Status", (w) => w.status_name, "asc"],
	],
	series: [
		["name", "Title", (f) => f.name, "asc"],
		["year", "Started", (f) => f.year, "desc"],
		// how many times, and when last
		["watched", "Times watched", (f) => f.watches.length, "desc"],
		["seen", "Last seen", (f) => f.date_sort, "desc"],
	],
	"series-watches": [
		["date", "Watched", (w) => w.date_sort, "desc"],
		["name", "Title", (w) => w.name, "asc"],
		["year", "Started", (w) => w.year, "desc"],
		["rating", "Rating", (w) => w.rating, "desc"],
		["seasons", "Seasons seen", (w) => w.seasons_seen.length, "desc"],
		["status", "Status", (w) => w.status_name, "asc"],
	],
	youtube: [
		["date", "Watched", (v) => v.date_sort, "desc"],
		["name", "Name", (v) => v.name, "asc"],
		["rating", "Rating", (v) => v.rating, "desc"],
		["channel", "Channel", (v) => v.channel, "asc"],
		["views", "Views", (v) => v.views, "desc"],
		["duration", "Length", (v) => v.duration, "desc"],
		["uploaded", "Uploaded", (v) => v.uploaded, "desc"],
	],
	courses: [
		["date", "Finished", (c) => c.date_sort, "desc"],
		["name", "Name", (c) => c.name, "asc"],
		["provider", "Through", (c) => c.provider?.name, "asc"],
	],
	jobs: [
		["date", "Began", (j) => j.date_sort, "desc"],
		["title", "Title", (j) => j.title, "asc"],
		["organization", "At", (j) => j.organization?.name, "asc"],
	],
	degrees: [
		["date", "Began", (d) => d.date_sort, "desc"],
		["name", "Name", (d) => d.name, "asc"],
		["organization", "School", (d) => d.organization?.name, "asc"],
	],
	"spoken-languages": [
		["level", "Level", (s) => s.level_sort, "desc"],
		["name", "Name", (s) => s.name, "asc"],
	],
	skills: [
		["area", "Area", (s) => s.area, "asc"],
		["name", "Name", (s) => s.name, "asc"],
	],
	loans: [
		["date", "Lent", (l) => l.date_sort, "desc"],
		["name", "What", (l) => l.name, "asc"],
		["person", "To", (l) => l.person?.name, "asc"],
	],
	activities: [
		["name", "Name", (a) => a.name, "asc"],
		["times", "Times done", (a) => a.times, "desc"],
		["last", "Last done", (a) => a.last, "desc"],
	],
	"activity-log": [
		["date", "When", (d) => d.date_sort, "desc"],
		["name", "Activity", (d) => d.name, "asc"],
		["where", "Where", (d) => d.location?.name, "asc"],
	],
	talks: [
		["date", "When", (t) => t.date_sort, "desc"],
		["name", "Name", (t) => t.name, "asc"],
		["rating", "Rating", (t) => t.rating, "desc"],
	],
	"music-plays": [
		["date", "When", (p) => p.date_sort, "desc"],
		["artist", "Artist", (p) => p.artist, "asc"],
		["album", "Album", (p) => p.album, "asc"],
		["title", "Title", (p) => p.name, "asc"],
	],
	"taught-courses": [
		["category", "Category", (c) => `${c.category}\u0000${c.name}`, "asc"],
		["name", "Name", (c) => c.name, "asc"],
	],
	graphs: [
		["name", "Name", (g) => g.name, "asc"],
		["count", "Points", (g) => g.count, "desc"],
		["last", "Last point", (g) => g.last, "desc"],
	],
	colors: [
		["name", "Name", (c) => c.name, "asc"],
		["hex", "Color", (c) => c.hex, "asc"],
		["brightness", "Brightness", (c) => 0.299 * c.red + 0.587 * c.green + 0.114 * c.blue, "desc"],
	],
	calendars: [["name", "Name", (c) => c.name, "asc"]],
	"tag-groups": [
		["name", "Name", (g) => g.name, "asc"],
		["size", "Rows in it", (g) => g.courses + g.audio_books + g.talks, "desc"],
	],
	honorifics: [
		["name", "Title", (h) => h.name, "asc"],
		["people", "People with it", (h) => h.people, "desc"],
	],
	backups: [["at", "When", (b) => b.at, "desc"]],
	websites: [
		["name", "Name", (w) => w.name, "asc"],
		["topic", "Topic", (w) => w.topic, "asc"],
	],
	trips: [
		["date", "Began", (t) => t.date_sort, "desc"],
		["name", "Where to", (t) => t.name, "asc"],
		["days", "Days", (t) => t.days, "desc"],
	],
	lectures: [
		["date", "Date", (l) => l.date_sort, "desc"],
		["name", "Name", (l) => l.name, "asc"],
		["rating", "Rating", (l) => l.rating, "desc"],
	],
	rallies: [
		["date", "Date", (r) => r.date_sort, "desc"],
		["name", "Name", (r) => r.name, "asc"],
		["rating", "Rating", (r) => r.rating, "desc"],
	],
	certifications: [
		["date", "Date earned", (c) => c.date_sort, "desc"],
		["name", "Name", (c) => c.name, "asc"],
		["organization", "Issued by", (c) => c.organization?.name, "asc"],
		["kind", "Kind", (c) => c.kind, "asc"],
	],
	chess: [
		["date", "Played", (g) => g.date, "desc"],
		["opponent", "Opponent", (g) => g.opponent, "asc"],
		["outcome", "Result", (g) => g.outcome, "desc"],
		["rating", "My rating", (g) => g.rating, "desc"],
		["opponent_rating", "Opponent's rating", (g) => g.opponent_rating, "desc"],
		["plies", "Moves", (g) => g.plies, "desc"],
		["opening", "Opening", (g) => g.opening, "asc"],
		["eco", "ECO", (g) => g.eco, "asc"],
		["time_control", "Time control", (g) => g.time_control, "asc"],
		["site", "Site", (g) => g.site, "asc"],
	],
	cities: [
		["name", "Name", (c) => c.name, "asc"],
		["country", "Country", (c) => c.country?.name, "asc"],
		["places", "Places", (c) => c.places.length, "desc"],
		["population", "Population", (c) => c.population, "desc"],
	],
	countries: [
		["name", "Name", (c) => c.name, "asc"],
		["code", "Code", (c) => c.code, "asc"],
		["cities", "Cities", (c) => c.cities.length, "desc"],
	],
	currencies: [
		["code", "Code", (c) => c.code, "asc"],
		["name", "Name", (c) => c.name, "asc"],
		["countries", "Countries", (c) => c.countries.length, "desc"],
	],
	groups: [
		["name", "Name", (g) => g.name, "asc"],
		["members", "Members", (g) => g.members.length, "desc"],
		["concerts", "Concerts", (g) => g.concerts.length, "desc"],
	],
	places: [
		["name", "Name", (p) => p.name, "asc"],
		["city", "City", (p) => p.city?.name, "asc"],
		["country", "Country", (p) => p.city?.country?.name, "asc"],
		["concerts", "Concerts", (p) => p.concerts.length, "desc"],
	],
	people: [
		["first_name", "First name", (p) => p.first_name, "asc"],
		["honorific", "Honorific", (p) => p.honorific, "asc"],
		["middle_name", "Middle name", (p) => p.middle_name, "asc"],
		["surname", "Surname", (p) => p.surname, "asc"],
		["type", "Profession", (p) => p.types[0]?.name, "asc"],
		["organization", "Organization", (p) => p.organizations[0]?.name, "asc"],
	],
	organizations: [
		["name", "Name", (o) => o.name, "asc"],
		["type", "Type", (o) => o.types[0]?.name, "asc"],
		["people", "People", (o) => o.people.length, "desc"],
		["status", "Status", (o) => o.status, "asc"],
		["location", "Location", (o) => o.location, "asc"],
	],
	"organization-types": [
		["name", "Name", (t) => t.name, "asc"],
		["count", "Organizations", (t) => t.count, "desc"],
	],
	"person-types": [
		["name", "Name", (t) => t.name, "asc"],
		["count", "People", (t) => t.count, "desc"],
	],
	"relation-types": [
		["name", "Name", (t) => t.name, "asc"],
		["count", "Organizations", (t) => t.count, "desc"],
	],
	"person-relation-types": [
		["name", "Name", (t) => t.name, "asc"],
		["inverse", "Other way", (t) => t.inverse, "asc"],
		["count", "Relations", (t) => t.count, "desc"],
	],
	"person-organization-types": [
		["name", "Name", (t) => t.name, "asc"],
		["count", "Links", (t) => t.count, "desc"],
	],
	devices: [
		["name", "Name", (t) => t.name, "asc"],
		["count", "Used by", (t) => t.count, "desc"],
	],
	locations: [
		["name", "Name", (t) => t.name, "asc"],
		["count", "Used by", (t) => t.count, "desc"],
	],
	languages: [
		["order", "Order", (l) => l.id, "asc"],
		["name", "Name", (l) => l.name, "asc"],
		["code", "Code", (l) => l.code, "asc"],
		["script", "Script", (l) => l.script, "asc"],
		["count", "Used by", (l) => l.count, "desc"],
	],
};

const SORT_KEY = "myworld.sort";

// views that are a page of their own, outside the tabs: nothing to search, sort or add
const PAGES = new Set(["stats", "imports", "shared-views", "users", "checks", "schema"]);

function sortFields() {
	if (PAGES.has(state.view)) {
		return [];
	}
	return SORTS[state.view in WORLDS ? state.view : "library"] || [];
}

// the chosen field and direction of the view on screen, remembered in this browser
function savedSorts() {
	try {
		return JSON.parse(window.localStorage.getItem(SORT_KEY) || "{}");
	} catch {
		return {};
	}
}

export function currentSort() {
	const fields = sortFields();
	const saved = savedSorts()[state.view];
	const field = fields.find(([key]) => key === saved?.key) || fields[0];
	return field ? { field, direction: saved?.key === field[0] ? saved.direction : field[3] } : null;
}

function saveSort(key, direction) {
	const sorts = savedSorts();
	sorts[state.view] = { key, direction };
	try {
		window.localStorage.setItem(SORT_KEY, JSON.stringify(sorts));
	} catch {
		// private window or blocked storage: the choice lasts until reload
	}
}

const COLLATOR = new Intl.Collator(undefined, { sensitivity: "base", numeric: true });

// Sorted by the current field; an item without a value goes last either way.
export function sortItems(items) {
	const sort = currentSort();
	if (!sort) {
		return items;
	}
	const get = sort.field[2];
	const sign = sort.direction === "desc" ? -1 : 1;
	const empty = (v) => v === null || v === undefined || v === "";
	return [...items].sort((a, b) => {
		const x = get(a);
		const y = get(b);
		if (empty(x) || empty(y)) {
			return empty(x) - empty(y);
		}
		const order = typeof x === "number" && typeof y === "number" ? x - y : COLLATOR.compare(String(x), String(y));
		return sign * order;
	});
}

// Material arrow_upward / arrow_downward
const ARROWS = {
	asc: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12l1.41 1.41L11 7.83V20h2V7.83l5.58 5.59L20 12l-8-8-8 8z"/></svg>',
	desc: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 12l-1.41-1.41L13 16.17V4h-2v12.17l-5.58-5.59L4 12l8 8 8-8z"/></svg>',
};

// The toolbar for the view on screen: every control is always there, disabled where it does not apply.
export function updateTools() {
	const select = $("sort-field");
	const fields = sortFields();
	const sort = currentSort();
	select.replaceChildren(...(fields.length ? fields : [["", "Sort"]]).map(([key, label]) => {
		const option = document.createElement("option");
		option.value = key;
		option.textContent = label;
		return option;
	}));
	select.disabled = fields.length === 0;
	select.value = sort ? sort.field[0] : "";
	const direction = sort ? sort.direction : "asc";
	const button = $("sort-direction");
	button.disabled = !sort;
	button.innerHTML = ARROWS[direction];
	button.title = direction === "asc" ? "Ascending: click for descending" : "Descending: click for ascending";
	button.setAttribute("aria-label", button.title);
	// the stats, imports, users and checks pages have nothing to search or add: both stay, disabled
	$("world-search").disabled = PAGES.has(state.view);
	// a shared page (places, cities, ...) is added to by admins only: the button stays, disabled for anyone else
	const shared = !canChange(state.view);
	// a page of shared data filtered for the user (Your podcasts) is added to elsewhere: the button stays, disabled
	const filtered = FILTERED_VIEWS[state.view];
	$("fab").disabled = PAGES.has(state.view) || shared || Boolean(filtered);
	$("fab").title = shared ? sharedLockedWhy() : filtered || "Add";
	const cards = state.view in CARDS || state.view in state.config.kinds;
	for (const layout of $("layouts").querySelectorAll("button")) {
		layout.disabled = !cards || (layout.dataset.layout === "map" && !MAPPED.has(state.view));
	}
	$("layouts").setAttribute("aria-disabled", String(!cards));
	if (PAGES.has(state.view)) {
		pagerOff();
	}
	updateViewChecks();
}

// After a change to the search, the filter or the sort: redraw what is on screen.
export function rerender() {
	if (PAGES.has(state.view)) {
		return;
	}
	if (state.view in WORLDS) {
		renderWorld();
	} else {
		renderEntries();
	}
}

export function setupSort() {
	$("sort-field").onchange = () => {
		const field = sortFields().find(([key]) => key === $("sort-field").value);
		saveSort(field[0], field[3]);
		updateTools();
		rerender();
	};
	$("sort-direction").onclick = () => {
		const sort = currentSort();
		saveSort(sort.field[0], sort.direction === "asc" ? "desc" : "asc");
		updateTools();
		rerender();
	};
}
