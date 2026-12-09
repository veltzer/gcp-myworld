// What a row looks like as a card, for every page.

import { boardImage } from "./board.js";
import { $, api, pageHref, showError } from "./core.js";
import { editable, state } from "./library.js";
import { placeButton } from "./map.js";
import { languageName } from "./names.js";
import { showRow } from "./views.js";
import { visitText } from "./visits.js";
import { JOB_KINDS, LANGUAGE_LEVELS, SIDES, cornerLinks, cornerOf, detail, el, formatDate, formatPeriod, inView, linksDetail, slug, websiteButton } from "./worlds.js";

// what the picture of the rows of the view shown is called ("photo", "logo", "flag": its dialog's
// picture box says), "" for rows that never have one
function pictureName() {
	return document.getElementById(`${slug(state.view)}-form`)?.querySelector("[data-pictures]")?.dataset.what || "";
}

const NO_COVER_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 2H6c-1.1 0-2 .9-2 2v16c0 1.1.9 2 2 2h12c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2zM6 4h5v8l-2.5-1.5L6 12V4z"/></svg>';

// a camera, struck through
const NO_PHOTO_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 3 7.2 5H4c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V7c0-1.1-.9-2-2-2h-3.2L15 3H9zm3 15c-2.8 0-5-2.2-5-5s2.2-5 5-5 5 2.2 5 5-2.2 5-5 5z"/><path d="M3 2 22 21" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>';

export function cardShell(item, subtitle, kind = "photo") {
	// a poster is laid out as a cover is, and says "No poster" when there is none
	const what = kind === "poster" ? "poster" : kind === "cover" ? "cover" : pictureName();
	kind = kind === "poster" ? "cover" : kind;
	const card = el("article", "world-card");
	card.id = `${slug(state.view)}-${item.id}`;
	card.title = item.name;
	if (item.image) {
		card.classList.add("has-image", `is-${kind}`);
		const img = el("img", "world-image");
		img.src = item.image;
		img.alt = "";
		img.loading = "lazy";
		card.appendChild(img);
	} else if (kind === "cover" || pictureName()) {
		// something that could have a picture and has none gets a blank one that says so plainly
		// ("No cover", "No poster", "No photo", "No logo", "No flag"), laid out in every layout like a real one
		card.classList.add("has-image", `is-${kind}`, "no-picture");
		const slot = el("div", "world-image cover-slot");
		const blank = el("div", kind === "cover" ? "cover-blank" : "cover-blank picture-blank");
		blank.innerHTML = kind === "cover" ? NO_COVER_ICON : NO_PHOTO_ICON;
		blank.appendChild(el("span", null, `No ${what}`));
		slot.appendChild(blank);
		card.appendChild(slot);
	} else {
		// what never has a picture: an empty slot, so the list layout keeps every row the same shape
		card.appendChild(el("div", "world-image no-image"));
	}
	const body = el("div", "world-body");
	// a Hebrew title or name reads right to left, inside a page that reads left to right
	const heading = el("h2", "world-title", item.name);
	heading.dir = "auto";
	body.appendChild(heading);
	// the subtitle is text, or nodes of its own (a book's authors, as links)
	if (subtitle) {
		const line = el("p", "world-subtitle");
		line.append(subtitle);
		line.dir = "auto";
		body.appendChild(line);
	}
	const list = el("ul", "world-details");
	body.appendChild(list);
	card.appendChild(body);
	editable(card, item);
	return { card, body, list };
}

function concertCard(item) {
	const { body, card, list } = cardShell(item, item.event);
	detail(list, "Date", formatDate(item));
	// where it was: a link to the place on the Places page
	linksDetail(list, "Where", "places", item.place ? [{ id: item.place.id, name: placeName(item.place) }] : []);
	// a show named after its one performer does not repeat the name
	const performers = item.performers.length === 1 && item.performers[0].name === item.name ? [] : item.performers;
	linksDetail(list, "Groups", "groups", item.groups);
	linksDetail(list, "Performers", "people", performers);
	detail(list, "Genre", item.genre);
	if (item.alone) {
		detail(list, "With", "alone");
	}
	linksDetail(list, "With", "people", item.people);
	detail(list, "Tickets", item.tickets);
	if (item.broadcast) {
		detail(list, "Seen", "on TV");
	}
	detail(list, "Review", item.review);
	detail(list, "Remark", item.remark);
	photoCredit(body, item);
	return card;
}

// The credit a photo's license asks for, under the card: "Photo: author, license", linked to where it comes from
function photoCredit(body, item, what = "Photo") {
	if (!item.image || !item.image_source) {
		return;
	}
	const credit = el("p", "credit");
	const a = el("a", null, what);
	a.href = item.image_source;
	a.target = "_blank";
	a.rel = "noopener";
	const who = [item.image_author, item.image_license].filter(Boolean).join(", ");
	credit.append(a, who ? `: ${who}` : "");
	body.appendChild(credit);
}

// "Tmuna Theater, Tel Aviv": a place's name with its city, when it has one
function placeName(place) {
	return [place.name, place.city?.name].filter(Boolean).join(", ");
}

// "Santa Clara, California, United States of America": a city with its region and country
export function cityName(city) {
	return [city.name, city.region, city.country?.name].filter(Boolean).join(", ");
}

// how a single picker names the rows of a view
export const PICKER_LABELS = {
	places: placeName,
	cities: cityName,
	"podcast-episodes": (row) => `${row.podcast?.name}: ${row.name}`,
	// two films may share a title: the year tells them apart
	films: (row) => (row.year ? `${row.name} (${row.year})` : row.name),
	series: (row) => (row.year ? `${row.name} (${row.year})` : row.name),
};

