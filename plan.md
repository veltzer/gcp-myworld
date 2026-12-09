# Importing the old MySQL database

A plan for bringing everything in the old local MySQL database `myworld`
(MySQL 8.4, 47 tables, last written in May 2019) into My World, in stages,
without losing any of it. Stages 0 to 16 are done: every row of the old
database is in My World, as it was, every one of them is in a table of
ours, and so is every value of every one of them (scripts/audit_mysql.py
compares them all with MySQL), what they became reconciles with the old
database, and what the old database never had
(posters, years, photos) is filled in where it could be found. Only stage
17, retiring the source, is left, on the user's word.

## What "nothing lost" means

Four rules hold through every stage:

1. **Every row lands first, as it is.** Stage 2 copies every row of every
   table into My World unchanged (`legacy_rows`), before anything is
   interpreted. From then on the old data is in My World whatever happens
   to the later stages, and those stages no longer need MySQL.
2. **Every row goes into a table of ours.** Each landed row ends in one
   of two states: *imported* (it points at the row it became) or *merged*
   (it points at the row it was folded into, e.g. an organization already
   there). Where My World has no table for a kind of data, one is made
   for it. No row is left only as landed: the plan is finished when every
   row is imported or merged.
3. **Every column is accounted for.** The ledger below names where each
   column goes. A column with no place of its own stays readable in the
   landed row; it is never dropped.
4. **Nothing existing is overwritten.** The importers follow the rules of
   `doc/imports.md`: they add what is missing, fill what is empty, keep
   every id, never change what was typed in the UI, and may be run again.

The MySQL database itself is not touched by this plan: no stage writes to
it or drops it.

## What is in the old database

Exact row counts on 2026-12-07:

| Area | Tables | Rows |
| --- | --- | --- |
| Works | `TbWkWork` | 5,456 |
| Other titles | `TbWkWorkAlias` | 4,637 |
| Chapters (file paths) | `TbWkWorkChapter` | 39,166 (5,302 distinct) |
| Ids on other sites | `TbWkWorkExternal` | 5,472 |
| Credits | `TbWkWorkContrib` | 1,981 |
| How a work is known | `TbWkWorkAuthorization` | 2,214 |
| Viewings | `TbWkWorkView` | 6,697 |
| Who viewed | `TbWkWorkViewPerson` | 7,015 |
| Reviews | `TbWkWorkReview` | 3,382 |
| People | `TbIdPerson` | 996 |
| People's ids on other sites | `TbIdPersonExternal` | 1,046 |
| Group members | `TbIdGrpPerson` (one group, `TbIdGrp`) | 35 |
| Organizations | `TbOrganization` | 111 |
| Logos | `TbImage` (three blobs each) | 104 |
| Activity log | `TbTdDone` | 4,890 |
| Activities | `TbTdActivity` | 104 |
| Music played | `TbMsHearing` | 1,495 |
| Graph samples | `TbGraphData` (one graph, `TbGraph`) | 1,223 |
| Colours | `TbRsColor` | 753 |
| Languages | `TbLanguage` | 486 |
| Courses taught | `TbBsCourses` | 156 |
| Site kinds | `TbExternalType` | 94 |
| Locations | `TbLocation` | 63 |
| Devices | `TbDevice` | 36 |
| Small lookups | `TbWkWorkType` 17, `TbWkWorkContribType` 16, `TbAuthorization` 15, `TbGenre` 19, `TbMedia` 11, `TbRating` 10, `TbIdHonorific` 7, `TbClCalendar` 7, `TbBackup` 27, `TbTgTagGrp` 1 | 130 |
| Empty | `TbClEvent`, `TbClEventPeriod`, `TbMsLilypond`, `TbRsConfig`, `TbRsTag`, `TbRsText`, `TbTgTag`, `TbTgTagGrpMembers`, `TbTgTagRelation`, `TbWgWord`, `TbWgWordGroup` | 0 |

Works by type: 4,722 video movies, 535 video clips, 108 audio courses,
47 audio books, 15 text books, 13 video courses, 10 text articles,
3 audio lectures, 2 audio shows, 1 audio essay.

## What My World already has

Compared on the same day, read only:

| Old data | Already in My World |
| --- | --- |
| 4,722 films (by IMDb id) | 27 |
| 481 YouTube videos (by video id) | 66 |
| 91 Great Courses ids | 1 (no course name matches exactly) |
| 47 audio books (by name) | 8 |
| 25 books and articles (by title) | 0 |
| 111 organizations (by name) | 108 |
| 989 distinct people's names | 43 |
| 36 devices (by name) | 3 |
| 63 locations (by name) | 2 |

So most of the old database is new to My World, and where the two overlap
the old rows must be matched to the existing ones, never added twice.

## What the old data needs that My World lacks

These are the new tables and columns the stages add. Each is an added
migration, run before its deploy (`doc/deploy.md`).

| New | For |
| --- | --- |
| `legacy_rows` | every old row as landed, and what it became |
| `locations` | the 63 locations (name, slug, remark, video flag), which My World keeps only as text on each watch |
| `external_kinds`, `external_ids` | the 94 kinds of id on other sites, with their URL templates, and the 6,518 ids of works and people |
| `credit_roles`, `credits` | the 16 roles and the 1,981 credits (a person or an organization, on a work) |
| `evidence_kinds`, `evidence` | the 15 ways a work is known (seen in a cinema, owned on VHS, checked on IMDb) and the 2,214 marks |
| `film_titles` | the 4,637 other titles of films |
| `media_files` | the chapters: 5,302 file paths, in order, of 173 works |
| a home for the 74 works left for the end | video clips that are not on YouTube, video courses, audio lectures, shows and an essay: which tables they go to is decided in stage 14 |
| `activities`, `activity_log` | the 104 activities and the 4,890 things done |
| `music_plays` | the 1,495 tracks played |
| `taught_courses` | the 156 courses taught, by category |
| `graphs`, `graph_points` | the one graph and its 1,223 samples |
| `colors` | the 753 named colours |
| `genres`, `media_kinds`, `work_kinds` | the 19 genres, the 11 media a copy can be on and the 17 kinds of work |
| `calendars`, `backups` | the 7 calendar names and the 27 backup dates |
| columns on `languages` | the two three-letter codes of ISO 639-2, so that all 486 languages are rows of it |
| columns on `films` | length |
| columns on `film_watches` | the language it was watched in, a remark, when the review was written, how many tickets |
| columns on `devices` | slug and the four flags (video, audio, text, browser) |
| columns on `people` | ordinal ("the 2nd") |
| columns on `audio_courses` | length, size, parts |

