# How long the main page takes to load

Measured on 2026-12-08 against the live site and its database. The
library page took about 3 s to show its first list when the browser
already had the scripts, and about 6 s on a first visit; the largest
lists took 10 s or more. Three things cost most of that time:

1. **The scripts arrive as a chain of 39 small files.** Every load asks
   the server again for each file (they are served no-cache). Each
   request takes about 270 ms from Israel to us-central1, and the imports
   nest about four levels deep. That adds 1.0 s to every load and 3.5 s
   to a first visit, before any data is asked for.
2. **A few lists were slow to make on the server.** Five lists took 2 to
   10 s each: podcast episodes, schema, people, chess games and YouTube
   videos. People and podcast episodes made more than 1,500 SQL
   statements a request, one or more for every row. The sidebar counts
   (`/api/stats`) take 2 s, though they do not hold up the first list.
3. **The scripts, the stylesheet and the pages were sent uncompressed.**
   That is 365 kB on a first visit, which gzip makes about a quarter of.
   The lists were already gzipped above 4 kB: the 36 MB of chess games is
   4.7 MB on the wire.

## Done: bulk loading and compression

Related rows load in one statement per kind of row: a person's names and
ids on other sites, an id's kind, a city's region, and the hearings of
podcast episodes. The Schema page reads the whole catalog at once and
counts every table's rows in one statement. Scripts, the stylesheet,
pages and SVGs are gzipped like the long lists (`bf7f1db`). Measured
again on the live database:

| List | Before | After | Statements before | Statements after |
| --- | --- | --- | --- | --- |
| `/api/podcast-episodes` | 9.9 s | 0.33 s | 1,870 | 6 |
| `/api/schema` | 9.0 s | 0.30 s | 797 | 12 |
| `/api/people` | 8.1 s | 0.67 s | 1,528 | 43 |
| `/api/concert-visits` | 1.4 s | 0.16 s | 263 | 17 |
| `/api/organizations` | 0.38 s | 0.19 s | 61 | 24 |
| `/api/film-watches` | 1.4 s | 1.2 s | 66 | 36 |
| All 47 lists | 43.8 s | 15.9 s | | |

`cards.js` now arrives as 10.8 kB instead of 39.9 kB, and a revalidation
still gets a 304. The slowest lists left are chess games (4.7 s), YouTube
videos (2.1 s) and the counts (1.9 s); their time goes into making large
answers, not into statements.

## Done: scripts kept a year, and preloaded

A page names its scripts and stylesheet at versioned addresses
(`/static/js/cards.js?v=<the first 12 hex digits of its SHA-256>`), which
are served `immutable` for a year: a deploy that changes a file changes
its address, and the page, asked for again every time, names the new one.
An import map sends the plain module names the scripts import each other
by to the versioned addresses, so the modules need no build step, and a
`modulepreload` link for every module has the browser fetch them all at
once instead of one level of imports at a time (`src/myworld/assets.py`).
With the cache filled, a load asks for the page and its data only; on a
first visit the four levels of imports become one round of parallel
requests.

Measured on the live site in Chrome (`f4b97c0`), against 4.3 s and 1.3 s
before:

| Load | Scripts ready (`DOMContentLoaded`) | Script requests |
| --- | --- | --- |
| First visit | 1.8 s | 33, in parallel, 136 kB gzipped |
| Cache filled | 0.28 s | none |

Bundling the modules into one file (esbuild) was left out: with every
module preloaded over HTTP/2 it would save one round trip on a first visit
and nothing on later ones, for a Node build step in the Docker image.

## How it is measured

- **In the browser:** Chrome loaded the live site once with an empty
  cache and once with a filled one; the figures are the browser's
  Navigation and Resource Timing entries. The browser was signed out, so
  it measured the page every visitor gets first, which loads the same
  scripts as the library page.
- **On the server:** `scripts/time_api.py` runs beside the live database
  in the ops job:

  ```sh
  scripts/cloud_run.sh scripts/time_api.py --email me@example.com --statements
  ```

  It asks for each of the 47 lists as that account through the app
  itself, with no network between, three times, and prints the median,
  the bytes sent (gzipped, as to a browser) and the SQL statements made.
  `--statements` also prints the statements each list repeats most: the
  rows it loads one at a time.