function placeCard(item) {
	const { card, list } = cardShell(item, [item.city?.name, item.city?.country?.name].filter(Boolean).join(", "));
	cornerOf(card).appendChild(placeButton(item));
	linksDetail(list, "City", "cities", item.city ? [item.city] : []);
	detail(list, "Address", item.address);
	// how many concerts were there, always shown (0 too), then which
	// what it is (museum, concert venue, ...), each a link to its row of Place kinds
	linksDetail(list, "Kinds", "place-kinds", item.kinds);
	detail(list, "Concerts", String(item.concerts.length));
	linksDetail(list, "Seen there", "concerts", item.concerts);
	// the user's own visits there (museum visits, ...), always counted
	detail(list, "Your visits", String(item.visits));
	websiteButton(card, item.website);
	return card;
}

function groupCard(item) {
	const { card, body, list } = cardShell(item, item.description);
	// how many people are in it, always shown (0 too), then who they are
	detail(list, "Members", String(item.members.length));
	linksDetail(list, "Who", "people", item.members);
	linksDetail(list, "Performed at", "concerts", item.concerts);
	websiteButton(card, item.website);
	photoCredit(body, item);
	return card;
}

function cityCard(item) {
	const { card, body, list } = cardShell(item, [item.region, item.country?.name].filter(Boolean).join(", "));
	cornerOf(card).appendChild(placeButton(item));
	linksDetail(list, "Country", "countries", item.country ? [item.country] : []);
	detail(list, "Population", item.population === null || item.population === undefined ? "" : item.population.toLocaleString());
	// what is in it, each always counted (0 too), then which
	detail(list, "Places", String(item.places.length));
	linksDetail(list, "Which places", "places", item.places);
	linksDetail(list, "Museums", "places", item.museums);
	linksDetail(list, "Organizations", "organizations", item.organizations);
	linksDetail(list, "Headquarters of", "organizations", item.headquarters_of);
	photoCredit(body, item);
	return card;
}

// a country's picture is its flag, shown whole as a logo is
function countryCard(item) {
	const { card, body, list } = cardShell(item, `${item.cities.length.toLocaleString()} ${item.cities.length === 1 ? "city" : "cities"}`, "logo");
	cornerOf(card).appendChild(placeButton(item));
	detail(list, "Code", [item.code, item.code3].filter(Boolean).join(", "));
	linksDetail(list, "Currencies", "currencies", item.currencies);
	linksDetail(list, "Languages", "languages", item.languages);
	linksDetail(list, "Cities", "cities", item.cities);
	photoCredit(body, item, "Flag");
	return card;
}

function currencyCard(item) {
	const { card, list } = cardShell(item, [item.code, item.symbol].filter(Boolean).join(" "));
	detail(list, "Code", item.code);
	detail(list, "Symbol", item.symbol);
	detail(list, "Digits", item.digits === null ? "" : String(item.digits));
	detail(list, "Countries", String(item.countries.length));
	linksDetail(list, "Which countries", "countries", item.countries);
	return card;
}

function museumCard(item) {
	const { card, list } = cardShell(item, item.city?.name);
	cornerOf(card).appendChild(placeButton(item));
	linksDetail(list, "City", "cities", item.city ? [item.city] : []);
	detail(list, "Address", item.address);
	// every time it was visited, the latest first: the day, the rating and the company of each
	detail(list, item.visits.length === 1 ? "Visit" : "Visits", item.visits.length ? item.visits.map(visitText).join("; ") : "none yet");
	linksDetail(list, "With", "people", item.people);
	detail(list, "Review", item.visits.map((visit) => visit.review).filter(Boolean).join("; "));
	detail(list, "Remark", item.visits.map((visit) => visit.remark).filter(Boolean).join("; "));
	websiteButton(card, item.url);
	return card;
}

function organizationCard(item) {
	const { card, list } = cardShell(item, item.location, "logo");
	cornerOf(card).appendChild(placeButton(item));
	linksDetail(list, "Tags", "organization-types", item.types);
	// the office's city, and where its headquarters are when elsewhere
	linksDetail(list, "City", "cities", item.city ? [item.city] : []);
	linksDetail(list, "Headquarters", "cities", item.headquarters && item.headquarters.id !== item.city?.id ? [item.headquarters] : []);
	// how it is related to me: links to the Relation types page
	linksDetail(list, "Relation", "relation-types", item.relations);
	detail(list, "Status", item.status);
	detail(list, "What happened", item.what_happened);
	detail(list, "Address", item.address);
	// how many people are at it, always shown (0 too), then who they are
	detail(list, "People", String(item.people.length));
	// each with how they are linked: "Dana Cohen (Worked at)"
	linksDetail(list, "Who", "people", item.person_links.map((link) => ({ id: link.person.id, name: link.name })));
	detail(list, "Remark", item.remark);
	websiteButton(card, item.website);
	return card;
}

// instructor -> "Instructor"
const CERTIFICATION_KINDS = { instructor: "Instructor", professional: "Professional" };

function certificationCard(item) {
	// its picture is the logo of the organization that issued it, and its website that one's
	const { card, list } = cardShell(item, item.organization?.name || "", "logo");
	linksDetail(list, "Issued by", "organizations", item.organization ? [item.organization] : []);
	detail(list, "Kind", CERTIFICATION_KINDS[item.kind] || item.kind);
	detail(list, "Date earned", formatDate(item));
	detail(list, "Remark", item.remark);
	websiteButton(card, item.url);
	return card;
}

// who came along: "alone", or the people, each a link to People
function companyDetail(list, item) {
	if (item.alone) {
		detail(list, "With", "alone");
	}
	linksDetail(list, "With", "people", item.people);
}

function rating(item) {
	return item.rating !== null && item.rating !== undefined ? `${item.rating}/${state.config.rating_max}` : "";
}

function courseCard(item) {
	// its picture is the logo of the school that gave it, or of the provider; its link the provider's website
	const { card, list } = cardShell(item, [item.school?.name, item.provider?.name].filter(Boolean).join(", via "), "logo");
	linksDetail(list, "From", "organizations", item.school ? [item.school] : []);
	linksDetail(list, "Through", "organizations", item.provider ? [item.provider] : []);
	linksDetail(list, "Lecturer", "people", item.lecturers);
	detail(list, "Finished", formatDate(item));
	detail(list, "Remark", item.remark);
	websiteButton(card, item.url);
	return card;
}