## Stages

Each stage that changes code ends the usual way: tests, the cold build,
commit, push, migrate, deploy, check `/app/version`, then a dry run of its
import against production, then the import, then the stage's own check.
Each stage is one or a few commits and leaves production consistent, so the
work can stop between any two.

### Stage 0: freeze and archive

- Dump the whole database, schema and data, with `mysqldump
  --single-transaction --hex-blob`, and record its SHA-256 and the row
  count of every table.
- Keep the dump out of git altogether: it is committed to no repository,
  public or private. It lives in the project's private bucket.
- Restore the dump into a scratch MySQL schema and compare the counts, to
  know the archive is whole.
- Check done: the dump restores, and its counts equal the live counts.

**Done on 2026-12-07.**

- The dump is `myworld.sql.gz` in
  `gs://veltzer-myworld-id-archive/mysql-myworld/2026-12-07/`, with a
  `MANIFEST.txt` beside it: how it was made, its hashes, and the row count
  and `CHECKSUM TABLE` of every table.
- SHA-256 of `myworld.sql`, uncompressed (27,113,853 bytes):
  `4049eac3d269d0f23732c52ba91f2a0631587509480cf20b8a49d9f8718e97f0`.
  Of `myworld.sql.gz` (9,330,134 bytes):
  `28d4eed0ada08eb1e2b7a06904ee69400be4d8102e8b2040322c1705e44568b3`.
  Both were computed again from the bucket's copy and agree.
- 47 tables, 87,744 rows; all InnoDB, with no views, routines, triggers
  or events.
- It was restored into a scratch schema (dropped afterwards): the row
  count and the `CHECKSUM TABLE` of all 47 tables equal the live ones.
- The project had no private bucket: the images' bucket gives an object
  to anyone who has its name. The archive has a bucket of its own
  (`gcp_archive_bucket` in `.gcp.conf`, made by
  `scripts/archive_bucket_setup.sh`), which nothing can be made public
  in, which keeps older versions, and which the app has no right on.
- The dump has no `CREATE DATABASE` or `USE`, so it restores into
  whichever schema is named: `gunzip -c myworld.sql.gz | mysql <schema>`.

### Stage 1: the importer's frame

- `scripts/import_mysql.py`: reads MySQL (the local socket, no password),
  writes to `DATABASE_URL`, so it runs locally and through
  `scripts/with_cloud_db.sh`. Flags: `--email`, `--dry-run`, and one flag
  per stage. A MIT-licensed driver (`pymysql`) joins the dev dependency
  group.
- The `legacy_rows` table and its migration: source table, source id, the
  row as JSON, state (landed, imported, merged, kept), and the table and id
  it became. Unique by source table and id, so landing twice adds nothing.
- `scripts/check_mysql_import.py`: prints, per source table, how many rows
  MySQL has, how many are landed, and how many are in each state. It exits
  non-zero while any row is missing or has no state.
- Tests with a small MySQL-shaped fixture, as `tests/world_test.py` does
  for the YAML importers.
- Check done: an empty run works, locally and as a dry run on production.

**Done on 2026-12-07.**

- `legacy_rows` (migration 0045, an add): the account it is of, the
  source table, the id there, the row as JSON, the state, and the table
  and id it became. A row is there once per account by table and id.
  Every table of the old database has an integer `id` as its primary
  key, so the source id is an integer.