- **The network:** a request from Israel to the site took about 270 ms
  (median time to first byte), even for a 1 kB file.
- **The setup:** Cloud Run with 1 CPU, one gunicorn worker with 8
  threads, scaling to zero (no minimum instances), and Cloud SQL
  `db-f1-micro`, all in us-central1.

## What the page does when it opens

Each step waits for the one before it, but the counts, which run beside
the list. The times are of before the changes above; some are measured,
some added up from measured parts.

1. **The page itself** (`/library`, 6 kB): 0.26 s with a filled cache,
   0.79 s on a first visit (connection setup included).
2. **The stylesheet and 39 scripts** (57 kB of CSS, 308 kB of
   JavaScript): `app.js` imports `main.js`, which imports about 30
   modules, which import more. The browser learns of each level only when
   the level above has arrived. With a filled cache every file is still
   asked again (39 answers of "not modified"), so this step ends at 1.3 s;
   on a first visit at 4.3 s.
3. **`/api/config`** (15 kB): the account, its settings and the kinds;
   34 ms on the server and about 270 ms on the network, ending at about
   1.6 s with a filled cache.
4. **The list of the view that opens** (`/api/concert-visits`,
   `/api/films`, ...): its server time, 270 ms, and its transfer. Films:
   1.15 s on the server, so the list showed at about 3.5 s.
5. **The sidebar counts** (`/api/stats`), beside step 4: 2 s on the
   server, 72 statements, appearing at about 3.9 s.

Nothing else is asked for until another view is opened, which costs its
own list, as in step 4.

## Server time of each list, before the changes

The twelve slowest of the 47 lists, median of three:

| List | Seconds | Statements | Size (not gzipped) |
| --- | --- | --- | --- |
| `/api/podcast-episodes` | 9.9 | 1,870 | 5.3 MB |
| `/api/schema` | 9.0 | 796 | 119 kB |
| `/api/people` | 8.1 | 1,528 | 738 kB |
| `/api/chess-games` | 4.2 | 3 | 36.3 MB |
| `/api/youtube-videos` | 2.3 | 5 | 11.5 MB |
| `/api/stats` | 2.1 | 72 | 5 kB |
| `/api/film-watches` | 1.4 | 66 | 4.4 MB |
| `/api/concert-visits` | 1.4 | 263 | 128 kB |
| `/api/films` | 1.1 | 24 | 2.2 MB |
| `/api/importers` | 0.5 | 24 | 10 kB |
| `/api/series` | 0.5 | 15 | 48 kB |
| `/api/organizations` | 0.4 | 61 | 121 kB |

- **Many statements.** A list that loads related rows one at a time pays
  1 to 5 ms for each, so a thousand statements cost seconds (fixed for
  the four lists above).
- **Big answers.** Chess games make 3 statements but return 36 MB, every
  game's whole move text. YouTube videos, podcast episodes, film watches
  and films are large for the same reason: the whole list goes to the
  browser, which sorts and filters it there. The server's time on these
  is mostly turning rows into JSON.
- **Cold starts.** The service scales to zero, so the first request after
  a pause also waits for a container to start. Not measured.

## What else could make it faster

| Option | What it fixes | Estimated gain | Cost and risk |
| --- | --- | --- | --- |
| Send less per list: leave out heavy fields (a game's move text, long descriptions) and fetch them when a card opens | Chess, YouTube, podcast episodes, film watches | Chess 4.7 MB gzipped to well under 1 MB | Medium: the dialogs fetch the full row |
| Page on the server (send 100 rows, sort and filter in SQL) | Lists that keep growing | Large for the biggest lists | Large: sorting, filters, search and counts move to the server |
| Make the counts in one statement, or keep them as rows change | 2 s for `/api/stats` | Counts appear about 2 s sooner | Small for one statement |
| Keep one instance warm (`--min-instances 1`) | Cold starts after a pause | A container's start, on the first visit after a pause | Costs money every month |
| A larger Cloud SQL tier than `db-f1-micro` | A shared, throttled database CPU | Unknown; measure again first | Costs money every month |

Suggested next: trimming the heavy lists. Server-side paging and paid
capacity can wait until those are measured again with
`scripts/time_api.py`.