function jobCard(item) {
	// headed by what the user was there (where is a row of its own, so neither name is broken across lines);
	// its picture is the logo of the organization it was at, and its website that one's
	const { card, list } = cardShell({ ...item, name: item.title || item.name }, formatPeriod(item), "logo");
	linksDetail(list, "At", "organizations", item.organization ? [item.organization] : []);
	detail(list, "Kind", JOB_KINDS[item.kind] || item.kind);
	detail(list, "Where", item.location);
	detail(list, "Work", item.description);
	detail(list, "Remark", item.remark);
	websiteButton(card, item.url);
	return card;
}

function degreeCard(item) {
	// its picture is the school's logo, and its website the school's
	const { card, list } = cardShell(item, formatPeriod(item), "logo");
	detail(list, "Field", item.field);
	linksDetail(list, "School", "organizations", item.organization ? [item.organization] : []);
	detail(list, "Remark", item.remark);
	websiteButton(card, item.url);
	return card;
}

function spokenLanguageCard(item) {
	const { card, list } = cardShell(item, LANGUAGE_LEVELS[item.level] || item.level);
	detail(list, "Remark", item.remark);
	return card;
}

function skillCard(item) {
	const { card, list } = cardShell(item, item.area);
	detail(list, "Remark", item.remark);
	return card;
}

function loanCard(item) {
	const { card, list } = cardShell(item, item.person ? `to ${item.person.name}` : "");
	linksDetail(list, "To", "people", item.person ? [item.person] : []);
	detail(list, "Lent", formatDate(item));
	detail(list, "Returned", item.returned ? "Yes" : "");
	detail(list, "Remark", item.remark);
	return card;
}

// an activity the user keeps a log of: how many times it was done, and when last
function activityCard(item) {
	const { card, list } = cardShell(item, item.times ? `Done ${item.times.toLocaleString()} ${item.times === 1 ? "time" : "times"}` : "Never done");
	detail(list, "Last done", item.last ? item.last.slice(0, 10) : "");
	detail(list, "Remark", item.remark);
	return card;
}

// one time an activity was done: when, where, and what was done in it
function loggedActivityCard(item) {
	const { card, list } = cardShell(item, item.location?.name || "");
	linksDetail(list, "Activity", "activities", item.activity ? [item.activity] : []);
	detail(list, "When", formatDate(item));
	linksDetail(list, "Where", "locations", item.location ? [item.location] : []);
	detail(list, "Remark", item.remark);
	return card;
}

// a talk watched or heard: when, who gave it, where it can be found again
function talkCard(item) {
	const people = item.made_by.filter((maker) => maker.view === "people");
	const { card, list } = cardShell(item, [item.kind_name, ...people.map((p) => p.name)].join(" \u00b7 "));
	detail(list, "When", formatDate(item));
	for (const maker of item.made_by) {
		linksDetail(list, maker.role, maker.view, [maker]);
	}
	if (item.rating !== null) {
		detail(list, "Rating", `${item.rating}/${state.config.rating_max}`);
	}
	detail(list, "Review", item.review);
	detail(list, "Reviewed", item.reviewed);
	linksDetail(list, "Where", "locations", item.location ? [item.location] : []);
	linksDetail(list, "Device", "devices", item.device ? [item.device] : []);
	detail(list, "In", item.language ? languageName(item.language) : "");
	detail(list, "Length", formatMinutes(item.minutes));
	detail(list, "On other sites", item.external_ids.map((external) => external.label).join(", "));
	detail(list, "Files", item.files.length ? String(item.files.length) : "");
	detail(list, "Remark", item.remark);
	websiteButton(card, item.url, "Where to watch or hear it");
	return card;
}

// a track the user played: what its tags say, and when
function musicPlayCard(item) {
	const { card, list } = cardShell(item, [item.artist, item.album].filter(Boolean).join(" \u00b7 "));
	detail(list, "When", formatDate(item));
	detail(list, "Track", item.track);
	detail(list, "Year", item.year);
	detail(list, "Genre", item.genre);
	detail(list, "Comment", item.comment);
	detail(list, "File", item.path);
	return card;
}

function taughtCourseCard(item) {
	const { card } = cardShell(item, item.category);
	return card;
}

const SVG = "http://www.w3.org/2000/svg";

// a graph's points as a line, oldest at the left, the axis from 0 to its highest value
function graphLine(points) {
	const svg = document.createElementNS(SVG, "svg");
	svg.setAttribute("class", "graph-line");
	svg.setAttribute("viewBox", "0 0 300 100");
	svg.setAttribute("preserveAspectRatio", "none");
	svg.setAttribute("role", "img");
	const times = points.map((p) => Date.parse(p.at));
	const [start, end] = [Math.min(...times), Math.max(...times)];
	const top = Math.max(1, ...points.map((p) => p.value));
	const line = document.createElementNS(SVG, "polyline");
	line.setAttribute("points", points.map((p, i) => `${end > start ? ((times[i] - start) / (end - start)) * 300 : 150},${100 - (p.value / top) * 96}`).join(" "));
	svg.appendChild(line);
	svg.setAttribute("aria-label", `${points.length} points, from 0 to ${top}`);
	return svg;
}

// a graph: its line, how many points it has and over when
function graphCard(item) {
	const { card, list } = cardShell(item, item.count ? `${item.count.toLocaleString()} points` : "No points");
	if (item.points.length) {
		card.querySelector(".world-body").insertBefore(graphLine(item.points), list);
		const values = item.points.map((p) => p.value);
		detail(list, "From", item.first.slice(0, 10));
		detail(list, "To", item.last.slice(0, 10));
		detail(list, "Values", `${Math.min(...values)} to ${Math.max(...values)} (last ${values.at(-1)})`);
	}
	detail(list, "Description", item.description);
	detail(list, "Remark", item.remark);
	return card;
}

// a named color, shown
function colorCard(item) {
	const { card, list } = cardShell(item, item.hex);
	const swatch = el("div", "color-swatch");
	swatch.style.backgroundColor = item.hex;
	swatch.title = `${item.name}: ${item.hex}`;
	card.querySelector(".world-body").insertBefore(swatch, list);
	detail(list, "Red, green, blue", `${item.red}, ${item.green}, ${item.blue}`);
	detail(list, "Added", item.added.slice(0, 10));
	return card;
}