- `scripts/legacy.py` is what the two scripts share: the old database as
  a source (its tables, the ids of a table's rows), read through
  `pymysql`, and the tally of each table. The tests give it a source
  that is not MySQL.
- `scripts/import_mysql.py --email ...` with no stage flag says what the
  old database has and what is here, and changes nothing. A stage is a
  flag, a line of help and a function; there is none yet, stage 2 adds
  the first. `--dry-run` does the stages and rolls them back.
- `scripts/check_mysql_import.py --email ...` prints, per table, the
  rows of the source, those here in each state, those missing, and those
  here that the source does not have (unknown), and ends with 1 until
  nothing is missing, merely landed or unknown.
- `tests/legacy_test.py`.

### Stage 2: land every row

- Copy all 47 tables into `legacy_rows`, every column, values unchanged
  (dates as the text MySQL prints, NULL as null). The eleven empty tables
  are recorded as empty.
- Blobs are the exception in form, not in content: each of the 312 image
  blobs goes to the image bucket under its hash (as every image does), and
  the landed row holds the hash, size and type in place of the bytes.
- An admin-only read-only page (or `/api/admin/legacy`) lists the landed
  rows by table, so they can be seen before they have pages.
- Check done: `check_mysql_import.py` shows 100% landed for every table,
  and a hash of each table's rows computed from MySQL equals the one
  computed from `legacy_rows`.

**Done on 2026-12-08.**

- `scripts/import_mysql.py --land` landed production: 47 tables
  recorded, 87,744 rows landed, 312 images kept. A second run added
  nothing.
- A value lands as MySQL has it: a number as a number, a text as it is,
  NULL as null, and a date, a time or a decimal as the text MySQL prints
  (so a date of zeros and the digits of a decimal are kept).
- `legacy_tables` (migration 0046, an add) records each table: what
  `SHOW CREATE TABLE` said of it and how many rows it had. The eleven
  empty tables are there with 0 rows.
- The 312 blobs are 311 distinct images (two logos have the same small
  rendition). Each is in the images' bucket under its hash, and each
  blob has an `images` row of its own, called
  `mysql-<table>-<id>-<column>`: `scripts/sweep_images.py` deletes bytes
  that no row names, so the row is what keeps them.
- `scripts/check_mysql_import.py` gained two columns: whether the table
  is recorded, and whether its rows here are the rows there (a hash of
  each side). With `--safe` it ends with 0 when all of the old database
  is here as it is there; on production it does, for all 47 tables.
  Without it, it still ends with 1: every row is merely landed.
- Checked twice more, apart from the importer's own reading: every one
  of the 473,474 values that landed is, as text, what MySQL prints for
  it with no reading by the driver at all (on a local landing); and the
  bytes of the 311 objects in the bucket have the hashes MySQL itself
  computes for the blobs.
- `GET /api/admin/legacy` and `GET /api/admin/legacy/<table>?page=N`
  show an admin their own old tables and landed rows. There is no page
  in the app for them yet: only the API.

After this stage the data is safe in My World. Everything below turns
landed rows into rows of real tables.

### Stage 3: reference lists

- **Languages** (`TbLanguage`, 486): every one is a row of `languages`.
  A language is known by its two-letter code where it has one, as ours
  are, and else by the three-letter code of its own name (what a language
  tag says); `languages` also keeps both three-letter codes of ISO 639-2.
  The 12 that were languages of ours are *merged* into them, the other
  474 *imported*.
- **Site kinds** (`TbExternalType`, 94): into the shared `external_kinds`
  (name, label, URL template, remark). All 94 are in use.
- **Roles** (`TbWkWorkContribType`, 16): into the shared `credit_roles`.
- **Ways of knowing** (`TbAuthorization`, 15): into `evidence_kinds`.
- **Honorifics** (`TbIdHonorific`, 7): no table; each becomes the text of
  `people.honorific` in stage 5, and the rows are *merged* into that
  column.
- **Ratings** (`TbRating`, 10 rows, 1 to 10): *merged* into the integer
  rating My World already keeps in the same range.
- **Work types** (`TbWkWorkType`, 17): into the shared `work_kinds`, each
  with what it is (seen, heard, live, read, studied). Which table the
  works of a type go to is said by the stages below.
- **Genres** (`TbGenre`, 19) and **media** (`TbMedia`, 11): into the
  shared `genres` and `media_kinds`. Nothing in the old database points
  at them, so no row of ours does yet.

**Done on 2026-12-08.**

- Migration 0048 (an add) made `external_kinds`, `credit_roles` and
  `evidence_kinds`, shared by every account, and gave `legacy_rows` a
  `target_key`: what a row became where a number cannot say it (a
  language's code, the rating a row of ratings is).
- `scripts/import_mysql.py --reference` works from the landed rows, not
  from MySQL, and only on rows still merely landed, so it runs again and
  changes nothing. A row of a shared list that is there already keeps its
  id and what it says. Only an admin runs it.
- What became of the rows: 94 site kinds, 16 credit roles and 15 ways of
  knowing imported; 12 languages and 10 ratings merged; 474 languages, 19
  genres and 11 media kept as landed.
- Kinds of work: 5 merged into the table their works go to (video movie,
  audio course, audio book, text book, text article); 7 that no work is
  of kept as landed; 5 wait, landed, with their works for stage 14 (video
  clip, video course, audio lecture, audio show, audio essay). The 7
  honorifics wait, landed, for stage 5.
- Site kinds, Credit roles and Ways of knowing are pages under "Shared by
  everyone".

**Done again on 2026-12-08, by the rule that every row goes into a table
of ours** (see *Decided*).

- Migration 0049 (an add) made `genres`, `media_kinds` and `work_kinds`,
  and gave `languages` the two three-letter codes.
- `--reference` also takes the rows an earlier run kept as landed or
  merged into no table, and gives each its row: 19 genres, 11 media and
  all 17 kinds of work imported; 474 languages imported and the 12 that
  were here given their three-letter codes. No row is kept as landed.
- A language added has no script said: the Languages page says it, and
  the `language-scripts` and `language-native-names` checks ask for it.
- Genres, Media and Kinds of work are pages under "Shared by everyone".
  With 486 languages, every language choice in a dialog is a picker that
  shows the few matching what is typed.

### Stage 4: organizations and logos

- Match the 111 organizations to the 132 in My World by name and by the
  old id and slug that `organizations.details` already holds (121 have
  one). 108 match by name; the other three look like certifications and
  one university, to be matched by hand before the run.
- Fill only what is empty: website, remark, `from_date`. The three flags
  (taught at, consulted for, certified by) become the user's relation
  types, added where missing.
- Logos (`TbImage`, 104 rows): our logos are SVG and the old ones are
  bitmaps. An organization that has a logo keeps it, and the old one is
  *merged* into it. Where there is none, the old original is traced into
  an SVG by the convention of `doc/logos.md` and becomes the logo. The
  originals and the small and large renditions made from them stay in the
  bucket and in the landed row (see *Open questions*).
- Check done: 111 rows in a state, and no existing organization changed
  except in empty fields (the dry run lists every field it would fill).

**Done on 2026-12-08.**

- `scripts/import_mysql.py --organizations` works from the landed rows.
  An old organization is found by the old id our row keeps in `details`,
  then by its slug, then by its name; one that is none of ours stops the
  stage. 109 were merged into organizations, and two that are
  certifications (ids 100 and 105) into the certifications they are.
- No field was filled: every organization had its website, remark, old
  address and date already (the blog's import brought them). An
  organization that says what it was to the user keeps that: Hinbit,
  Interbit, Ness and John Bryce are a "Training provider" where the old
  flags say taught at or certified by, and Regard keeps its longer
  remark. The run says each such difference.
- Logos: the 104 old ones are bitmaps, and ours are SVG. Each was merged
  into the logo its organization has. An organization with no logo would
  have its old one wait, landed, to be traced into an SVG by the
  convention of `doc/logos.md`; there is none (decided on 2026-12-08:
  trace only where an organization has no logo).

### Stage 5: people

- The 996 people, in name parts as My World has them: honorific, first
  name, surname, other name as the middle name, remark as the
  description, and the new `ordinal`.
- Matching: 43 names are already there, and names are not unique in
  either database. The importer matches only an exact, unambiguous name;
  the dry run prints the ambiguous ones, and a small hand-written file
  (old id to My World id, or "new") settles them.
- Person 1 is the account's own person (`is_self`), never a new row.
- The one group ("friends", 35 members) becomes a profession-like person
  type, "Friend", on those people.
- Their 1,046 ids on other sites go to `external_ids` with the date each
  was checked.
- Types from what they did are added in stage 7 and later (Film Director,
  Lecturer, Author, Narrator).
- Check done: 996 + 1,046 + 35 + 1 rows in a state.

**Done on 2026-12-08.**

- `scripts/import_mysql.py --people` works from the landed rows
  (migration 0050: `people.ordinal`, `external_ids`). 955 people were
  added and 41 merged into people already there, who got only what they
  lacked (an honorific for five lecturers, which Michal one is).
- Matching: the first is the account's own person. A person is one of
  ours when exactly one here has their whole name and no other old person
  does, and new when no one here has it; the rest are settled by hand in
  `scripts/legacy.py` (`PEOPLE_BY_HAND`, `NEW_PEOPLE_BY_HAND`): Daniel
  Dennet, William R. Cook and Richard Phillips Feynman are ours with the
  middle name written otherwise, the Michal who is Orit's friend is our
  Michal, and the director Robert Stevenson, the other Michal and the one
  with no name are new. An unsettled name stops the stage.
- A new person's name is in its parts as ours are: a surname of two words
  is hyphenated ("De-Palma", "von-Trier").
- The group of friends is not a person type: friendship here is a
  relation to the account's own person ("Friend of"), as the friends
  already there are recorded. 27 were added, 7 were there, and the
  account's own membership is merged into its person.
- The 1,046 ids on other sites are rows of `external_ids`, each of its
  kind with when it was checked. A person's card links to their IMDb,
  Wikipedia and Great Courses pages; the dialog does not edit ids yet.
- The 7 honorifics are merged into `people.honorific`, the text they are
  written in.

### Stage 6: locations and devices

- `locations` table, with a page in every layout, filled from the 63 old
  locations and from the texts My World already has in `watched_at` and
  `listened_at`. Each watch table gains `location_id` beside its text; the
  text columns are dropped in a later migration, after the deploy that
  stops reading them.
- Devices: the 36 old ones, matched by name to the 15 there (3 match),
  with their slug, description and four flags.
- Check done: 63 + 36 rows in a state; every existing watch that had a
  location text now points at a location of the same name.

**Done on 2026-12-08.**

- `locations` is the account's own list, kept as devices are, with a page
  in every layout and checks of its own. Migration 0051 made every text
  in `listened_at` and `watched_at` a location and pointed its row at it
  (`location_id`); 0052, after the deploy, dropped the texts. A dialog
  picks the location from the list.
- `scripts/import_mysql.py --locations` works from the landed rows. Of
  the 63 old locations 3 are ours (Car, Home, and Night walk, which is
  our Night Walks, by hand) and 60 were added, with their slug, remark
  and whether films are watched there. Of the 36 old devices 3 are ours
  (Device at location, Laptop, YES) and 33 were added, with their slug,
  description and what they play.
- Two more are ours by the user's word (2026-12-08): the old "Parents
  home" is our "Mothers house" and the old "Doron Veltzers apartment" our
  "Brothers house". They had been added as new; the stage joins such a
  location into ours, so 58 were added and 5 merged in the end.

### Stage 7: films

The largest stage: 4,722 films with 5,950 viewings.

- **Films**: shared `films` rows by IMDb id (`tt` and the seven digits
  the old database holds); the 27 already there are matched, not added.
  Name and length from the old row. Year, poster and genres are not in
  the old data; the existing film enrichment and the Checks page cover
  them afterwards.
- **Other titles** (4,637) into `film_titles`.
- **Directors** (1,625 credits): each a `credits` row to the person, who
  gains the type "Film Director"; the film's `directors` text is filled
  from them where empty.
- **How it is known** (2,214) into `evidence`.
- **Viewings** into `film_watches`: device, location, the language, the
  remark, and the people other than the user as companions (286 viewings
  have more than one viewer).
- **Dates**: the old times are local Israel time (its "unknown" is the
  epoch at 02:00). They are stored in UTC with `Asia/Jerusalem` as the
  time zone. 2,203 viewings have no end date and 12 have the epoch: those
  watches have no date. The one viewing with a start date keeps it in its
  remark.
- **Reviews** (3,382, kept per work, not per viewing): a film with one
  viewing and one review, the common case, gets the rating and review on
  that watch, with the review's own date in the new column. Where the
  counts differ (70 works have several reviews; 2,156 have none), reviews
  are paired with viewings in date order, and a review left over becomes
  a watch of its own with no date. The dry run lists every such film.
- **Tickets** (92 films, 1 to 5) into the new column on the watch.
- One viewing does not include the user at all; the dry run names it, to
  be settled by hand.
- Run it in batches (by old id range), each a transaction, so a failure
  loses nothing and a rerun continues.
- Check done: every film, alias, credit, mark, viewing, viewer and review
  of a film is in a state; the number of watches equals viewings plus
  left-over reviews.

**Done on 2026-12-08.**

- `scripts/import_mysql.py --films` works from the landed rows, in bulk:
  the whole stage is one transaction of a few minutes, so the batches by
  id range were not needed.
- Films: 4,695 added and 27 matched by IMDb id, each with
  how long it runs (`films.minutes`); the 4,722 rows that held the IMDb
  ids are merged into them. The three dates the old database kept of
  when it last refreshed a film from IMDb are not brought: they describe
  the old database's own bookkeeping, and stay in the landed row.
- 4,637 other titles in `film_titles`; the old database did not say
  their language.
- 1,625 credits in `credits` (migration 0053), 808 people made "Film
  Director" by profession, and a film that said nothing of who directed
  it says their names.
- 2,214 rows of `evidence`: how it is known a film was seen.
- 5,950 watches: time in UTC with `Asia/Jerusalem`, none for the 2,203
  with no end time and the 12 at the epoch; location, device, language
  (98) and remark (14) as the old row had them; the old "Unknown" device
  and location are rows of ours and are pointed to as such. 314
  companions. No film viewing has a start time.
- The viewing with no viewer at all (2955, Stigmata) is taken to be the
  user's.
- Reviews (2,735 are of films): each is the rating and review of the
  latest watch of its film not after it (a review is written after
  watching), else of a watch with no date, else of the earliest left.
  Every review found a watch: none became a watch of its own.
- The 27 films already there keep their name, kind and directors
  ("TURN" there is "Turn: Washington's Spies" here; seven of them are
  series here). Their existing watches are later viewings with ratings
  of their own, so the old viewings are watches beside them.
- Tickets (92 films) are on the film's first watch: one with no date
  before any that has one, the undated viewings being the early ones.

### Stage 8: YouTube video clips

- The 480 clips with a YouTube id into `youtube_videos` (those already
  there are filled, not added), with their 492 viewings, ratings and
  reviews.
- The 55 clips with no YouTube id and the 13 video courses are left for
  stage 14.
- Check done: 480 clips and their 492 viewings in a state.

**Done on 2026-12-08.**

- `scripts/import_mysql.py --youtube`, run in the ops job from the landed
  rows (migration 0054 first).
- A video watched again is another row of `youtube_videos` (ten old clips
  were watched more than once, one of them four times): the unique
  constraint on the video became an index, and a second row is refused
  only for the same video on the same day.
- Each of the 492 viewings is the video of that day here, which gets what
  it lacks (66), or a new row (426), with its device, location, language
  (7) and remark (1); length in seconds into `duration` where empty. The
  size is not brought, as for films.
- 5 companions in the new `youtube_video_companions`, shown on the card
  and in the person's connections.
- 427 reviews, each the rating and review of the viewing it was written
  after, with when it was written (`reviewed_utcz`); none was left over.
- A second run changes nothing.

### Stage 9: audio courses

- The 108 audio courses into `audio_courses`, matched to the 52 there by
  Great Courses id, then by a hand-checked name list (no name matches
  exactly today, so this needs eyes).
- Lecturers (credits) into the course's lecturers, creating no second
  person for one who is there; the producing organization as a credit.
- Length, size and parts into the new columns; the chapter file paths
  into `media_files`.
- A course heard twice has two viewings: the second becomes a second row,
  as My World already allows.
- Check done: 108 works and their viewings, credits, ids and chapters in
  a state.

**Done on 2026-12-08.**

- `scripts/import_mysql.py --courses`, run in the ops job.
- One course was here by its Great Courses id (How to Listen to and
  Understand Great Music; the old name adds "3rd Edition"); its hearing
  was on another day than the one here, so it became a second row. The
  dry run named the closest name here for each of the other 107: none is
  the same course (the 52 here were heard after the old database ends),
  so no hand list was needed and 107 courses were added.
- Length (minutes), size, parts and language in the new columns.
- 80 Great Courses ids into `great_courses_id`; the 29 other ids
  (Amazon, Goodreads, pages) into `external_ids.audio_course_id`.
- 109 lecturers into the course's lecturers (108 added); the producer
  (TTC 105, Pimsleur 1) and the one school as organization credits
  (`credits.organization_id`).
- The 23,769 chapter rows are 3,467 files in `media_files`, each part
  and path once; the 20,302 repeats merged into them.
- 108 hearings as the course's date, device, location and language; 108
  reviews as its rating, review and `reviewed_utcz`.
- A second run changes nothing.

### Stage 10: audio books and the other audio

- The 47 audio books into the shared `audio_books`, each with an MP3
  version (minutes, parts), the user's rating and review, and a listen.
  8 match by name.
- A version can be listened to once per account today. A book with
  several viewings needs that rule relaxed (a listen per time), which is
  its own small migration; decide before the run.
- Authors and narrators (72 credits) into the book's texts and into
  `credits`.
- The 3 audio lectures, 2 audio shows and 1 audio essay are left for
  stage 14.
- Chapters into `media_files`. The 39,166 chapter rows are 5,302 distinct
  ones repeated; each distinct one is imported, and its repeats are
  *merged* into it.
- Check done: the audio books, and all of `TbWkWorkChapter`, in a state.

**Done on 2026-12-08.**

- `scripts/import_mysql.py --books`, run in the ops job (migration 0055
  first).
- Each of the 47 was heard once, so the rule of one listen per version
  held and was not relaxed; the stage stops on a version heard here on
  another day, and none was.
- 11 books were here (by Goodreads id or title; the dry run named each,
  and each is the same book by the same author), 36 were added, shared.
  Each got an MP3 version (47): length, size, parts, language, narrators.
- 72 credits: author, translator and publisher of the book
  (`credits.audio_book_id`), narrator and producer of the version
  (`credits.audio_book_version_id`); the authors' names fill the book's
  authors where it had none.
- 10 ids merged (Goodreads ids into `goodreads_id`, Audible ids into the
  ASIN of the book's Audible version); 41 other ids into
  `external_ids.audio_book_id`.
- The 11,504 chapter rows are 1,370 files of the versions in
  `media_files`, the 10,134 repeats merged into them. The 3,893 chapter
  rows of the works of stage 14 wait with them.
- 47 listens, finished on the old day, with where, on what, the language
  and when started; 47 reviews as the rating and review of the user's
  book (`audio_books_heard`) with `reviewed_utcz`; none differed from one
  here.
- A second run changes nothing.

### Stage 11: books and articles

- The 15 text books and 10 articles into the library (`library_works`,
  `library_entries`), articles as a kind of their own.
- Each viewing becomes a reading (`library_reads`: day, language, rating,
  review); authors (22 credits) become the entry's authors.
- ISBN and Goodreads ids fill the columns the library has; the rest go to
  `external_ids`.
- Check done: the books and articles, and every alias, external id,
  credit, mark, viewing, viewer and review of theirs, in a state.

**Done on 2026-12-08.**

- `scripts/import_mysql.py --library`, run in the ops job (migration 0056
  first).
- Articles are a kind of the library of their own: an Articles page, in
  every layout, with its checks (`article-links`, `article-ratings`,
  `article-duplicates`).
- One book was in the library (The Cathedral and the Bazaar, here with its
  subtitle; a title is matched with and without its subtitle); 24 works
  were added (14 books, 10 articles). The dry run named the closest title
  here of each new one, and none is the same work.
- A new work's title is in the language its letters are; the old work's
  language is its original language, and the viewing's the language of
  the reading (Thinking Strategically: English, read in Hebrew).
- 22 authors into the entries' authors (21 added), each a Book Author.
- 15 ids merged into the work: ISBNs into `isbn`, an article's address
  into the new `library_works.url`, a Simania page into `simania_id`; 21
  others (Amazon, Wikipedia, pages) into `external_ids.library_work_id`.
- 25 readings, each done on its day, in its language, with where and on
  what it was read (the new `library_reads.location_id`, `device_id`);
  the book dialog edits them. 25 reviews as the rating and review of the
  reading; the review's date is the viewing's in every one, so it says
  nothing the reading's day does not.
- A second run changes nothing.

### Stage 12: the activity log

- `activities` (104) and `activity_log` (4,890: when, which activity,
  where, a remark), with a page in every layout, sorting, filters, a
  dialog, a Stats tile and checks.
- Dates as in stage 7; every entry is the user's own.

**Done on 2026-12-08.**

- `scripts/import_mysql.py --activities`, run in the ops job (migration
  0057 first, which makes both tables).
- Two pages: Activities (under Your types: each with how many times it
  was done and when last; one that was done is not deleted) and Activity
  log (under Yours: when, where, a remark; sorted by when, activity or
  place, filtered by activity and place), each in every layout with its
  dialog, a Stats tile, in views, and checks (`activity-log-dates`,
  `activity-log-places`, `activities-done`).
- 104 activities added (none was here); 4,890 things done added, each
  when it ended in Israel, where and its remark (319 have one). 55 say no
  time, as the old log did: the Checks page lists them. No entry has a
  start time, and every one is the user's (`personId`), so neither needs
  a column.
- A second run changes nothing.

### Stage 13: the smaller sets

One page each, the same way:

- `music_plays` (1,495: title, track, artist, album, year, genre,
  comment, file, when).
- `taught_courses` (156, by category).
- `graphs` and `graph_points` (1,223 samples of one graph).
- `colors` (753 named colours).
- The 7 calendar names and the 27 backup dates: a table each
  (`calendars`, `backups`), as every row goes into a table of ours.

**Done on 2026-12-08.**

- `scripts/import_mysql.py --smaller`, run in the ops job (migration 0058
  first, which makes the tables).
- Six pages: Music played, Courses taught, Graphs and Backups under
  Yours, Colors and Calendars under Your types; each in every layout with
  its dialog, a Stats tile, in views, and checks. A graph's card draws its
  line; a color's shows it.
- 1,495 tracks played (each when, its tags and its file), 156 courses
  taught, the graph `openbook_progress` with its 1,223 points, 753 colors,
  7 calendars and 27 backups: all added, none was here.
- The Checks page lists what the old data lacks or has twice: 326 tracks
  with no title (the card names them by their file) and 320 with no
  genre; 95 colors that are another under a name written two ways (the
  X11 list has "ghost white" and `GhostWhite`); 3 backups recorded twice
  in the same minute.
- A second run changes nothing.

### Stage 14: the works left for the end

The user decided on 2026-12-07 to deal with these last. They are 74
works that fit no table My World has, landed since stage 2 and waiting:

| Kind | Works | Viewings | What they are |
| --- | --- | --- | --- |
| Video clips with no YouTube id | 55 | 56 | 31 TED talks, 18 Google Video links (dead since 2012), 5 Linux conference talks from free-electrons.com, 1 BBC programme |
| Video courses | 13 | 13 | 12 Great Courses titles (11 by Great Courses id, 1 by Amazon id) and 1 YouTube playlist; 38 credits |
| Audio lectures | 3 | 3 | 5 credits |
| Audio shows | 2 | 2 | one has a YouTube video id; 2 credits |
| Audio essay | 1 | 1 | 1 credit |

Where they go is decided when this stage is reached. The choices seen so
far:

- one new table, `recordings`, holding every kind, with a page;
- or homes that are mostly there: the Great Courses video courses beside
  the audio courses, marked as video; the show and the playlist that are
  on YouTube in the YouTube tables; and a table of talks for the rest.

Check done: `TbWkWork` is 100% in a state, and with it every alias,
external id, credit, mark, viewing, viewer and review.

**Done on 2026-12-08**, the second way (the user left the choice to
Claude): every kind went to a home that was there or nearly so.

- `scripts/import_mysql.py --last`, run in the ops job (migration 0059
  first, which adds `audio_courses.video` and the `talks` table, and a
  `talk_id` to credits, external ids and media files).
- The 13 video courses are audio courses marked video, brought by the
  code of stage 9: 11 Great Courses ids merged into them, 2 other ids (an
  Amazon id, the YouTube playlist), 25 lecturers, 13 makers, 432 files
  (3,131 repeats merged), 13 viewings and 13 reviews. The Audio courses
  page says which are video and filters by it.
- The other 61 works are talks, a Talks page of their own (under Yours):
  55 video talks, 3 audio lectures, 2 audio shows and 1 audio essay. Each
  has its 61 ids on other sites (its page in the card's corner), 8
  credits, 33 files (297 repeats merged), its viewings (1 talk was watched
  twice: 2 rows) and 27 reviews. A person's connections show the talks
  they gave. The show with a YouTube id is a talk too, keeping its files;
  the id is one of its ids.
- The Checks page lists 56 talks that credit no one: most old ones say
  who gave them only in their name.
- A second run changes nothing. Of the old database, only the one tag
  group (`TbTgTagGrp`) is still merely landed.

### Stage 15: reconcile

- `check_mysql_import.py` must show every row of every table in a state,
  and exit zero.
- Totals that must agree between MySQL and My World: works per type,
  viewings per type, sum of ratings, number of non-empty reviews, credits
  per role, ids per site kind, viewings per viewer, activity entries per
  activity.
- Spot checks in the UI: ten films, five courses, five books, picked at
  random, compared field by field with MySQL.
- A second full run must add nothing and change nothing.

**Done on 2026-12-08.**

- The one tag group (`TbTgTagGrp`) is kept as it landed, for good:
  `TbTgTag`, `TbTgTagGrpMembers` and `TbTgTagRelation` are empty, so it
  names nothing; the 56 works that point to it keep that in their landed
  rows (`import_mysql.py --last` keeps it, and stops if a tag ever
  appears).
- `scripts/check_mysql_import.py`, against MySQL itself through the
  proxy: every row of the 47 tables is here as it is there and accounted
  for (37,838 imported, 49,905 merged, 1 kept), and it exits 0.
- `scripts/reconcile_mysql.py`, also against MySQL itself:
  - every row of ours that an old row points at is here (by its id, a
    link table's key, a language's code, a person's title; the titles
    "Father" and "S.J." are on no one here, as no old person had them);
  - every total agrees: works and viewings per type (each viewing is a
    row of its own: 5,950 film watches, 548 clips and talks, ...), the sum
    of the ratings per type (16,236 for films), every written review here
    word for word (2,735 of films, 448 of clips, ...), credits per role
    and each in its role (1,825), ids per site (94 kinds, each as it was:
    4,722 IMDb ids, 481 YouTube ids, ...), viewings per viewer (6,696 the
    user's, 34 others'), and activity entries per activity (the 103
    activities that were done);
  - the spot checks (seed 15: ten films, five courses, five books and
    articles) agree field by field, 166 fields: name, language, each
    viewing's time or day, device and place, each review's rating and
    text, each id, each credit. They compare the database, which is what
    the pages show; nobody looked at the pages themselves.
- A second full run of every stage after landing adds nothing, and a
  third changes nothing: a hash of each of the 111 tables of the database
  is the same before it and after it.

**Every value, on 2026-12-09.** The user asked that every piece of
information of the old database be in the new one, not only every row.

- `scripts/audit_mysql.py` (`scripts/audit.py`) compares every value of
  every column that holds anything (144 columns, 293,665 values), row by
  row, with the row of ours it became; a column it has no rule for is an
  error. Run first, it found 16,439 values of 24 columns in no table of
  ours (only in `legacy_rows`): when each work was last refreshed from
  IMDb or its files (15,346), the seconds of a length (481; ours were whole
  minutes), the sizes of 467 clips, the tag group and its 56 works, when 25
  readings were finished and their reviews written, what the 7 honorifics
  mean, two films' parts, and where an old row had been merged into one of
  ours that said otherwise, the old value (18 work names, organizations'
  names, short names, dates, functions and logos, two people's middle names
  and remarks, two languages' names, a device's description).
- Migration 0060 and `import_mysql.py --every` gave each a place: a work's
  `seconds` and `*_checked_utcz`, a clip's `size`, a film's `parts`, a
  version's own `title`, a course's `remark`, a reading's `read_utcz` and
  `reviewed_utcz`, a language's `iso_name`, the tables `honorifics` and
  `tag_groups` (with `tag_group_id` on courses, audio book listens and
  talks); an old value beside ours in another title of the film, a remark,
  a library entry's notes, a person's description, an organization's
  details (`old_organizations`, by the old id, as two old organizations
  can be one of ours) or a certification's remark.
- The audit then finds every one of the 293,665 values here; the import
  check still says "whole" (37,846 imported, 49,898 merged, none kept),
  the reconciliation "everything agrees", and a full run of every stage
  again changes none of the 113 tables.
- Each has a page: Honorifics (shared by everyone: each title, what it
  means, and how many of the account's people have it) and Tag groups
  (the account's: its name, remark, and how many courses, audio books
  heard and talks are in it). The Checks page asks that every honorific
  say what it means and every tag group have a name; the old one has
  none, so it is listed there until it is given one.

### Stage 16: enrich and document

- Run the existing enrichers on what arrived (film details and posters,
  book details, pictures of people and devices). What stays missing is
  for the Checks page to show.
- Geocode locations that are places.
- Document: `doc/imports.md` (the importer), `doc/deploy.md` (the
  migrations), `doc/views.md` and `doc/checks.md` (the new pages and
  checks).

**Done on 2026-12-09.**

- Films: `scripts/fetch_film_details.py` (new; in the ops job, which has
  the TMDB key) filled, of the 4,740 films that missed something, 4,684
  years (4,646 from Wikidata, 38 from TMDB), 3,022 directors' names and
  4,650 Wikidata items from Wikidata, and 4,681 TMDB ids and 4,671 posters
  from TMDB. TMDB does not know 13 films, has no poster of 9 and gave 3
  posters that are not JPEG; those stay for the Checks page
  (`film-posters`, `film-years`).
- Books: `scripts/fetch_book_details.py --ids-only` gave 19 books their
  Open Library work. Their years are not taken: Open Library's first year
  is often an edition's (The Origin of Species 2002, The God Delusion
  2001), so the 14 books without a year are for the Checks page.
- Devices: `scripts/fetch_pictures.py --only devices` gave 11 devices a
  photo, once a device takes an article Wikipedia's search finds only when
  it says it is a device and shares a word of the device's name that tells
  it apart (it had taken a businessman for "Car stereo"). The other 30
  ("YES on location", "Netflix") have no article of their own: for the
  Checks page, or a photo by hand.
- People: `scripts/fetch_pictures.py --only people` gave 469 people with a
  profession a photo, the article of their name about a human who does
  that work; a film director counts now (it did not, and missed Louis
  Malle). 531 have no such article (friends' and colleagues' names, less
  known directors). All 250 directors' photos were checked to be of
  someone whose article says they make films; the one other new photo is
  Jeremy Fogel's (a lecturer here, a judge in Wikipedia's article): the
  user said he is not the judge, so it was removed, and fetch_pictures.py
  passes his name by (SOMEONE_ELSE).
- Geocoding: nothing to do. The organizations of the old database have no
  street address, and the places the geocoder misses (Camelot, Ja-Pan,
  Tmuna, Beit HaChayal) were missed before the import. The locations of
  the old database (home, flights, friends' flats, cinemas, hotels) are
  the account's list of where something was watched, which has no
  coordinates; pointing the cinemas and hotels at places of the map would
  be a new feature, not part of the import.
- Documented: the importer, its check and reconciliation and these
  scripts in `doc/imports.md`; migrations 0054 to 0059 in
  `doc/deploy.md`; the new pages and checks were documented in
  `doc/views.md` and `doc/checks.md` in their own stages.

### Stage 17: retire the source

Only on an explicit decision, and not part of the import:

- Keep the archive of stage 0 for good.
- Keep `legacy_rows` in production: it is the proof, and small.
- The local MySQL database can then be left as it is or removed by hand.

## The ledger

Where every table goes. "Landed" means the row stays readable in
`legacy_rows` and has no other home.

| Old table | Goes to | Stage |
| --- | --- | --- |
| `TbWkWork` | `films`, `youtube_videos`, `audio_courses`, `audio_books` and versions, `library_works`, by type; the 74 left for the end as stage 14 decides | 7 to 11, 14 |
| `TbWkWorkAlias` | `film_titles` | 7 |
| `TbWkWorkExternal` | the id columns My World has, and `external_ids` | 7 to 11 |
| `TbWkWorkContrib` | `credits`, and the lecturer, author and director fields | 7 to 11 |
| `TbWkWorkAuthorization` | `evidence` | 7 |
| `TbWkWorkChapter` | `media_files` | 9, 10 |
| `TbWkWorkView` | `film_watches`, `youtube_videos`, `audio_courses`, `audio_book_listens`, `library_reads`; those of the 74 left for the end as stage 14 decides | 7 to 11, 14 |
| `TbWkWorkViewPerson` | companions of the watch; the user's own row is the watch itself | 7 to 11 |
| `TbWkWorkReview` | rating and review of the watch, listen or reading | 7 to 11 |
| `TbWkWorkType` | `work_kinds` | 3 |
| `TbWkWorkContribType` | `credit_roles` | 3 |
| `TbAuthorization` | `evidence_kinds` | 3 |
| `TbExternalType` | `external_kinds` | 3 |
| `TbRating` | the rating integer | 3 |
| `TbGenre`, `TbMedia` | `genres`, `media_kinds` | 3 |
| `TbLanguage` | `languages` | 3 |
| `TbOrganization` | `organizations` | 4 |
| `TbImage` | `images` and the bucket | 2, 4 |
| `TbIdPerson` | `people` | 5 |
| `TbIdHonorific` | `people.honorific` | 5 |
| `TbIdPersonExternal` | `external_ids` | 5 |
| `TbIdGrp`, `TbIdGrpPerson` | the relation "Friend of" and who is a friend of the account's person | 5 |
| `TbLocation` | `locations` | 6 |
| `TbDevice` | `devices` | 6 |
| `TbTdActivity`, `TbTdDone` | `activities`, `activity_log` | 12 |
| `TbMsHearing` | `music_plays` | 13 |
| `TbBsCourses` | `taught_courses` | 13 |
| `TbGraph`, `TbGraphData` | `graphs`, `graph_points` | 13 |
| `TbRsColor` | `colors` | 13 |
| `TbClCalendar`, `TbBackup` | `calendars`, `backups` | 13 |
| `TbTgTagGrp` (one row, used by 56 works) | `tag_groups`, and `tag_group_id` of the courses, audio books heard and talks in it | 2, 15 |
| the eleven empty tables | recorded as empty; their definitions are in the archive | 0, 2 |

Columns that get no column of their own and stay in the landed row: the
"last checked" and "last updated" dates on works and credits, the slugs of
lookups, and the two generated renditions of each logo.

## Open questions

None open: the user settled the last four on 2026-12-08 (under Decided).

## Decided

Settled by the user on 2026-12-07:

- **Locations are a table.** Stage 6 turns the location text on every
  watch into a reference to `locations`.
- **The archive is not committed to git.** The dump of stage 0 goes into
  no repository; it is kept in the project's private bucket.
- **Logos are SVG** (2026-12-08). An old bitmap logo is traced into an
  SVG, by our convention, only where an organization has no logo; no
  logo there is is replaced.
- **Everything is merged into our own tables** (2026-12-08): "our goal
  is to merge everything into our own tables and if we are missing data
  types then create new tables for the incoming data". No row is kept
  only as landed. This replaces the decision of the same day to keep the
  474 languages that were not ours as landed rows: all 486 are rows of
  `languages`.
- **The works that fit no table are dealt with at the end.** The 74 of
  stage 14 wait, landed, until every other stage is done; whether they
  get one table or several is decided then.

Settled by the user on 2026-12-08, when stage 15 was done:

- **Logo renditions.** The small and large copies of each logo, which
  were generated from the original, are kept in the bucket and in the
  landed row, and not shown.
- **Standard lists.** The 486 languages and 753 colors are standard
  lists (ISO 639-2, the X11 color names), and imported as asked: that is
  why they are shared.
- **Tickets.** The `tickets` number on 92 films is how many cinema
  tickets were bought.
- **Time zone.** The old times are Israel local time (as `old_time`
  converts them to UTC).