function calendarCard(item) {
	const { card } = cardShell(item, "");
	return card;
}

// A tag group of the old database: its remark, and how many of the user's rows are in it
function tagGroupCard(item) {
	const { card, list } = cardShell({ ...item, name: item.name || "No name" }, item.remark);
	detail(list, "Remark", item.remark);
	detail(list, "Courses", item.courses ? String(item.courses) : "");
	detail(list, "Audio books heard", item.audio_books ? String(item.audio_books) : "");
	detail(list, "Talks", item.talks ? String(item.talks) : "");
	return card;
}

// A title a name may carry and what it means; the one that is none has no name
function honorificCard(item) {
	const { card, list } = cardShell({ ...item, name: item.name || "No title" }, item.description);
	detail(list, "Means", item.description);
	detail(list, "Your people with it", item.people ? String(item.people) : "");
	return card;
}

function backupCard(item) {
	const { card, list } = cardShell(item, "");
	detail(list, "Remark", item.remark);
	return card;
}

function websiteCard(item) {
	const { card, list } = cardShell(item, item.topic);
	detail(list, "Address", item.url);
	detail(list, "Remark", item.remark);
	websiteButton(card, item.url);
	return card;
}

function tripCard(item) {
	const { card, list } = cardShell(item, item.countries.map((c) => c.name).join(", "));
	detail(list, "Began", formatDate(item));
	detail(list, "Days", item.days);
	linksDetail(list, "Countries", "countries", item.countries);
	companyDetail(list, item);
	detail(list, "Remark", item.remark);
	return card;
}

// where a lecture or a rally was: the place in words, then its country
function whereText(item) {
	return [item.location, item.country?.name].filter(Boolean).join(", ");
}

function lectureCard(item) {
	const { card, list } = cardShell(item, item.lecturers.map((p) => p.name).join(", "));
	detail(list, "About", item.description);
	linksDetail(list, "Lecturer", "people", item.lecturers);
	detail(list, "Date", formatDate(item));
	detail(list, "Where", whereText(item));
	companyDetail(list, item);
	detail(list, "Rating", rating(item));
	detail(list, "Review", item.review);
	detail(list, "Remark", item.remark);
	return card;
}

function rallyCard(item) {
	const { card, list } = cardShell(item, whereText(item));
	detail(list, "Date", formatDate(item));
	companyDetail(list, item);
	detail(list, "Rating", rating(item));
	detail(list, "Review", item.review);
	detail(list, "Remark", item.remark);
	return card;
}

function audioCourseCard(item) {
	const { card, list } = cardShell(item, item.lecturers.map((p) => p.name).join(", "));
	detail(list, "Kind", item.video ? "Video course" : "");
	linksDetail(list, "Lecturer", "people", item.lecturers);
	if (item.status === "in_progress") {
		detail(list, "Status", ["In progress", item.progress].filter(Boolean).join(", "));
		detail(list, "Started", item.started.slice(0, 10));
	} else {
		detail(list, "Finished", formatDate(item));
	}
	if (item.rating !== null) {
		detail(list, "Rating", `${item.rating}/${state.config.rating_max}`);
	}
	detail(list, "Review", item.review);
	detail(list, "Reviewed", item.reviewed);
	linksDetail(list, "Where", "locations", item.location ? [item.location] : []);
	linksDetail(list, "Device", "devices", item.device ? [item.device] : []);
	detail(list, "In", item.language ? languageName(item.language) : "");
	detail(list, "Length", formatMinutes(item.minutes));
	detail(list, "Parts", item.parts === null ? "" : String(item.parts));
	for (const maker of item.made_by) {
		linksDetail(list, maker.role, "organizations", [maker]);
	}
	// how many ids it has on other sites (Amazon, Goodreads)
	detail(list, "On other sites", item.external_ids.length ? `${item.external_ids.length} ${item.external_ids.length === 1 ? "id" : "ids"}` : "");
	detail(list, "Files", item.files.length ? String(item.files.length) : "");
	cornerLinks(card, item, COURSE_CATALOGS);
	// any other page about it (one no longer sold)
	websiteButton(card, item.link);
	return card;
}

// where a course is sold, in its card's corner: The Great Courses (by its page's slug) and Audible (by its ASIN)
const COURSE_CATALOGS = [
	["great_courses_slug", "greatcourses", (courseSlug) => `https://www.thegreatcourses.com/courses/${courseSlug}`],
	["audible_asin", "audible", (asin) => `https://www.audible.com/pd/${asin}`],
];

// 1346 -> "22h 26m", 45 -> "45m"
function formatMinutes(minutes) {
	if (minutes === null) {
		return "";
	}
	const h = Math.floor(minutes / 60);
	return h ? `${h}h ${minutes % 60}m` : `${minutes}m`;
}

// an audio book, shared: the book, and its versions (Audible, MP3), each a link to its card
function audioBookCard(item) {
	const { card, list } = cardShell(item, item.authors);
	detail(list, "Subtitle", item.subtitle);
	detail(list, "Series", [item.series, item.series_sequence && `#${item.series_sequence}`].filter(Boolean).join(" "));
	linksDetail(list, "Versions", "audio-book-versions", item.versions);
	cornerLinks(card, item, BOOK_CATALOGS);
	websiteButton(card, item.url, item.url ? "Audible page" : "Page");
	return card;
}

// an audio book's pages in catalogs, by its ids there, in its card's corner
const BOOK_CATALOGS = [
	["openlibrary_id", "openlibrary", (id) => `https://openlibrary.org/works/${id}`],
	["goodreads_id", "goodreads", (id) => `https://www.goodreads.com/book/show/${id}`],
	["wikidata_id", "wikidata", (id) => `https://www.wikidata.org/wiki/${id}`],
];

// what a version is: its kind, who reads it, how long, and what Audible says of an Audible one
function versionDetails(list, item) {
	detail(list, "Kind", item.kind_name);
	detail(list, "Narrators", item.narrators);
	detail(list, "Length", formatMinutes(item.minutes));
	detail(list, "Parts", item.parts === null ? "" : String(item.parts));
	// each once: the list repeats a top genre for each path under it
	detail(list, "Genres", [...new Set(item.genres)].join(", "));
	detail(list, "Released", item.released);
	if (item.source_rating !== null) {
		detail(list, "On Audible", `${item.source_rating}/5${item.source_ratings ? ` (${item.source_ratings.toLocaleString()} ratings)` : ""}`);
	}
}

// a version of an audio book, shared; when the user heard it, a link to their listen of it
function audioBookVersionCard(item) {
	const { card, list } = cardShell(item, item.authors);
	linksDetail(list, "Book", "audio-books", item.book ? [item.book] : []);
	linksDetail(list, "You heard it", "audio-book-listens", item.listen ? [{ id: item.listen.id, name: formatDate(item.listen) || "Yes" }] : []);
	versionDetails(list, item);
	detail(list, "In", item.language ? languageName(item.language) : "");
	// who wrote, read or produced it: a person or an organization, by what they did
	for (const maker of item.made_by) {
		linksDetail(list, maker.role, maker.view, [maker]);
	}
	detail(list, "On other sites", item.external_ids.length ? `${item.external_ids.length} ${item.external_ids.length === 1 ? "id" : "ids"}` : "");
	detail(list, "Files", item.files.length ? String(item.files.length) : "");
	websiteButton(card, item.url, item.url ? "Audible page" : "Page");
	return card;
}

// an audio book the user heard: what they think of it, and the versions of it they heard, each a link to their listen
function audioBookHeardCard(item) {
	const { card, list } = cardShell(item, item.authors);
	linksDetail(list, "Book", "audio-books", item.book ? [item.book] : []);
	detail(list, "Status", { done: "Finished", in_progress: "In progress" }[item.status] || "Not started");
	rated(list, item);
	detail(list, "Reviewed", item.reviewed);
	linksDetail(list, "Versions heard", "audio-book-listens", item.listens);
	websiteButton(card, item.url, item.url ? "Audible page" : "Page");
	return card;
}

// a version the user heard: how far, when, where and on what; and what the version is
function audioBookListenCard(item) {
	const { card, list } = cardShell(item, item.authors);
	linksDetail(list, "Version", "audio-book-versions", item.version ? [item.version] : []);
	if (item.status === "done") {
		detail(list, "Finished", item.date ? formatDate(item) : "Yes");
	} else {
		detail(list, "Status", item.status === "in_progress" ? ["In progress", item.percent_heard ? `${Math.round(item.percent_heard)}% heard` : item.progress].filter(Boolean).join(", ") : "Not started");
		detail(list, "Started", item.started.slice(0, 10));
	}
	linksDetail(list, "Where", "locations", item.location ? [item.location] : []);
	linksDetail(list, "Device", "devices", item.device ? [item.device] : []);
	detail(list, "In", item.language ? languageName(item.language) : "");
	detail(list, "Remark", item.remark);
	detail(list, "Added", item.added.slice(0, 10));
	versionDetails(list, item);
	websiteButton(card, item.url, item.url ? "Audible page" : "Page");
	return card;
}

// a podcast, shared: its episodes as its feed has them, and how many of them the user heard
function podcastCard(item) {
	const { card, list } = cardShell(item, "", "cover");
	// always said, 0 too
	detail(list, "Episodes", String(item.episodes));
	detail(list, "Latest episode", item.published.slice(0, 10));
	websiteButton(card, item.url);
	return card;
}

// an episode, shared, as its feed says it; when the user heard it, a link to their hearing of it
function podcastEpisodeCard(item) {
	const { card, list } = cardShell(item, item.podcast?.name || "", "cover");
	linksDetail(list, "Podcast", "podcasts", item.podcast ? [item.podcast] : []);
	linksDetail(list, "You heard it", "episodes-heard", item.heard ? [{ id: item.heard.id, name: formatDate(item.heard) || "Yes" }] : []);
	feedDetails(list, item);
	websiteButton(card, item.url, "Listen");
	return card;
}

function feedDetails(list, item) {
	detail(list, "Number", item.number === null ? "" : String(item.number));
	detail(list, "Published", item.published.slice(0, 10));
	detail(list, "Length", formatDuration(item.duration));
	// an episode's description may run for pages: its first lines, all of it on hover and in the dialog
	const about = detail(list, "About", item.description);
	if (about) {
		about.classList.add("clamp");
		about.title = item.description;
	}
}

function rated(list, item) {
	if (item.rating !== null) {
		detail(list, "Rating", `${item.rating}/${state.config.rating_max}`);
	}
	detail(list, "Review", item.review);
}

// a podcast the user listens to: what they think of it, and the episodes of it they heard, each a link to its hearing
function podcastHeardCard(item) {
	const { card, list } = cardShell(item, "", "cover");
	linksDetail(list, "Podcast", "podcasts", item.podcast ? [item.podcast] : []);
	rated(list, item);
	// always said, 0 too
	detail(list, "Episodes heard", String(item.episodes.length));
	detail(list, "Time heard", item.duration ? formatDuration(item.duration) : "");
	detail(list, "Last heard", item.date_sort);
	linksDetail(list, "Episodes", "episodes-heard", item.episodes);
	websiteButton(card, item.url);
	return card;
}

function episodeHeardCard(item) {
	const { card, list } = cardShell(item, item.podcast?.name || "", "cover");
	linksDetail(list, "Podcast", "podcasts", item.podcast ? [item.podcast] : []);
	linksDetail(list, "Episode", "podcast-episodes", item.episode ? [item.episode] : []);
	detail(list, "Heard", formatDate(item));
	rated(list, item);
	linksDetail(list, "Where", "locations", item.location ? [item.location] : []);
	linksDetail(list, "Device", "devices", item.device ? [item.device] : []);
	feedDetails(list, item);
	websiteButton(card, item.url, "Listen");
	return card;
}

// "2014 · Christopher Nolan": when a film came out and who directed it
function filmLine(item) {
	return [item.year, item.directors].filter(Boolean).join(" \u00b7 ");
}

// what a film is: who directed it, its genres, and its pages elsewhere
function filmDetails(list, item) {
	detail(list, item.kind === "series" ? "Started" : "Year", item.year === null ? "" : String(item.year));
	detail(list, "Directed by", item.directors);
	detail(list, "Runs", item.minutes ? `${Math.floor(item.minutes / 60)}h ${String(item.minutes % 60).padStart(2, "0")}m` : "");
	detail(list, "Genres", item.genres.join(", "));
}

// a film's pages in its card's corner, by its ids there: a series is at TMDB under /tv/, a film under /movie/
const FILM_CATALOGS = [
	["imdb_id", "imdb", (id) => `https://www.imdb.com/title/${id}/`],
	["tmdb_id", "tmdb", (id, item) => `https://www.themoviedb.org/${item.kind === "series" ? "tv" : "movie"}/${id}`],
	["wikidata_id", "wikidata", (id) => `https://www.wikidata.org/wiki/${id}`],
	["rotten_tomatoes_id", "rotten_tomatoes", (id) => `https://www.rottentomatoes.com/${id}`],
];

// a film, shared; each time the user watched it (or means to), a link to that watch
function filmCard(item) {
	const { card, list } = cardShell(item, filmLine(item), "poster");
	linksDetail(list, "You watched it", item.kind === "series" ? "series-watches" : "film-watches", item.watches);
	filmDetails(list, item);
	detail(list, "Also called", item.titles.join("; "));
	// who of your people worked on it, and how you know you saw it
	linksDetail(list, "People", "people", item.credits);
	detail(list, "Known by", item.known_by.join(", "));
	cornerLinks(card, item, FILM_CATALOGS);
	return card;
}

// a time the user watched a film, or one they mean to see: when, where, on what, with whom, what they thought
function filmWatchCard(item) {
	const { card, list } = cardShell(item, filmLine(item), "poster");
	const series = item.kind === "series";
	linksDetail(list, series ? "Series" : "Film", series ? "series" : "films", item.film ? [item.film] : []);
	if (item.status === "done") {
		detail(list, "Watched", formatDate(item) || "Yes");
	} else {
		detail(list, "Status", item.status_name);
	}
	detail(list, "Seasons seen", item.seasons_seen.join(", "));
	detail(list, "Not seen", item.seasons_not_seen.join(", "));
	rated(list, item);
	linksDetail(list, "Where", "locations", item.location ? [item.location] : []);
	linksDetail(list, "Device", "devices", item.device ? [item.device] : []);
	linksDetail(list, "With", "people", item.people);
	linksDetail(list, "Recommended by", "people", item.recommended_by ? [item.recommended_by] : []);
	detail(list, "In", item.language ? languageName(item.language) : "");
	detail(list, "Tickets", item.tickets === null ? "" : String(item.tickets));
	detail(list, "Remark", item.remark);
	detail(list, "Reviewed", item.reviewed);
	filmDetails(list, item);
	cornerLinks(card, item, FILM_CATALOGS);
	return card;
}

// 3725 -> "1:02:05", 391 -> "6:31"
function formatDuration(seconds) {
	if (seconds === null) {
		return "";
	}
	const [h, m, s] = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60];
	const two = (n) => String(n).padStart(2, "0");
	return h ? `${h}:${two(m)}:${two(s)}` : `${m}:${two(s)}`;
}

// What YouTube says of a video, in its dialog: only read, never typed (the
// YouTube importers refresh it). A new video, or one YouTube says nothing of,
// shows each with a dash, so the dialog is the same shape every time.
export function showYouTubeFacts(item) {
	const dash = (value) => (value === null || value === undefined || value === "" ? "\u2014" : String(value));
	const facts = [
		["Channel", item?.channel],
		["Category", item?.category],
		["Length", item?.duration === null || item?.duration === undefined ? null : formatDuration(item.duration)],
		["Uploaded", item?.uploaded],
		["Views", item?.views === null || item?.views === undefined ? null : item.views.toLocaleString()],
		["On YouTube", item ? (item.unavailable ? "No longer" : "Yes") : null],
	];
	showFacts("youtube-facts", facts.map(([label, value]) => [label, dash(value)]));
}

// A podcast's episodes, in its dialog: how many its feed has and the newest's
// date; a new podcast has none yet. What the user heard is in Your podcasts.
export function showPodcastFacts(item) {
	showFacts("podcast-facts", [
		["Episodes", String(item?.episodes ?? 0)],
		["Latest episode", item?.published ? item.published.slice(0, 10) : "\u2014"],
	]);
}

function showFacts(id, facts) {
	$(id).replaceChildren(...facts.map(([label, value]) => {
		const fact = el("span", "fact");
		fact.append(el("span", "label", label), el("span", "value", value));
		return fact;
	}));
}

function youtubeCard(item) {
	// YouTube's own thumbnail (a grey one when the video is gone); one YouTube
	// no longer has may have no name: it goes by its id
	const shown = {
		...item,
		name: item.name || `Unavailable video ${item.youtube_id}`,
		image: `https://i.ytimg.com/vi/${item.youtube_id}/hqdefault.jpg`,
	};
	const { card, list } = cardShell(shown, item.channel);
	// the dialog edits the row as it is, with no name made up for it
	editable(card, item);
	if (item.unavailable) {
		detail(list, "Status", "No longer on YouTube");
	}
	detail(list, "Watched", formatDate(item));
	detail(list, "Category", item.category);
	detail(list, "Length", formatDuration(item.duration));
	detail(list, "Uploaded", item.uploaded);
	if (item.views !== null) {
		detail(list, "Views", item.views.toLocaleString());
	}
	if (item.rating !== null) {
		detail(list, "Rating", `${item.rating}/${state.config.rating_max}`);
	}
	detail(list, "Review", item.review);
	detail(list, "Reviewed", item.reviewed);
	linksDetail(list, "Where", "locations", item.location ? [item.location] : []);
	linksDetail(list, "Device", "devices", item.device ? [item.device] : []);
	linksDetail(list, "With", "people", item.people);
	detail(list, "In", item.language ? languageName(item.language) : "");
	detail(list, "Remark", item.remark);
	websiteButton(card, `https://www.youtube.com/watch?v=${item.youtube_id}`, "On YouTube");
	return card;
}

function chessCard(item) {
	// its picture is where the pieces ended, seen from the side the user played; one with no move has none
	const shown = { ...item, image: item.plies && item.position ? boardImage(item.position, item.color === "black") : null };
	const side = item.color ? ` as ${SIDES[item.color]}` : "";
	const { card, list } = cardShell(shown, `${item.outcome}${side} against ${item.opponent}`, "logo");
	card.classList.add("is-board");
	editable(card, item);
	detail(list, "Played", formatDate(item));
	detail(list, "Result", item.result === "*" ? "No result" : item.result);
	detail(list, "Ended", item.termination);
	const showElo = (elo) => (elo === null ? "unrated" : String(elo));
	if (item.rating !== null || item.opponent_rating !== null) {
		detail(list, "Ratings", `${showElo(item.rating)} (me), ${showElo(item.opponent_rating)} (${item.opponent})`);
	}
	detail(list, "Moves", item.plies ? String(Math.ceil(item.plies / 2)) : "Not recorded");
	detail(list, "Time control", item.time_control);
	detail(list, "Opening", [item.eco, item.opening].filter(Boolean).join(" "));
	detail(list, "Event", item.event);
	detail(list, "Site", item.site);
	detail(list, "Remark", item.remark);
	websiteButton(card, item.link, "The game online");
	return card;
}

// every view's card maker: each view has the List, Cards, Tiles and Gallery layouts
export const CARDS = {
	concerts: concertCard,
	museums: museumCard,
	"audio-courses": audioCourseCard,
	"audio-books": audioBookCard,
	"audio-book-versions": audioBookVersionCard,
	"audio-books-heard": audioBookHeardCard,
	"audio-book-listens": audioBookListenCard,
	podcasts: podcastCard,
	"podcast-episodes": podcastEpisodeCard,
	"podcasts-heard": podcastHeardCard,
	"episodes-heard": episodeHeardCard,
	films: filmCard,
	"film-watches": filmWatchCard,
	series: filmCard,
	"series-watches": filmWatchCard,
	youtube: youtubeCard,
	chess: chessCard,
	certifications: certificationCard,
	courses: courseCard,
	jobs: jobCard,
	degrees: degreeCard,
	"spoken-languages": spokenLanguageCard,
	skills: skillCard,
	loans: loanCard,
	websites: websiteCard,
	activities: activityCard,
	"activity-log": loggedActivityCard,
	talks: talkCard,
	"music-plays": musicPlayCard,
	"taught-courses": taughtCourseCard,
	graphs: graphCard,
	colors: colorCard,
	calendars: calendarCard,
	"tag-groups": tagGroupCard,
	backups: backupCard,
	trips: tripCard,
	lectures: lectureCard,
	rallies: rallyCard,
	places: placeCard,
	cities: cityCard,
	countries: countryCard,
	currencies: currencyCard,
	"place-kinds": sharedNameCard,
	"visit-types": sharedNameCard,
	"external-kinds": externalKindCard,
	"credit-roles": describedCard,
	"evidence-kinds": describedCard,
	genres: describedCard,
	"media-kinds": describedCard,
	honorifics: honorificCard,
	"work-kinds": workKindCard,
	groups: groupCard,
	organizations: organizationCard,
	people: personCard,
	"organization-types": typeCard,
	"person-types": typeCard,
	"relation-types": typeCard,
	"person-relation-types": typeCard,
	"person-organization-types": typeCard,
	devices: typeCard,
	locations: typeCard,
	languages: languageCard,
};

// Material "link"
const LINK_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3.9 12c0-1.71 1.39-3.1 3.1-3.1h4V7H7c-2.76 0-5 2.24-5 5s2.24 5 5 5h4v-1.9H7c-1.71 0-3.1-1.39-3.1-3.1zM8 13h8v-2H8v2zm9-6h-4v1.9h4c1.71 0 3.1 1.39 3.1 3.1s-1.39 3.1-3.1 3.1h-4V17h4c2.76 0 5-2.24 5-5s-2.24-5-5-5z"/></svg>';

// Everything that ties a person to the user, grouped, each entry a link to its card: the rows that name
// them, as the server finds them (connections.PERSON_LINKS: every table that points at a person; in a
// view, only the pages it shows), then how they are related to other people and to organizations.
async function showConnections(person) {
	const named = await api(`/api/people/${person.id}/connections`);
	const groups = [
		...named.map((group) => [group.label, group.items]),
		// how they are related to other people, both ways; each links to the other person
		["Related people", [...person.relations, ...person.related].map((r) => ({ id: r.person.id, name: r.name, view: "people" }))],
		["Organizations", person.organization_links.map((link) => ({ id: link.organization.id, name: link.name, view: "organizations" }))],
	].map(([label, items]) => [label, items.filter((item) => inView(item.view))]).filter(([, items]) => items.length > 0);
	$("connections-title").textContent = person.name;
	const body = $("connections-body");
	body.replaceChildren();
	if (groups.length === 0) {
		body.appendChild(el("p", "empty", "Nothing links you yet: no concert, trip, lecture, book, group, organization or anything else."));
	}
	for (const [label, items] of groups) {
		body.appendChild(el("h3", null, `${label} (${items.length})`));
		const ul = el("ul");
		for (const item of items) {
			const li = el("li");
			const when = formatDate(item);
			if (when) {
				li.appendChild(el("span", "when", when));
			}
			const a = el("a", "person-link", item.name);
			a.href = pageHref(`${item.view}/${item.id}`);
			a.onclick = (event) => {
				event.preventDefault();
				$("connections-dialog").close();
				showRow(item.view, item.id).catch((e) => showError(e.message));
			};
			li.appendChild(a);
			ul.appendChild(li);
		}
		body.appendChild(ul);
	}
	$("connections-dialog").showModal();
}

// the pin's corner on a person's card: how they are connected to the user
function connectionsButton(person) {
	const button = el("button", "icon-button place-button");
	button.type = "button";
	button.title = `How you are connected to ${person.name}`;
	button.setAttribute("aria-label", button.title);
	button.innerHTML = LINK_ICON;
	button.onclick = () => showConnections(person).catch((e) => showError(e.message));
	return button;
}

// The sites a person's card links to: [what the link is called here, the site's mark (SITES), the kinds of id that lead there]
const PERSON_SITES = [
	["imdb", "imdb", ["imdb_person_id"]],
	["wikipedia", "wikipedia", ["wikipedia_en_id", "wikipedia_he_id"]],
	["greatcourses", "greatcourses", ["ttc_new_prof_id", "ttc_professor_id"]],
];

// 1 -> "1st", 2 -> "2nd", 11 -> "11th"
function ordinalWord(n) {
	const tens = n % 100;
	const suffix = tens >= 11 && tens <= 13 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th";
	return `${n}${suffix}`;
}

function personCard(item) {
	const { card, list } = cardShell(item, item.description);
	cornerOf(card).appendChild(connectionsButton(item));
	// their pages on the sites most people here have one on, always in the same place
	const pages = Object.fromEntries(PERSON_SITES.map(([key, , kinds]) => [key, item.external_ids.find((external) => kinds.includes(external.kind) && external.url)?.url]));
	cornerLinks(card, pages, PERSON_SITES.map(([key, site]) => [key, site, (url) => url]));
	// their names but the one shown (the one in the preferred language), each with its language
	const others = [{ language: "en", name: item.english_name }, ...item.names].filter((n) => n.name && n.name !== item.name);
	detail(list, "Other names", others.map((n) => `${n.name} (${languageName(n.language)})`).join("; "));
	// which of several people of the same name
	detail(list, "Which", item.ordinal ? `The ${ordinalWord(item.ordinal)} of that name` : "");
	linksDetail(list, "Profession", "person-types", item.types);
	// how many ids they have on other sites, beyond those in the corner
	detail(list, "On other sites", item.external_ids.length ? `${item.external_ids.length} ${item.external_ids.length === 1 ? "id" : "ids"}` : "");
	// each with how they are linked: "Worked at Schema", "Mother of Dana"
	linksDetail(list, "Organizations", "organizations", item.organization_links.map((link) => ({ id: link.organization.id, name: link.name })));
	linksDetail(list, "Relations", "people", [...item.relations, ...item.related].map((r) => ({ id: r.person.id, name: r.name })));
	return card;
}

// what the rows of each enumeration view are counted in
const TYPE_COUNTS = {
	"organization-types": "Organizations",
	"person-types": "People",
	"relation-types": "Organizations",
	"person-relation-types": "Relations",
	"person-organization-types": "Links",
	devices: "Recordings",
	locations: "Recordings",
};

// A language of the languages table: its code, the script it is written in, and how much is said in it
function languageCard(item) {
	// its picture is its own name in its own script
	const { card, list } = cardShell(item, item.native);
	detail(list, "Code", item.code);
	// its three-letter codes: one when the two are the same
	detail(list, "ISO 639-2", [...new Set([item.iso_639_2b, item.iso_639_2t].filter(Boolean))].join(", "));
	detail(list, "Script", item.script);
	// always shown, 0 too
	detail(list, "Used by", String(item.count));
	return card;
}

// A row of a shared list of names (place kinds, visit types): how many places are of it, or how many of
// the user's visits
function sharedNameCard(item) {
	const { card, list } = cardShell(item, "");
	detail(list, state.view === "place-kinds" ? "Places" : "Your visits", String(item.count));
	return card;
}

// A kind of id on another site: what it is called in words, and the address its ids have there
function externalKindCard(item) {
	const { card, list } = cardShell(item, item.label);
	detail(list, "Label", item.label);
	detail(list, "Address", item.template);
	detail(list, "Remark", item.remark);
	return card;
}

// A row of a shared list that says what it is in a sentence (credit roles, ways of knowing); a role also has
// the name it is known by
function describedCard(item) {
	const said = "remark" in item ? item.remark : item.description;
	const { card, list } = cardShell(item, said);
	if ("slug" in item) {
		detail(list, "Known as", item.slug);
	}
	detail(list, "remark" in item ? "Remark" : "Description", said);
	return card;
}

// what a kind of work can be, each a yes or a no of its row
const WORK_KIND_FLAGS = { is_video: "Seen", is_audio: "Heard", is_live: "Live", is_text: "Read", is_study: "Studied" };

// A kind of work, as the old database told them apart: what it is, in words
function workKindCard(item) {
	const what = Object.entries(WORK_KIND_FLAGS).filter(([flag]) => item[flag]).map(([, word]) => word).join(", ");
	const { card, list } = cardShell(item, what);
	detail(list, "What it is", what);
	detail(list, "Remark", item.remark);
	return card;
}

// A row of an enumeration (types, relation types, devices), with how many rows are of it;
// a person relation type also with how it reads the other way ("Mother of" / "Child of")
// what a device plays (a location has the first only), each a yes or no of its row: [field, the word for it]
const KIND_FLAGS = [["is_video", "Video"], ["is_audio", "Audio"], ["is_text", "Text"], ["is_browser", "The web"]];

function typeCard(item) {
	const { card, body, list } = cardShell(item, item.description);
	if ("inverse" in item) {
		detail(list, "Other way", item.inverse || item.name);
	}
	// always shown, 0 too
	detail(list, TYPE_COUNTS[state.view], String(item.count));
	// what a device plays, and whether films are watched at a location
	detail(list, state.view === "locations" ? "For" : "Plays", KIND_FLAGS.filter(([flag]) => item[flag]).map(([, word]) => word).join(", "));
	// a device has a photo of itself, a profession one of someone at that work
	photoCredit(body, item);
	return card;
}
