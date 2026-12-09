# Deploying the app to Cloud Run

The app runs as a Cloud Run service called `myworld` in `us-central1`, with
its data in a Cloud SQL (PostgreSQL) instance in the same region. The
project, region and resource names are in `.gcp.conf`.

## Regular deploy

```bash
gcloud_deploy.sh
```

The script (from `utils-bash`, like every `gcloud_*.sh` below) wraps
`gcloud run deploy --source .`: Cloud Build builds the `Dockerfile` and the
new revision replaces the old one with no downtime. Everything the service
needs (Cloud SQL attachment, environment, secrets, scaling, the service
account) lives in `.gcp.conf` as `gcp_run_args`, so a redeploy always
converges the service to what that file says.

What is serving is on the About page (`/about`, linked from every page's
footer), from `GET /app/version`: the commit (`git_describe`) and when it
was deployed (`deploy_date`), both from the stamp `gcloud_deploy.sh` writes
(`build_info.json`); when the image was built (`built_at`, which the
`Dockerfile` writes into `build_time` as Cloud Build builds it); when the
server answering started (`started_at`: a deploy starts new ones, and so
does Cloud Run as it scales); and the revision (`K_REVISION`). The page
says each time in UTC and in the reader's own time zone. No other page
says anything of the build, so a page is the same whatever build serves it,
and every page is served `no-cache`.

## One-time project setup

1. Create the resources: `gcloud_project_setup.sh`. Driven by `.gcp.conf`
   (`gcp_service_account`, `gcp_sql_args`, `gcp_secrets`, ...), it enables
   the APIs, creates the service account the app runs as, the Cloud SQL
   instance, database and user, and puts the database password, the Flask
   session key and the keys from the password store in Secret Manager.
   Safe to re-run. Note the Cloud SQL instance is billed per hour.
1. Create the OAuth client for "Sign in with Google". This part cannot be
   scripted for a project outside an organization:
   1. Console: `APIs & Services -> OAuth consent screen`. Configure it as
      `External`, set the app name and support email, and publish it. No
      scopes are needed beyond the defaults (email, profile, openid).
   1. Console: `APIs & Services -> Credentials -> Create credentials ->
      OAuth client ID`, application type `Web application`.
   1. Under `Authorized JavaScript origins` add `https://<gcp_domain>` and
      `http://localhost:8080` for local development. The `run.app` service
      URL is not needed: the app redirects it to the custom domain (see
      below), so it never reaches Google as an origin.
   1. Under `Authorized redirect URIs` add the login endpoint on both
      origins: `http://localhost:8080/auth/login` and
      `https://<gcp_domain>/auth/login`. The sign-in button runs in
      redirect mode, and Google refuses to POST the credential to an
      unregistered URI (`redirect_uri_mismatch`).
   1. Paste the client ID into `gcp_oauth_client_id` in `.gcp.conf`. Client
      IDs are public, so it is fine to commit it.
1. Set up the verification mail of email sign-up. It is sent by Identity
   Platform (see How sign-in works), set up like this once, with the
   owner's credentials (`T=$(gcloud auth print-access-token)`, header
   `x-goog-user-project: <gcp_project>`):
   1. `gcloud services enable identitytoolkit.googleapis.com`
   1. `POST https://identitytoolkit.googleapis.com/v2/projects/<gcp_project>/identityPlatform:initializeAuth`
   1. `PATCH .../v2/projects/<gcp_project>/config?updateMask=signIn.email,authorizedDomains`
      with `signIn.email.enabled: true` and `gcp_domain` added to
      `authorizedDomains` (the Continue link must point at an authorized
      domain).
   1. The app's service account has `roles/identitytoolkit.admin`
      (`gcp_service_account_roles`, granted by `gcloud_project_setup.sh`).
1. Deploy: `gcloud_deploy.sh`. The app refuses to start on Cloud Run
   without `GOOGLE_CLIENT_ID`, so do the OAuth step first.

## Custom domain

The service answers on `https://myworld.stream` (`gcp_domain` in
`.gcp.conf`). The domain is registered at Cloudflare, which also serves
its DNS; Cloud Run owns the TLS certificate through a domain mapping, so
the Cloudflare records must be plain DNS (proxy off, "DNS only"), or
Google cannot issue and renew the certificate.

One-time setup, in this order:

1. Verify the domain for your Google account, which domain mappings
   require. `gcloud domains verify myworld.stream` opens Search Console;
   choose the `Domain` property type, copy the `google-site-verification=`
   value, add it at Cloudflare as a `TXT` record on `@`, and click Verify.
   `gcloud domains list-user-verified` shows it afterwards.
1. Deploy at least once, then `gcloud_run_domain.sh`. It creates the
   domain mapping for `gcp_domain` and prints the `A` and `AAAA` records
   to add at Cloudflare on `@` (DNS only). The script is safe to re-run and
   doubles as a status check: the certificate is issued once the records
   resolve, usually within minutes, at most an hour.
1. Make sure the new origin is registered with the sign-in providers,
   which reject unknown redirect targets: the Google OAuth client has
   `https://myworld.stream` in the authorized JavaScript origins and
   `https://myworld.stream/auth/login` in the redirect URIs (the OAuth step
   above), and the GitHub app has
   `https://myworld.stream/auth/oauth/github/callback`.

The service keeps answering on its `run.app` hostnames, but those are not
registered with the sign-in providers and would fail the login with a
`redirect_uri` mismatch. So `gcp_run_args` in `.gcp.conf` passes
`CANONICAL_HOST=${gcp_domain}` to the app, and every request on any other
hostname (but the alias names below) is redirected (308) to the same path
on the custom domain before it is served; only `/app/health` is exempt,
for probes that address the service directly. Unset locally, where the app
answers on whatever host it is reached on. Because of this redirect only
the names the site is served on need to be registered with the providers.

### A second name: `myworld.veltzer.org`

The site is also served, as it is and without a redirect, on every name in
`gcp_alias_domains` in `.gcp.conf`, which reaches the app as `ALIAS_HOSTS`
(space separated). Each name is an origin of its own: its own cookies, so
signing in on one name does not sign in on the other, and its own links
in the mail and on the shared card. Adding one takes, in this order:

1. Register the name with what checks origins, before it resolves:
   1. Google OAuth client: `https://<name>` in the authorized JavaScript
      origins and `https://<name>/auth/login` in the redirect URIs.
   1. Identity Platform: the name in `authorizedDomains` (the `PATCH` of the
      one-time setup above), or the Continue link of the verification mail
      is refused.
   1. GitHub needs nothing. Its OAuth app takes one callback URL only, so
      the callback is always the one on `gcp_domain`; a sign-in that
      started on another name carries that name in its `state`, and the
      callback on `gcp_domain` passes GitHub's answer on to it (only ever
      to a name in `ALIAS_HOSTS`), where the state is checked and the
      session starts.
1. Add the name to `gcp_alias_domains` and deploy.
1. Map it: `gcloud beta run domain-mappings create --service myworld
   --domain <name> --region us-central1` (the parent domain must be
   verified, see `gcloud domains list-user-verified`), and add the record it
   prints at the DNS host, DNS only: for a subdomain a `CNAME` to
   `ghs.googlehosted.com`. `gcloud beta run domain-mappings describe
   --domain <name> --region us-central1` shows the certificate's progress.

`www.myworld.stream` is not mapped; if wanted, add a second mapping for it
(`gcloud beta run domain-mappings create --domain www.myworld.stream`,
a `CNAME` to `ghs.googlehosted.com`) or a Cloudflare redirect rule.

## How sign-in works

The landing page (static HTML plus `static/app.js`, with the animated
scene in `static/scene.svg`) offers three ways in, each an icon (Google,
GitHub, email; the email form opens from its icon), and a fourth in
development. Only a proven email gets an account: one Google
(`email_verified`) or GitHub (the verified primary address) vouches for, or
one whose mailed link was followed. A provider that does not vouch for an
email sends the person back to the sign-in page with why, and nothing is
stored. An address merely typed into a form can be used for nothing.

Each way of signing in is a row of `logins`, keyed by a provider-qualified
subject (`google:<sub>`, `github:<id>`, `email:<address>`,
`dev:<address>`), never by email. A login leads to its user, the person
who owns the data, one row of `users`, one per email (`users.email` is
unique); the signed Flask session cookie holds only the login's id. A new
login joins the user of its email, so the same person signing in with
Google, GitHub and a password is one account with one library, and the
account panel lists every way.

Every account has a role, `user` or `admin`. An admin sees the Users page:
every account, how it signs in and its role, which the admin can change;
the last admin always stays one. See `accounts.md`.

- Google: the Google Identity Services button in redirect mode. On success
  Google POSTs a signed ID token to `/auth/login` along with a CSRF token
  that is also set as a cookie. The server checks the two CSRF copies
  match, verifies the token against `GOOGLE_CLIENT_ID` with `google-auth`,
  and matches the user by the Google `sub` claim. No Firebase is involved.
- Email and password, in three steps, all JSON from `app.js`:
  1. `POST /auth/email/register {"email"}` mails the address a link and
     answers `{"message"}`, the same whether or not the address has an
     account. It stores only the address, a hash of the link's secret
     token and when it was sent (`email_verifications`); a new link voids
     the old, at most one a minute per address. Nothing can sign in yet.
  1. The link opens Google's verification page, whose Continue leads to
     `/verify?token=...`. That page (it sends no referrer and removes the
     token from the address bar) asks `POST /auth/email/verify {"token"}`
     which address it is for (a link works once, for a day).
  1. Its reader chooses the password there: `POST /auth/email/password
     {"token", "password"}` makes the login `email:<address>` (werkzeug
     hash in `logins.password_hash`), which joins the account of the
     address, and signs in.

  Only whoever reads the mailbox ever chooses the password: had sign-up
  taken one, anyone could register someone's address with a password of
  their own and get in once its owner clicked the link. The same three
  steps for an address that has a login replace a forgotten password.
  `POST /auth/email/login {"email", "password"}` signs in after that, and
  answers every failure with the one message, so the form does not reveal
  which addresses have accounts.

  The mail is sent by Identity Platform, used for nothing else
  (`src/myworld/verification.py`, as in the sibling apps): the
  app makes a throwaway Identity Platform user for the address and has
  Google mail it a `VERIFY_EMAIL` link, whose Continue button leads back
  with the token; the throwaway user is deleted once the password is
  chosen. It runs on the app's own credentials, no API key. Google does not
  let the project change the mail's text, sender or the page its link
  opens, so those are Google's defaults, from
  `noreply@<gcp_project>.firebaseapp.com`. Off Cloud Run nothing is
  mailed: the link is written to the server's log.
- GitHub: the plain OAuth 2.0 authorization code flow.
  `GET /auth/oauth/github` redirects to GitHub with a random `state`
  kept in the session; `/auth/oauth/github/callback` checks the state,
  exchanges the code for an access token and asks GitHub who signed in
  (subject `github:<id>`). The button is offered only when
  `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET` are set: the client id is
  `gcp_github_client_id` in `.gcp.conf`, the secret lives in the password
  store as `keys/github.com.myworld-oauth` and `gcloud_project_setup.sh`
  copies it into the `myworld-github-client-secret` secret (`gcp_secrets`
  in `.gcp.conf`). The OAuth app ("My
  World", under `Settings -> Developer settings -> OAuth Apps`) has the
  callbacks `https://myworld.stream/auth/oauth/github/callback` and
  `http://localhost:8080/auth/oauth/github/callback`. A second provider
  would be one more `OAuthProvider` in `src/myworld/auth.py`; Microsoft was
  tried and dropped on purpose.
- Development login: with `MYWORLD_DEV_LOGIN=1` (never on Cloud Run) the
  page also shows a form that signs in as any email, subject
  `dev:<address>`.

Columns and tables added after the first deploy (the film id columns on
`library_works`, then `works`; `logins`; the end of `users.verified` and
`logins.verified` and the unique `users.email`; `email_verifications`) mean
a database that predates them needs `scripts/migrate.sh` once before
deploying this version (`--local` does the same for the sqlite file). The
step for proven emails deletes the logins that were never proven and the
accounts left without a proven login, but only when none of them owns rows
(accounts are referenced with ON DELETE CASCADE, so deleting one deletes
its data): otherwise it changes nothing, exits non-zero and lists each such
account with its row counts, to decide by hand. It also stops, changing
nothing, when two accounts share an email. Run it right before deploying:
the old version writes `users.verified`, which is then gone. It
runs the ALTER TABLE statements through `gcloud_sql_psql.sh` (the Cloud
SQL Auth Proxy with the password from Secret Manager, so there is nothing
to type), applies only what is missing and is safe to re-run; see the note
on migrations under "Data model".

## Film search

Films are not a collection for now (their data model will follow the data
they are imported from), but the search stays for that import. The add
dialog for a film can search The Movie Database (TMDB) and fill in
the title, director and year, together with the film's ids on IMDb, TMDB
and Rotten Tomatoes, which are stored on the `library_works` row and shown
as links in the library. TMDB knows the IMDb id and the Wikidata item of a
film; the Rotten Tomatoes id comes from that Wikidata item (property
P1258), best effort.

It needs `TMDB_API_KEY`, a TMDB v3 API key. The key lives in the password
store as `keys/themoviedb.org.key`; `gcloud_project_setup.sh` copies it
into the `myworld-tmdb-key` secret that `.gcp.conf` mounts on Cloud Run,
and locally:

```bash
TMDB_API_KEY="$(pass show keys/themoviedb.org.key)" MYWORLD_DEV_LOGIN=1 python src/main.py
```

Without the key the search box is hidden and the endpoints answer 503.

- `GET /api/movies/search?q=<title>`: candidate films, most relevant first.
- `GET /api/movies/<tmdb_id>`: one film normalized for the form.

## Concerts, museums, people and organizations

Besides the library, the app keeps the concerts, museum visits, people and
organizations of the signed-in user: the Concerts, Museums, People and
Organizations tabs, in the same
row as the library ones, with Concerts the page a sign-in lands on. They
are private to their owner: every row carries an `owner_id`, every query
filters on it, and another account sees nothing, images included.

Some data is shared instead: countries, regions, cities, places (with
their kinds: museum, concert venue, ...), the visit types and the
languages are the same rows for every account, with nothing personal on
them (no remark, no rating), and only an admin adds, changes or deletes
them (403 for anyone else), and then only with Edit shared data turned on
in Settings (`users.edit_shared`, off to start with, so shared data is not
changed by accident; 403 too until then). The Locale importer (admins only,
see [imports](imports.md)) brings the countries, currencies, languages and
cities of the world into them. The sidebar lists them apart, under "Shared
by everyone", and their pages say so; for anyone who may not change them
now their + and their dialogs' Save, Delete and pencils stay in place,
disabled. A user's
rows point into them: a concert to its place, a visit to the place
visited, an organization to its city. The images a shared row shows are
seen by everyone, whoever uploaded them.

Everything is added and edited in the same dialog: the + button at the
lower right adds to whatever tab is open, and clicking any card or row
opens it for editing, with a Delete that asks twice. A library entry's
title, creator and year belong to its work row: the dialog rewords
the titles and puts the year released right (`year` sent changes it, unless
another work of the same title and creator already has that year: 409; a
year is never emptied). A book's `original_language` is the language it was
first written in (Dune: English, whatever it was read in), on the
work too: sent, it is set (an unknown language: 400); empty or not sent,
it stays.

What a dialog shows of something that exists is there to read: every box
that holds a value (a text or a number, a choice, a picker of one row, a
date, a tick box) is locked, shown in gray, its text still selectable to copy,
and the red pencil beside it lets it be changed; the pencil is then a red
× that puts back what was there and locks the box again. A box with nothing in it
yet, and every box of something being added, just takes what is typed;
its pencil is there, disabled. Lists of chips are not locked: nothing in
them changes without their own +, pencil or −. A language's code is never
changed once set: no pencil frees it. The Settings dialog does the same.

A concert links two lists of people: who was on stage (performers) and
who the user went with. The import makes every performer a person,
reusing one `people.yaml` already has; `scripts/migrate.sh` did the same
for the free-text performer names already in the database.

A person has an honorific ("Dr.", "Sir"; usually empty), a first name, a
middle name and a surname, shown in that order. The honorific, the first name and
the surname are one word each (a surname of two words is hyphenated,
Di-Meola; the API refuses spaces in them); the middle name is whatever
comes between and may be several words. A name that is not a person's (a
band, say) stays whole in the first name, and the `people-names` check
lists it to fix by hand. `scripts/tidy_names.py` splits the names already in
a database where it is plain how (`--dry-run` shows what it would change),
and the import splits new names the same way (`src/myworld/names.py`),
matching existing people however a name is spaced or hyphenated. Names are not unique: two people of the same
name are two rows, and the pickers show each one's type and description to
tell them apart. A person may have any number of professions (a performer and a
lecturer), from the user's own professions enumeration (sidebar, Types, Professions;
kept in `person_types` and served at `/api/person-types`; an import starts
with Performer, Lecturer and Book Author and guesses them from the data: see
`_profession` in `scripts/import_world.py`). How a person is related to the
user (friend, co-worker, girlfriend, relative, acquaintance, neighbour) is
not a profession but a person relation to the user's own person (`is_self`,
made by the import from the account's name): "Ada" is "Girlfriend of"
"Mark". `scripts/import_world_cloud.sh --only-types` makes that person and
turns the person types of a database from before that are relations
(Family, Girlfriend, Co-Worker, Friend, Acquaintance, Neighbour) into
relations to it, then drops those types. A book's authors are people
too (Book Authors): the book's card links to them, and their Connections
list the books they wrote. People are related to each other through the
user's person relation types (sidebar, Types, Person relations; an import
starts with Mother of, Father of, Son of, Daughter of, Brother of, Sister
of, Husband of and Wife of): a relation is stored once ("Ruth" is "Mother
of" "Dana") and reads the other way from the other side, by the type's
inverse ("Child of"; a type without one, "Friend of", reads the same both
ways). The person form adds and removes a person's own relations; the
People list and Connections show both ways. The Relation types page,
how an organization is related to the user, is Org relations in the sidebar. People and Organizations
have a filter next to the search, by tag on Organizations and by profession on People, that filters by relation too, the two together: on Organizations by how it is related to the user (Consulting: the companies consulted for), on People by how they are related to other people, read from their side (Friend of, Child of), each offered with how many rows have it; on a library kind (Books) the same control filters by status and by whether an entry has a
cover, together (Done and No cover: the books read that have no cover).
Other pages filter by values their rows have, each offered with how many
rows have it (`VALUE_FILTERS` in `filters.js`): Chess by result, side and
site; Audio courses by status and device; Your audio books by status and
the kinds of version heard; Audio book listens by kind (Audible, MP3),
status and device; Audio books by the kinds of its versions; Audio book
versions by kind and whether you heard it; Podcast episodes by podcast and
whether you heard it; Episodes heard by podcast and device; YouTube by
device; Certifications by issuer and kind; Courses by provider, school and
lecturer; Jobs by kind, organization and whether still going; Degrees by
school and field; Spoken languages by level; Skills by area; Trips by country and who came
along; Lectures by lecturer, country and who came along; Rallies by
country and who came along; Loans by borrower and whether returned;
Websites by topic. A group with a single value is left out, and a page with no group
left keeps the control, disabled.

The pickers over the user's own rows (performers, people they went with,
members, lecturers, types, organizations, groups, a concert's place, the
other person of a relation) are Tom Select (<https://tom-select.js.org/>,
Apache-2.0), loaded from cdnjs with its integrity hash, at an exact version
as Leaflet is (a script from a CDN has no lockfile). Typing offers the best
few matches, each with what tells two of the same name apart; a list of more
than 15 rows opens only once something is typed. Only rows that exist can
be picked, and in a picker Enter picks and Escape closes the list: neither
saves the form or closes the dialog.

Every list (cards, tables, books) is shown a page at a time: the pager in
the toolbar goes to the first, previous, next and last page and picks 25,
50 (the default), 100 or 200 rows per page, remembered in the browser. A new
search, sort, filter or layout starts at the first page, a link to a row on
another page opens that page, and the Map layout shows every place, with the
pager disabled. Within a row or card, a list of links that can grow without
bound (a person's relations and organizations, an organization's people, a
place's concerts, a group's members) shows its first five and a "+N more"
that opens the rest in place; a person's Connections show everything.

A person may be at several organizations: the People tab links each one
to its card in Organizations, and an organization card links back to its
people. The person dialog picks organizations the way the concert dialog
picks people.

Each organization is related to the user in one or more ways (taught
there, consulted, studied there, ...): its relation types, an enumeration
the user keeps on the sidebar's Types, Relations and picks in the organization
dialog, shown on the card. An import starts the user with Teaching,
Training provider, Consulting, Certification, Publisher and Education,
from the `functions` field of `organizations.yaml`; the
`organization-relations` check (`checks.md`) finds an organization with
none.

Each organization has any number of types (company, university,
government, publisher, ...: a radio station may be a Public body and a
Publisher),
shown on its card (organization_type_links; migration 0033, before the
deploy, made the one type each had, `organizations.type_id`, one of them,
and 0034, after it, dropped the column). The types are an enumeration the
user keeps on the sidebar's Organization tags (under Your types; the organization dialog and cards call them Tags): add, rename, describe or delete
them there, and pick any of them in the organization dialog. A type still
in use cannot be deleted. An import
starts the user with Company, University, College, Government, Public
body, Military, Non-profit, Publisher and Training Company; `organizations.yaml` has no type
field, so the importer types the few organizations that are not companies
by name (`ORGANIZATION_TYPE_BY_NAME` in `scripts/import_world.py`), makes
a publisher (`publisher` among its functions) a Publisher too and a
training provider (`training-provider`: the training companies the blog
lists as those taught for) a Company and a Training Company, and a `type`
in the YAML (a name or a list of them) would win. The publishers (Audible, Penguin Audio, ...)
live only in My World now: they left `organizations.yaml`. So does the
consulting: the companies consulted for are those with the relation
Consulting here, and `organizations.yaml` has no `consulting` function any
more (the ones that were only that left it). Since 2026-11-23 the blog
keeps no organizations at all: those taught at (Teaching), taught for
(Training provider), studied at (Education) and certified by
(Certification), and `certifications.yaml` too, live only in My World; the
full import of a source without `organizations.yaml` imports only the
organizations people name. `--only-types` imports nothing and only adds the
starting types a user lacks and types the organizations and people that
have none.

The data came from `veltzer.github.io` (`data/yaml/concerts.yaml`,
`museums.yaml`, `people.yaml`, `organizations.yaml`, the photos in
`static/images/` and the logos in `data/logos/`) and is loaded with
`scripts/import_world.py`. The blog keeps none of these files since
2026-11-23 (the concerts, museums and people, with their photos, live only
in My World too): the full import of a source without one imports none of
what it held. The organizations are those of
`organizations.yaml` plus every company a person names (the `company`
field of `people.yaml`) that is not among them. The organization fields
the app neither shows nor edits (old websites, map points, logo sources,
...) are kept in `organizations.details`. What the photos are is in the
database too (the `images` table); their bytes are in the bucket (see
*Images*), so the database and its Cloud SQL backups hold all of it but
those. The import replaces everything the user had in
these tables in one transaction, and stops on any YAML field it does not
know rather than dropping it. It is for an empty account: when the account
has any of these rows already it stops, because replacing them would lose
every edit made in the app since; `--replace-everything you@example.com`
(the account's email again) replaces them anyway. The `--books`,
`--youtube-history` and `--only-types` modes add to what is there and can
run again. The account must exist, so sign in once first:

```bash
# local sqlite (or whatever DATABASE_URL says)
scripts/import_world.py --email you@example.com
# Cloud SQL from .gcp.conf, through the Cloud SQL Auth Proxy
scripts/import_world_cloud.sh --email you@example.com
```

`--source` points at the directory holding `data/yaml/`, `data/logos/`
and `static/images/` (default `../veltzer.github.io`); `--subject` insists that
the account (one per email) has that login. The new
tables are created by `create_all`; the one `scripts/migrate.sh` step is
dropping the old free-text `people.company` column and renaming the
first `companies` tables to `organizations`, then making
`organization_types` and `organizations.type_id`, before deploying.

- `GET /api/concert-visits`, `GET /api/museum-visits`: newest first; the date comes as
  precisely as it is known (`date_precision`: time, day, month or year),
  and `people` holds the ids and names of who the user went with; a
  concert's `performers` are people too (ids and names), its `groups` the
  groups (bands) that performed (ids and names, written as a list of ids), and its `place`
  is where it was (id, name, city and country; written as `place_id`).
  `/api/museum-visits` lists the museums the user visited: shared places
  of the kind Museum, each once whatever the times it was visited (its
  `id` is the place's), with its `city`, `address`, `latitude` and
  `longitude` (`maps.md`), `url` (the place's website), `image` and the
  user's `visits` to it (`visits` of the type Museum visit), the latest
  first: each with its `id`, date, `rating`, `review`, `remark`,
  `tickets`, `people` and `alone` (true when the user went alone, which is
  never sent with people). The museum's own `date`, `rating` and `people`
  are those of its latest visit, the latest rating given and everyone it
  was ever visited with: what its card, the sorting and the filters go by.
  `POST /api/museum-visits` with `place_id` (a place of the kind Museum)
  and `visits` adds the visits to a museum the user has none of yet (409
  otherwise); `PUT /api/museum-visits/<place id>` with `visits` is all the
  user's visits to it: one with the `id` of a visit they had is that visit,
  changed; the others are new; those not sent are gone (all of them: it
  leaves their Museum visits). `DELETE` deletes the user's visits to it. The
  museum itself is shared: an admin changes it on the Places page. In the
  dialog the museum is picked from the museums of Places, and the Visits
  box lists the visits, each with a red pencil, a red − and one red + to
  add another.
- `GET /api/audio-books` (shared, kept by admins): every audio book, by
  title, with `subtitle`, `authors`, `series`, `series_sequence`, its ids in
  catalogs (`openlibrary_id`, a work like `OL27482W`; `goodreads_id`;
  `wikidata_id`, like `Q190192`: each checked, 400 otherwise, and filled by
  the Audio book ids importer), its
  `versions` (each its id and kind's name), `url` (its Audible page, when
  it has an Audible version) and `image`, the cover of its first version
  that has one (a cover is a version's). A book is in My World
  once by its title, subtitle and authors (409); one someone heard is not
  deleted (409).
- `GET /api/audio-book-versions` (shared, kept by admins): every version
  of every book, by the book's title, named "title (kind)", each with its
  `book`, `kind` (`audible` or `mp3`) and `kind_name`, its own cover as
  `image` (an Audible one's Audible's, MP3 files' a print edition's), `narrators`,
  `minutes`; of an Audible one what Audible says (`asin`, `genres`,
  `source_rating` of 5 and `source_ratings`, `released`, `cover_url`), of
  MP3 files `parts`; and `listen`: the user's listen of it (its id and
  date), or null. An Audible version is once by its ASIN (409); one someone
  heard is not deleted (409).
- `GET /api/audio-books-heard` (Your audio books): the shared books
  filtered to those the user heard a version of, the latest finished or
  into the library first, each with the user's `rating` and `review`
  (`audio_books_heard`, one per book, made when a version of it is first
  heard), `status` (`done` when a version is finished, `in_progress`, or
  `""`) and the versions heard (`listens`: the listen's id and the kind's
  name). It is not added to (`POST` is 409: a listen adds its book); one
  whose listens are all deleted is not listed and keeps its rating and
  review, and is deleted only then (409 before).
- `GET /api/audio-book-listens`: the versions the user heard, the latest
  finished or into the library first (one only started last), each with
  its `version` (id and name) and what the version is (as above),
  `finished`, `percent_heard`, `status`, as an audio course has them the
  day it was finished (`date`, at the precision known), `started`,
  `progress`, `listened_at` and `device`, and of an Audible one `added` and
  `purchased`. A version is heard once (409). Imported (2026-11-21) from
  `audible.yaml` (covers `static/images/audible-<asin>.jpg`) and
  `audio_books.yaml` (heard as MP3 files) in `veltzer.github.io`, which no
  longer has them (the site's git history does), by
  `scripts/import_world.py --audio-books`, which adds what the account
  does not have yet and refreshes what Audible changes, so it can run
  again. Migrations 0026 (before the deploy) and 0027 (after it) made the
  audio books shared, each in versions, merged the books of one title,
  subtitle and authors, and moved what was each account's own to
  `audio_books_heard` and `audio_book_listens`; 0028 (before the deploy)
  and 0029 (after it) moved the cover from the book to its versions (to the
  Audible one when it has one).
- `GET /api/podcasts` (shared, kept by admins): every podcast, by name,
  with `url` (its page), `rss_feed`, the cover as `image`, how many
  episodes it has (`episodes`), when the newest was published
  (`published`): the same for everyone (what a user heard is in Your
  podcasts). A name is once in My World
  (409); a podcast someone listens to is not deleted (409).
- `GET /api/podcast-episodes` (shared, kept by admins, brought from the
  feeds by the Podcast feeds importer): every episode, the latest published
  first, each with its `podcast` (id and name), what its feed says of it
  (`description`, `published` (UTC), `number`, `duration` (seconds),
  `episode_type`, `explicit`, `enclosure_url` (the audio, also `url`),
  `image_url`, `author`, `guid`), `image` (the podcast's cover) and `heard`:
  the user's hearing of it (its id and date), or null. An episode is in its
  podcast once by its guid (409); one someone heard is not deleted (409).
- `GET /api/podcasts-heard` (Your podcasts): the shared podcasts filtered
  to those the user heard an episode of, the one heard last first, each
  with the user's `rating` and `review` of it (`podcasts_heard`, one per
  podcast, made when an episode of it is first heard), the episodes heard
  (`episodes`: the hearing's id and the episode's name, the latest first),
  how long they are (`duration`) and when the last was (`date_sort`). It is
  not added to (`POST` is 409: hearing an episode adds its podcast); one
  whose episodes heard are all deleted is not listed and keeps its rating
  and review, and is deleted only then (409 before).
- `GET /api/episodes-heard`: the episodes the user heard, the latest first,
  each with its `episode` and `podcast` (ids and names), what the feed says
  of it (as above), the date heard, the user's `rating` and `review`,
  `listened_at` and `device`. An episode is heard once (409). All four were
  imported (2026-11-21) from `podcasts.yaml` in `veltzer.github.io` (covers
  `static/images/podcast-<internal_id>.jpg`) by
  `scripts/import_world.py --podcasts`, which adds only what is missing
  and can run again; the site no longer keeps the file (its git history
  does). Migrations 0024 (before the deploy) and 0025 (after it) made the
  podcasts and episodes shared and moved what was each account's own to
  `podcasts_heard` and `episodes_heard`.
- `GET /api/films` (shared, kept by admins): every film, by title, with
  `year`, `directors`, `genres`, its ids (`imdb_id`, written as `tt0816692`,
  its number or a link to it at IMDb; `tmdb_id`; `wikidata_id`, like
  `Q13417189`; `rotten_tomatoes_id`, like `m/interstellar_2014`: each
  checked, 400 otherwise), `url` (its IMDb page), its poster as `image`,
  and `watches`: the user's watches of it (each its id, and its date or
  status). A film is in My World once by its IMDb id (409); one someone
  watched is not deleted (409).
- `GET /api/film-watches`: each time the user watched a film, or means to
  (`status`: `done` or `wishlist`, "Want to see"), the latest watched
  first and those still to see last, each with what the film is (as
  above), the date (at the precision known), `rating`, `review`,
  `watched_at`, `device`, `people` (who with: ids, written as a list of
  ids) and `recommended_by` (a person, written as `recommended_by_id`). A
  film watched twice has two, each with its own rating and review.
  Imported (2026-11-22) from `video_features.yaml` (posters
  `static/images/movie-<imdb>.jpg`) in `veltzer.github.io` and the films to
  see from `movies_to_see.json` in `data` by
  `scripts/import_world.py --films`, which fills the title, year and directors a film lacks from
  Wikidata and can run again; with `TMDB_API_KEY` set it also fills the
  year, poster and TMDB id a film or series still lacks from The Movie
  Database. Migration 0031 (before the deploy) made the
  tables and moved the film the library kept (Dune) into films.
- `GET /api/series` and `GET /api/series-watches`: the same for the
  series, which are films of another kind (`kind`: `film` or `series`, which
  an admin may change: a film made a series moves to the Series pages, its
  watches with it); a series watch also says `seasons_seen` and
  `seasons_not_seen` (lists of numbers, written as lists or as "1, 2, 3";
  a season is not both, 400). Imported (2026-11-22) from
  `video_series.yaml` (posters `static/images/series-<imdb>.jpg`) by the same
  `scripts/import_world.py --films`. Migration 0032 (before the deploy)
  added `films.kind` and the seasons.
- `GET /api/youtube-videos`: the YouTube videos watched, newest first (the
  watch history, with no dates, after), with `youtube_id`, rating,
  review, `device` (id and name), `watched_at`, and what YouTube says
  about it: `channel`, `category`, `duration` (seconds), `uploaded`,
  `views`, and `unavailable` (YouTube no longer has it; such a video may
  have no name). The page builds YouTube's own page and thumbnail
  (`i.ytimg.com`) from the id, and draws the cards 200 at a time. `youtube_id` is written as an id or as a link to the
  video (`youtube.com/watch?v=`, `youtu.be/`, `/shorts/`, `/embed/`, `/live/`),
  which is taken apart; an account lists a video once (409). Imported
  from `video_youtube.yaml` in `veltzer.github.io` by
  `scripts/import_world.py --youtube`, and the watch history (about
  30,000 videos, `static/data/youtube.json.gz`) by `--youtube-history`,
  which can run again. Both were imported (2026-11-21); `veltzer.github.io`
  no longer keeps either file, and the importers read them from its git
  history.
- `GET /api/chess-games`: the games of chess played, newest first, each
  with `name` (its players, "White vs Black", or "against Opponent" for
  one recorded without its sides), the date, `color` (the side the user
  played, `""` where it is not known), `white`, `black`, `opponent`,
  `outcome` (how it ended for the user: `won`, `lost`, `drawn`, or `""`),
  `white_elo`, `black_elo`,
  `result` (`1-0`, `0-1`, `1/2-1/2`, or `*` for none), `termination` (how
  it ended, in the words of where it was played), `time_control`, `eco`,
  `opening`, `event`, `site`, `link` (its page at the site), `plies` (the
  moves made, counting each side's), `position` (where the pieces stood
  when it ended, the first field of a FEN: the page draws the card's
  picture from it, seen from the user's side; `""` for a game with no
  move) and `remark`. With
  `?compact=1` the answer is `{columns, rows}`, the names of the fields
  once and each game as its values, which is what the page asks for (60,000
  games are 17 MB so, 3.6 MB on the wire). `GET /api/chess-games/<id>` is
  one game with what only a game opened needs: `pgn` (the game as it was
  written), `moves` (each as it is written: `e4`, `Nxf7+`) and `clocks` (the clock after each move, where
  the site wrote them). Its dialog plays it through on a board, with the
  arrow keys or a click on a move.
  A game is added by `pgn`, one game's text, with `color`; the same game
  twice is a 409. The server reads the moves and does not play them, so
  the page, which does (with `chess.js`), sends `final_position` once a game is
  added, unless its site said where it ended (`CurrentPosition`). An edit
  changes `color` and `remark`, and reads the game again when `pgn` is
  sent; `opponent` and `outcome` are read out of the game's sides. A game
  may be recorded without its moves: it has no `pgn` (`""`, and no
  `moves`), may not know `color`, and keeps `opponent` and `outcome` as
  recorded. Those are the games played over the board, imported by
  `scripts/import_chess_xml.py --email ADDRESS FILE` from `chess.xml`
  (removed from the data repository once imported; its git history has
  it): it says of each game only the opponent, how it ended, and
  sometimes the day and time control. Games alike in all that are told apart by their place in
  the file (`chess.xml:1` is the first), so it can run again, and games
  are only ever added at its end. Files of games are imported by
  `scripts/import_chess.py --email ADDRESS`, from the files named
  (`.pgn` and `.pgn.gz`) or those of the directory `--source` names: it adds the games the account does not have
  yet, so it can run again, on newer files too. A game is told from every
  other by its address at Chess.com, else by its players, day and moves.
  The user is whoever is called by one of `--handle`, written exactly; a
  game neither of whose players is the user is left out. It plays every
  game (with `python-chess`, a tool of the import only) to find where it ended.
- `GET /api/certifications`: the certifications the user holds, the
  latest given first (those of no known date after them), each with
  `name`, `organization` (the one that issued it, one of the user's
  organizations: id and name; `null` when it was deleted), `kind`
  (`instructor` or `professional`, or `""`), the date (`date`,
  `date_precision`) and `remark`; the issuer's logo is its `image` and the
  issuer's website its `url`. A name is once in an account (409). They
  were imported (2026-11-23) from `certifications.yaml` in
  `veltzer.github.io`, each issuer found by name among the organizations,
  by `scripts/import_world.py --certifications`, which adds only what is
  missing; the site no longer keeps them. Migration 0035 (before the
  deploy) made the table.
- `GET /api/courses`: the courses the user took other than audio courses,
  the latest finished first (those of no known date after them), each with
  `name`, `provider` (the organization it was taken through) and `school`
  (the one that gave it, when not the provider), both the user's
  organizations (ids and names, `null` when none or deleted), `lecturers`
  (the user's people), the date (`date`, `date_precision`) and `remark`;
  the school's logo (else the provider's) is its `image`, the provider's
  website its `url`. A name is once in an account (409). They were imported
  (2026-11-23) from `courses.yaml` in `veltzer.github.io` by
  `scripts/import_world.py --courses` (an organization not there added, a
  Company; a lecturer not there added), which adds only what is missing;
  the site no longer keeps them. The entries of that file that were
  certifications are the Certifications page's. Migration 0037 (before the
  deploy) made the tables.
- `GET /api/jobs`: the jobs the user had or has, the latest begun first,
  each with `name` (what they were and where: "CTO at Hinbit"), `title`,
  `organization` (one of the user's own: id and name; `null` for work done
  on their own), `kind` (`employment` or `community`), `started` and
  `ended` (each `YYYY`, `YYYY-MM` or `YYYY-MM-DD`, or empty: what began and
  did not end is still going; one that ends before it began is refused,
  400), `location`, `description` and `remark`; the organization's logo is
  its `image` and its website its `url`. A job says what the user was, or
  where (400). `GET /api/degrees`: the degrees the user studied for, the
  latest begun first, each with `name` ("BSc"), `field`, `organization`
  (the school), `started`, `ended` and `remark`.
  `GET /api/spoken-languages`: the languages the user speaks, the best
  spoken first, each with `name`, `language` (one of the shared languages,
  once in an account: 409), `level` (`beginner`, `intermediate`,
  `proficient` or `native`) and `remark`. `GET /api/skills`: what the user
  knows how to do, by area, each with `name` (once in an account, 409),
  `area` and `remark`. They were imported (2026-12-07) from the CV by
  `scripts/import_world.py --jobs --degrees --spoken-languages --skills`
  (from `jobs.yaml`, `degrees.yaml`, `spoken_languages.yaml` and
  `skills.yaml`; an organization not there added, a Company), which adds
  only what is missing. Migration 0044 (before the deploy) made the tables.
- `GET /api/loans`: what the user lent, the latest first (those of no
  known date after them), each with `name` (what), `person` (to whom, one
  of the user's people: id and name; `null` when no one known), the date,
  `returned` and `remark`. `GET /api/websites`: the websites the user
  keeps, by name, each with `name`, `url` (once in an account, 409; it
  starts with `http://` or `https://`, 400), `topic` and `remark`. They were
  imported (2026-11-23) from `books_loans.yaml` and `study_sites.yaml` in
  `veltzer.github.io` by `scripts/import_world.py --loans --websites` (a
  borrower not there added as a person), which adds only what is missing;
  the site no longer keeps them. Migration 0038 (before the deploy) made
  the tables.
- `GET /api/trips`, `GET /api/lectures`, `GET /api/rallies`: the trips the
  user took and the lectures and rallies they went to, the latest first
  (those of no known date after them). Each has `name` (a trip's: where
  to), the date (`date`, `date_precision`, `date_timezone`), `remark`, and
  who came along: `people` (ids and names), `with` (the names) and `alone`
  (went by themselves; never with people, 400). A trip has `countries`
  (shared countries, ids and names) and `days`; a lecture `description`,
  `lecturers` (the user's people), `location` (in words), `country`,
  `rating` (1 to 10) and `review`; a rally `location`, `country`, `rating`
  and `review`. They were imported (2026-11-23) from `trips.yaml`,
  `lectures.yaml` and `political_rallies.yaml` in `veltzer.github.io` by
  `scripts/import_world.py --trips --lectures --rallies` (who came along
  found by name among the user's people, a lecturer added when not there),
  which adds only what is missing; the site no longer keeps them. Migration
  0036 (before the deploy) made the tables.
- Books are imported from `books_read.yaml` in `veltzer.github.io` (with
  the rating and review of `text_books.yaml`) by
  `scripts/import_world.py --books`, which adds the books the account does
  not have yet and can run again; the covers come from
  `static/images/book-*.jpg`, and a book the account has already gets its
  cover when it has none and the site has one now. Each author is the
  account's person of that name, or a new one, and is a Book Author; a
  book the account has already gets its authors when it has none linked,
  and is found by its Goodreads or Simania id, so an author added to the
  yaml since fills in its author rather than adding the book again. A book read is Done, one only owned is Want
  to. Each reading of the yaml is a reading of the book, with its own
  rating, review, day and language (a book rated only in `text_books.yaml`
  has that rating and review on its latest reading); the languages read
  and owned, the publisher and the remark go into its notes.
- JSON longer than 4 KB is sent gzipped to a client that takes it.
- `GET /api/people`: `first_name`, `surname`, `name` (the two together),
  `types` (ids and names), description and `organizations` (ids and names);
a person is written with `type_ids`, a list.
- `GET /api/groups`: by name, with description, website, a photo (`image`
  with its credit, as a city's; `scripts/fetch_pictures.py --only groups`
  takes the group's own from Wikipedia, else a member's, credited with whose
  it is, never a fair-use file), `members` (the
  people in it: ids and names, written as a list of ids) and `concerts`
  (ids and names, newest first). A name is a group once (409 for a
  second). Deleting a group keeps its people and its concerts.
- An address is in three parts beside the row's city, which carries the
  region and the country: `street` (one line as written there:
  `Ibn Gabirol 30`, `88 7th Avenue South`, `1-2-3 Ginza`, or directions where
  there is no street), `neighbourhood` (a ward or district too) and
  `postcode`, any of them empty. Places, museum visits and organizations
  have them, and `address`, the whole in one line in one order everywhere:
  `Ibn Gabirol 30, Sarona, Tel Aviv 6473424, Israel`
  (`src/myworld/addresses.py`; `scripts/history/split_addresses.py` split the old
  one-line addresses).
- `GET /api/places`: by name, with `city` (id, name, region and its
  `country`, id and name; written as `city_id`), the address parts, `latitude`,
  `longitude`, website, remark, its photo (`image`, written as `image_id`,
  with its credit `image_source`, `image_license`, `image_author`;
  `scripts/fetch_pictures.py --only places` takes Wikipedia's) and
  `concerts` (ids and names, newest first). A name is a place once in each city (409 for a second). Deleting
  a place keeps its concerts, with no place.
- `GET /api/cities`: by name, with region, `country` (id and name; written
  as `country_id`), `latitude`, `longitude`, remark and what is in it:
  `places`, `museums` and `organizations` (ids and names). A name is a city
  once in each region of a country. `GET /api/countries`: by name, with
  `latitude`, `longitude`, remark and `cities`. Deleting a city keeps what
  was in it, with no city; deleting a country keeps its cities. A city has
  a photo and a country its flag (`image`, with `image_source`,
  `image_license` and `image_author`, the credit its license asks for);
  `scripts/fetch_pictures.py` takes them from Wikipedia and Wikidata. A museum
  visit's and an organization's `city` are as a place's (`city_id`); an
  organization keeps its `location` as written, which often says more, and
  points to two cities: `city`, its address's (the office the user knew), and
  `headquarters` (written as `headquarters_id`), the one its location names;
  a city lists the organizations headquartered in it as `headquarters_of`.
- `GET /api/organizations`: by name, with `type` (id and name), `relations`
  (how it is related to the user: ids and names of relation types), status, website, location, address, `latitude` and `longitude`, the logo as
  `image`, and `people` (ids and names).
- `POST` to the same paths adds,
  `PUT /api/<concert-visits|museum-visits|audio-courses|audio-books|audio-book-versions|audio-books-heard|audio-book-listens|podcasts|podcast-episodes|podcasts-heard|episodes-heard|films|film-watches|series|series-watches|youtube-videos|chess-games|certifications|courses|jobs|degrees|spoken-languages|skills|trips|lectures|rallies|loans|websites|places|groups|people|organizations>/<id>` replaces the fields,
  `DELETE` removes. The date is sent as `YYYY`, `YYYY-MM` or
  `YYYY-MM-DD` (the add and edit forms pick it with a date picker and a Day, Month
  only or Year only choice, so it is always a real date); a date sent back exactly as it came keeps its stored
  precision, timestamps included. `people` and `organizations` are lists of
  ids, and an organization's types and relation types are written as
  `type_ids` and `relation_ids`, lists of ids.
- `GET /api/users` (admins only, 403 otherwise): every account, with
  email, name, how it signs in (google, github, email, dev), role and
  when it was made. `PUT /api/users/<id>` with `{"role": "user" | "admin"}`
  changes one, refusing to demote the last admin (409). See
  `accounts.md`.
- `GET /api/checks` (admins only): the database checks, and
  `GET /api/checks/<name>` runs one over every account's rows; see
  `checks.md`.
- `GET /api/schema` (admins only): every table as the database reports
  it, with row counts and drift from the code's models; see `schema.md`.
- `GET /api/admin/legacy` (admins only): the old MySQL tables of the
  admin asking, as they landed (`plan.md`): each with how it was defined
  there, how many rows it had and how many are here in each state.
  `GET /api/admin/legacy/<table>?page=N` has its rows, 100 to a page, in
  the order of their ids there: the id, the state, the row of ours it
  became (its id, or its key where a number cannot say it), and every
  column as it was. A blob says its hash, size and
  type, and the address its bytes are fetched from.
- `GET /api/importers`, `POST /api/importers/<name>/runs`,
  `GET /api/import-runs`: the importers and running them, the user's own
  runs; and `/youtube/connect`, `/youtube/disconnect`, `/youtube/status`,
  the YouTube account they read; see `imports.md`.
- `GET /api/stats`: how many of everything the user has (library entries
  per kind and status, concerts, performers, museum visits and museums,
  people, organizations, both kinds of types, images), people and
  organizations by type, and concerts and museum visits per year: the
  Stats page, in the sidebar.
- `GET /api/organization-types`, `GET /api/person-types`,
  `GET /api/relation-types`, `GET /api/person-relation-types`: name,
  description and `count`, how many rows are of it (a person relation type
  also has `inverse`); `POST`,
  `PUT /api/<organization-types|person-types|relation-types|person-relation-types>/<id>` and `DELETE` (refused
  while rows are of it) edit the enumeration.
- `GET /api/devices` is kept the same way, and a device also has a photo
  (`image` with its credit, as a city's;
  `scripts/fetch_pictures.py --only devices` takes the device's own from
  Wikipedia, never a fair-use file).
- `GET /api/person-types` (professions) has the same photo fields: one of
  someone at that work (`scripts/fetch_pictures.py --only professions`).
- A person's `relations` are their own relations to other people and
  `related` the other people's relations to them, each read from the
  person's side: `type_id`, `type` ("Mother of", or the inverse "Child
  of"), `person` (id and name) and `name` ("Mother of Dana"). A person is
  written with `relations`, a list of `{type_id, person_id}` that replaces
  their own; left out, they stay as they are.
- `POST /api/images` (multipart, field `file`, at most 8 MB, JPEG, PNG,
  GIF or WebP by content) uploads a photo; its `id` goes into `image_id`.
  A photo or logo nothing uses any more is deleted with the change that
  dropped it.
  The `image` of a row is where the browser fetches it from: the bucket's
  address and the image's name there (see *Images*).

## Images

The bytes of the images (photos, covers, posters, flags, logos) are in a
Cloud Storage bucket (`gcp_bucket` in `.gcp.conf`,
`src/myworld/storage.py`), not in the database: the `images` table keeps
whose an image is, its type and the SHA-256 of its bytes. An image is named
in the bucket by that hash and the extension of its type
(`<sha256>.jpg`), so:

- a name shows the same picture for ever, and the bucket says so
  (`Cache-Control: public, max-age=31536000, immutable`): a browser never
  asks for it twice, and nothing is ever told to forget one;
- the same picture uploaded twice, by one account or by two, is one object;
  it is deleted when the last row that names it goes.

The browser fetches an image from the bucket itself
(`https://storage.googleapis.com/<bucket>/<name>`). **Anyone who has the
name may fetch it; nobody may list the bucket.** The app gives the address
only to those who may see the row that shows the image (its owner, the
visitor of a view that shows it, everyone for a shared row), and a name
cannot be guessed, but that is all that keeps a private photo private:
there is no sign-in on the image itself, and an address once given works
for as long as the image is kept. (Until 2026-12-06 the bytes were in the
database and the app sent them, to the owner only.)

Who writes: the service and the import job, as the service account
(`roles/storage.objectAdmin` on this bucket alone), and the scripts that
add images (`import_world.py`, `fetch_pictures.py`) with your own
credentials. `scripts/bucket_setup.sh` makes the bucket and grants both;
run it once, before the first deploy that has `BUCKET`.

A script that reads or writes images on the live site is run through
`scripts/with_cloud.sh`, which names the database and the bucket together
(`scripts/migrate.sh`, `import_world_cloud.sh` do); the bucket half uses
your application default credentials (`gcloud auth application-default
login`, once). `scripts/with_cloud_db.sh` alone is enough for a script that
touches no image.

Bytes can be left with no row: an upload never saved, an account deleted
(the database deletes its rows itself), a delete the bucket refused.
`scripts/with_cloud.sh scripts/sweep_images.py` deletes those (`--dry-run`
to look first) and says which rows, if any, have no bytes.

Backups: the Cloud SQL backups and the admin's dump no longer hold the
pictures. The bucket keeps a deleted object for seven days (Cloud Storage's
soft delete) and has no other copy.

In development the bytes are files of `db.gi/images/`, beside the sqlite
file, and the app serves them at `/images/<name>` the way the bucket
would.

## Archives

What is kept whole and for good, and read by nobody but the project's
owner, is in a second bucket (`gcp_archive_bucket` in `.gcp.conf`,
`<project>-archive`). `scripts/archive_bucket_setup.sh` makes it; run it
once. Unlike the images' bucket:

- nothing in it can be made public (public access prevention is enforced)
- an object written over or deleted is kept as an older version
- the service account has no right on it: the app never reads or writes
  it. Archives are written and read with `gcloud storage`, by hand.

The dump of the old MySQL database is there, under `mysql-myworld/`, with
its manifest (`plan.md`, stage 0). It is in no git repository.

## Pages and API

The HTML under `src/myworld/html/` is static. The browser side is ES
modules, loaded as they are with no build step: `static/app.js` is where a
page starts, and `static/js/` has a module for each part (`cards.js`,
`dialog.js`, `forms.js`, `locks.js`, `map.js`, ...), each importing what it
uses from the others. It fetches
`/api/config` (who is signed in, the kinds and statuses) and then reads and
writes `/api/library-entries` as JSON. The API is what a future mobile client or a
script would use as well. A path for rows is named after their table,
with hyphens for underscores (`library_entries` is
`/api/library-entries`, `concert_visits` is `/api/concert-visits`); the
others (`config`, `stats`, `checks`, `schema`, `movies`, `importers`) are not tables.
The Imports page and its API are in `imports.md`.

- `GET /api/library-entries[?kind=book]`: the user's entries, each with
  `image`, its cover (the user's own image, the picture on its card),
  `covers`, all of its covers (`id` and `image`, that one first: a book may
  have several), `review` (what the user thought of it) beside `notes`, and
  `authors`, the people who wrote it (`id` and `name`).
- `POST /api/library-entries`: add (or update, if the work is already in the
  library) with `kind`, `title`, `creator`, `year`, `status`, `rating`,
  `started_on`, `finished_on`, `review`, `notes`, `covers` (a list of image
  ids, all the covers in their order; uploads, see `POST /api/images`) or
  `image_id` (one upload, a new first cover), and for films optionally `imdb_id`, `tmdb_id`,
  `rotten_tomatoes_id`, for books `goodreads_id` and `simania_id`; the
  catalog ids show as links next to the title. `authors`, a list of ids of
  the user's people, sets the authors; left out, they stay as they are.
- `PUT /api/library-entries/<work_id>`: update the per-user fields, the
  covers and (when sent) the authors. With `title` sent (and
  `title_language`, `titles`) these are all the titles of the work: one not
  sent is taken away.
- In the dialogs a list (titles, reads, names, relations, covers, photos,
  the chips of a picker) shows what there is, each with a red − that takes
  it away, and a red + that brings in the row to add another with. Every
  other picture is one per row: `image_id` replaces it and
  `image_remove: true` takes it away. A city may have several photos:
  `photos`, a list of `{image_id, image_source, image_license,
  image_author}`, is all of them, the first being the one its card shows.
- Names in languages. The languages are the rows of the `languages` table
  (`code`, `name`, the `script` it is written in, and its `position` in the
  forms), the same for every account; `/api/config` sends them as `languages`
  (code to name) and `language_scripts` (code to script). Every language column
  is a foreign key to `languages.code`, and a text is only kept with a
  language of its own script. An entry's
  `title` is the title it is shown by, the one in the language the account
  prefers (`users.language`, English to begin with, chosen in Settings: `PUT
  /api/account/language` with `language`) when the work has a title in it, else
  its main title, and each author's `name` is theirs in that same language.
  The dialog lists every title alike; the first is the main one. `main_title` and `title_language`
  are the main title and its language (`title_language` is sent when the book
  is added), `titles` its titles in other languages, `{language, title}`: a
  work has one title per language, the main title's included. `titles` sent
  are added to the work's in the languages it has none in, never taken away
  or changed; a different title in a language it has one in is refused.
- Readings: an entry's `reads` are the times the user read it or means
  to, each `{date, language, status, rating, review, started_on}`: the day
  it was finished, the language it was read in, where the user is with it
  (no status is Done), their rating and review then and the day it was
  started, each empty when not known (rows of `library_reads`). A book
  read twice has two, each with its own. `reads` sent replace them all.
  The entry's `status`, `rating`, `review`, `started_on`, `finished_on`
  and `language` are read from its readings: those of the reading it goes
  by (the last one still open, wanted or in progress with no day; else
  the latest that has a day; else the last one added), its rating and
  review being those of the latest reading that has one when that one has
  none; an entry with no reading is wanted. Sent without `reads`, each of
  them changes the reading the entry goes by, which is made when the
  entry has none; a new entry always has one. In the dialog the Readings
  box lists them, each with a red pencil that brings it into the row to
  edit, a red − and one red + to add another. An entry's `owned`
  is the list of languages (their codes) the user owns it in (rows of
  `library_ownings`); an entry with none is a book they own no copy of: sent, it is all of them; not sent, they stay.
  `scripts/owned_from_notes.py` moves what the notes of imported books
  say of it ("Owned in Hebrew") into the list. The book dialog goes
  titles, authors and year released, covers, readings, owned in, notes;
  every row that adds something ends with a red × that puts it away
  again, nothing added. A person's `names` are their names in other languages
  than English, one per language, replaced when sent: each
  `{language, honorific, first_name, middle_name, surname}`, the parts the
  English name has (`name` is them together; sent as `{language, name}`, a
  whole name is split into them), every part written in that language.
  The person's own `honorific`, `first_name`, `middle_name` and `surname`
  are the English one. The person dialog lists them all alike in its Names
  box, each with a red pencil, a red − and one red + (the row holds the
  language and the four parts). A person's `photos`, a list of
  `{image_id, image_source, image_license, image_author}` (rows of
  `person_photos`), are all their photos in order: the first is the
  default, the one their card shows (`image`); in a dialog a red star on
  another photo (or cover) makes it the first.
- `DELETE /api/library-entries/<work_id>`: remove from the library.
- `GET /api/languages`: the languages (the sidebar's
  Languages page), the same for every account, each with its `code`,
  `name`, `script`, `native` (what it is called in itself, in its own
  script) and how much is said in it (`count`). Its picture (`image`,
  `/api/languages/<id>/picture.svg`) is drawn: that name written out, on
  the one background every language has. An admin adds one
  (`POST`, with a `code` of two or three letters), renames it or changes
  its script (`PUT /api/languages/<id>`; the code stays, as everything said
  in the language points at it) and deletes one nothing is said in
  (`DELETE`; never English).
- `scripts/tidy_book_notes.py` takes out of the notes of imported books
  what the book says elsewhere: the readings they list ("Read in English
  (date unknown); Hebrew (2006-08-19, rated 8, very good)") become
  readings of the book where it has none such, and a name it "was named"
  that is one of its titles goes; the rest of the notes stay.

## Data model

- `users`: one row per person, one per email (`email` is unique and proven:
  see How sign-in works), with the `role` and the data they own.
- `logins`: one row per way a person signs in, keyed by the
  provider-qualified `subject`; `password_hash` is set only for email
  logins.
- `email_verifications`: the addresses waiting for their mailed link:
  address, a hash of the link's token, when it was sent.
- `library_works`: books, for now (films, series, albums and games were
  taken out until their data is imported, which will shape them); one
  row per work of an account (`owner_id`: two accounts that have the same
  book have a row each), identified by kind, title, creator and year, plus
  the catalog ids of books (`goodreads_id`, `simania_id`) and of films
  (`imdb_id`, `tmdb_id`, `rotten_tomatoes_id`, kept for the film search
  and for the one film row from before). New kinds are added to `KINDS`
  in `src/myworld/models.py`.
- `library_entries`: a work in a user's library: its notes and its cover
  (`image_id`); where the user is with it, their rating, review and dates
  are in its readings (`library_reads`). It is apart from its work, which
  says what the book is, so that works can be shared later; for now
  nothing is, and an entry deleted takes its work with it. Its
  authors are the user's people, in `library_entry_authors` (by the
  entry's `owner_id` and `work_id`, and `person_id`).
- The shared tables have no `owner_id`: the same rows for every account,
  changed by admins only (`is_shared` in `models.py`):
    - `languages`, the list of languages.
    - `countries`, `regions`, `cities` (places and organizations point to
  the one they are in) and `places` (a museum, a hall, a club: a concert's
  `place_id` points to one, and a visit's), with their kinds in
  `place_kind_links` to `place_kinds` ("Museum", "Concert venue", ...).
    - `visit_types` ("Museum visit", ...).
    - `external_kinds` (a kind of id on another site, with the address
  its ids have there), `credit_roles` (what someone did in a work) and
  `evidence_kinds` (a way a work is known to have been seen or to be
  had), `genres`, `media_kinds` (what a copy of a work is on) and
  `work_kinds` (the kinds of work it told apart): the reference lists of
  the old MySQL database (`scripts/import_mysql.py --reference`). Its
  486 languages are rows of `languages`, each with the two three-letter
  codes of ISO 639-2 (`iso_639_2b`, `iso_639_2t`); one with no
  two-letter code is known by the three letters of its own name.
    - `podcasts` (name, page, RSS feed, cover) and `podcast_episodes`
  (everything a podcast's feed says of an episode, brought by the Podcast
  feeds importer): what a user heard and thinks of them is theirs, in
  `podcasts_heard` and `episodes_heard`.
    - `audio_books` (title, subtitle, authors, series) and
  `audio_book_versions` (each version of a book, with its cover: Audible,
  with what Audible says of it, or MP3 files): what a user heard and thinks of them is
  theirs, in `audio_books_heard` and `audio_book_listens`.
- Every other table that holds an account's rows says whose they are in
  `owner_id` (or through the rows it links):
    - `concert_visits`, `visits` (a visit to a place, of a type: the
  museum visits), `audio_courses`, `audio_books_heard` (a shared audio
  book the user heard, with their rating and review) and
  `audio_book_listens` (a shared version heard: finished, how far, when,
  where, on what), `podcasts_heard` (a
  shared podcast the user listens to, with their rating and review) and
  `episodes_heard` (a shared episode heard, when, where, on what), `youtube_videos`, `chess_games`, `certifications`
  (one held, with the organization that issued it), `courses` (with
  `course_lecturers`), `trips` (with
  `trip_countries` and `trip_companions`), `lectures` (with
  `lecture_lecturers` and `lecture_companions`) and `rallies` (with
  `rally_companions`), `jobs`, `degrees`, `spoken_languages`, `skills`, `loans` and `websites`: one
  row per thing done (see "Concerts, museums, people and organizations").
  A chess game keeps its text whole (`pgn`), and beside it what is listed
  and sorted by, read out of that text; one recorded without its moves has
  no text, only `opponent` and `outcome`.
    - `groups` (named groups of people: a band), `people`,
  `organizations`, `images`.
    - `disabled_checks`: the database checks an admin turned off for
  themselves (see `checks.md`).
    - `youtube_connections`: the YouTube account a user connected for the
  importers (a sealed refresh token), `audible_connections`: the Audible
  account (My World's device's sealed tokens), and `import_runs`, each run of an
  importer (see `imports.md`).
    - `legacy_rows`: the rows of the old MySQL database as they were,
  each with what became of it, and `legacy_tables`: its tables, each
  with how it was defined and how many rows it had (`plan.md`;
  `scripts/import_mysql.py --land` lands them, the later stages
  (`--reference`, ...) say what became of each,
  `scripts/check_mysql_import.py` counts them and compares them with
  the old database, `scripts/reconcile_mysql.py` checks that what each
  became is here and says what it said there). The bytes of a blob are an image of the bucket,
  named by an `images` row called `mysql-<table>-<id>-<column>`.
    - the user's own enumerations: `organization_types`, `person_types`,
  `relation_types`, `person_relation_types`, `devices`.
    - `person_relations`: one person's relation to another (`person_id`
  is `relation_type_id` of `other_id`).
    - link tables, named `<row>_<what it links to>`: `concert_companions`
  and `visit_companions` (who the user went with),
  `concert_performers`, `concert_groups`, `group_members`, `audio_course_lecturers`, `library_entry_authors`,
  `person_organizations`, `person_type_links`,
  `organization_relation_types`.

The Schema page (`schema.md`) shows the tables as the database has them.
The tables are kept by Alembic migrations: every change to them is one
numbered step in `scripts/migrations/versions/`, and the database
remembers which step it is at (its `alembic_version` table), so each runs
once. `scripts/migrate.sh` applies the ones the database lacks (`--local`
for the local sqlite file) and ends with one line saying what it did;
`scripts/migrate.sh --drift` only lists how the database differs from
what the models declare.

A city's region is a row of `regions` (one per name and country of an
account), which its cities point at: a city says it by name, the row is
made when a city first says it and goes with the last city that does;
`GET /api/regions` lists them with their cities.

An empty database is given every table when the app starts, and marked
as being at the newest step (`SCHEMA_REVISION` in `models.py`). A
database that has a step is never changed by the app: a version of the
code that needs a new table or column needs its migration run first. So
the order is:

- adding (a table, a column with a default): `scripts/migrate.sh`, then
  deploy;
- dropping what the new code no longer uses: deploy, then
  `scripts/migrate.sh` right after;
- a change that does both (regions: a table and a column added, the old
  text column dropped) is two steps: `scripts/migrate.sh --to 0003`,
  deploy, then `scripts/migrate.sh`. The images' move to the bucket was
  one of these: `--to 0042` copied the bytes there and let a row have
  none, the deploy brought the code that writes to the bucket, and 0043
  copied what the old code had added meanwhile and dropped the bytes
  from the table;
- a rename (0005: `user_id` became `owner_id`; 0047: the `locales` table
  became `languages`, and every `locale` column `language`) serves neither the old code
  nor the new in both orders: deploy, then `scripts/migrate.sh` at once.
  The site fails in between, so it is best split into an add and a drop
  where that moment matters.

A new step: change the models, run
`alembic -c scripts/migrations/alembic.ini revision --autogenerate -m "what changed"`
against a database that is at the head, read what it wrote, and put its
number in `SCHEMA_REVISION`. `tests/migrations_test.py` fails while the
models and the migrations disagree. It runs them on sqlite, which lets
through what PostgreSQL refuses (a column of true and false whose default
is written `0`: it is `sa.false()`), so a step is tried on PostgreSQL too. Try a step on a copy of the database
before running it on the real one.

The steps before Alembic are `scripts/history/migrate_legacy.sh`, kept
for a database that predates it: `scripts/migrate.sh` runs it for such a
database (tables, but no `alembic_version`) and then marks it as being
at the first step.

## Local development

```bash
uv sync
MYWORLD_DEV_LOGIN=1 python src/main.py
```

Runs the Flask dev server on port 8080 against a sqlite file in `db.gi/`.
With `MYWORLD_DEV_LOGIN=1` the landing page also offers a development
login by email, so no OAuth client is needed locally; the route is disabled
on Cloud Run regardless of the variable. Email sign-up works locally too:
off Cloud Run nothing is mailed, and the link is written to the server's
log instead. To test the real Google button locally, export
`GOOGLE_CLIENT_ID` and make sure `http://localhost:8080` is among the
client's authorized origins.

To develop against the real Cloud SQL instance, run the Cloud SQL Auth
Proxy and point `DATABASE_URL` at it:

```bash
cloud-sql-proxy "$(gcloud config get-value project):us-central1:myworld-db" &
DATABASE_URL="postgresql+pg8000://myworld:<password>@127.0.0.1:5432/myworld" python src/main.py
```

## People of the old database (migration 0050)

`people.ordinal` says which of several people of one name a person is, and
`external_ids` holds the ids a person has on other sites, each of a kind
(`external_kinds`) with when it was checked. Both are adds: migrate, then
deploy. `scripts/import_mysql.py --people` (stage 5 of `plan.md`) fills
them from the rows that landed; a kind of id that ids are of cannot be
deleted.

## Locations (migrations 0051 and 0052)

Where something was watched or heard was a text of its row; it is a row of
`locations` now, the account's own list (`GET /api/locations`, kept as
`/api/devices` is), which the five tables point to with `location_id`. A
row's JSON has `location` (`{id, name}`) and still says the name in
`listened_at` / `watched_at`; a request names it by `location_id`, or by
that text, which makes the location the first time it is named. Devices
have a `slug` and say what they play (`is_video`, `is_audio`, `is_text`,
`is_browser`); a location has a `slug` and `is_video`.

The change is in two steps around the deploy:

```sh
scripts/migrate.sh --to 0051   # locations, location_id, every text made a location
gcloud_deploy.sh               # the code that reads and writes locations
scripts/migrate.sh             # 0052: the text columns go
```

`scripts/import_mysql.py --locations` (stage 6 of `plan.md`) brings the
old database's locations and devices.

## Films of the old database (migration 0053)

All adds: migrate, then deploy. A film has `minutes` and its other titles
(`film_titles`, shared as the film is; `titles` in its JSON, a list, sent
as a list or one a line). What an account's people did in a film is a row
of `credits` (role, person, film, when checked) and how the account knows
it saw a film a row of `evidence`; a film's JSON says them as `credits`
(`[{id, name, role}]`) and `known_by`. A watch has `remark`, `language`,
`tickets` and when its review was written (`reviewed`, the day where the
watch was). `scripts/import_mysql.py --films` (stage 7 of `plan.md`)
fills all of it from the rows that landed; only an admin runs it, films
being shared.

## Clips, audio courses and audio books of the old database (migrations 0054 and 0055)

All adds: migrate, then deploy. A YouTube video watched again is another
row, so a video is no longer once per account (its unique constraint is a
plain index now); a video gets who watched it with the user
(`youtube_video_companions`), when its review was written, its language
and a remark. An audio course gets how long it runs, its bytes and parts,
its language and when its review was written, its files (`media_files`),
its ids on other sites (`external_ids.audio_course_id`) and who made it: a
credit can be an organization's (`credits.organization_id`; `person_id`
is no longer required) and of an audio course. 0055 does the same for
audio books: a version's bytes and language, a listen's language and
remark, credits of a book (author, translator, publisher) or of a version
(narrator, producer), ids and files. `scripts/import_mysql.py --youtube`,
`--courses` and `--books` (stages 8 to 10 of `plan.md`) fill them.

## Books, the activity log and the smaller sets of the old database (migrations 0056 to 0058)

All adds: migrate, then deploy. 0056: a work of the library gets its
page on the web (an article's address), a reading where and on what it
was read (`location_id`, `device_id`), and an id on another site can be
of a work of the library. 0057: `activities` and `activity_log`, each time
one was done (the Activities page). 0058: `music_plays`, `taught_courses`,
`graphs` and `graph_points`, `colors`, `calendars` and `backups`, a page
each. `scripts/import_mysql.py --library`, `--activities` and `--smaller`
(stages 11 to 13) fill them.

## Talks and video courses (migration 0059)

All adds: migrate, then deploy. `audio_courses.video` marks a course that
was watched, not heard; `talks` (the Talks page) holds a TED or
conference talk, a lecture, a show or an essay heard, with its credits
(`credits.talk_id`), ids on other sites (`external_ids.talk_id`) and
files (`media_files.talk_id`). `scripts/import_mysql.py --last` (stage 14)
fills them.

## Every value of the old database (migration 0060)

All adds: migrate, then deploy. A work gets how long it runs in seconds
(`seconds`, beside `minutes`) and when its name, other titles, length and
size were last refreshed (`name_checked_utcz`, `titles_checked_utcz`,
`length_checked_utcz`, `size_checked_utcz`); a clip its `size`, a film
its `parts`, an audio book version its own `title`, an audio course a
`remark`, a reading when it was finished and its review written
(`read_utcz`, `reviewed_utcz`), a language its ISO 639-2 name
(`iso_name`). New tables: `honorifics` (a title and what it means,
shared) and `tag_groups` (the account's; `tag_group_id` on
`audio_courses`, `audio_book_listens` and `talks`).
`scripts/import_mysql.py --every` fills them, and
`scripts/audit_mysql.py` checks that every value of the old database is in
a table of ours.

## Heavy work on the live database: the ops job

Anything that makes many statements against the live database (an import,
a migration, a script that fixes rows) is run in the ops job, beside the
database, and not from a desk through the Cloud SQL proxy: a statement
there costs a millisecond, and through the proxy a round trip of some 150,
which made a stage of the old database's import take ten minutes instead
of seconds.

```sh
scripts/cloud_run.sh scripts/import_mysql.py --landed --email me@example.com --films --dry-run
scripts/cloud_run.sh --file dump.sql.gz --out results scripts/some_script.py
scripts/migrate.sh              # the migrations, in the job
```

- `scripts/cloud_run.sh SCRIPT [ARGUMENT...]` runs a script of `scripts/`
  in the job `myworld-ops` (`gcp_ops_job` in `.gcp.conf`), prints what it
  printed and ends with its exit code.
- The job runs the code of the commit the script is run at. When it was
  built from another commit its image is built first, from
  `Dockerfile.ops` (the site's image, the scripts, and the `ops`
  dependency group: Alembic and PyMySQL), by Cloud Build, a few minutes;
  the site is not touched, so a migration that must precede a deploy can.
  A commit that changes none of the code (a document) builds nothing, and
  a run that needs no build takes about a minute. Only committed code is
  run.
- Files: `--file PATH` (any number) puts a file in the ops bucket
  (`gcp_ops_bucket`: private, emptied after a month;
  `scripts/ops_bucket_setup.sh` makes it, once) and the script finds it in
  the folder the environment names as `OPS_IN`. What the script writes
  into the folder `OPS_OUT` comes back into `--out DIRECTORY`.
  `scripts/job_files.py` says what files a run was sent, each with its
  size and SHA-256: for checking that a file arrived whole.
- The importer of the old database reads MySQL, which the job has not:
  `--landed` makes it read the rows that landed instead, which is all the
  stages after the first need. Landing itself, and
  `scripts/check_mysql_import.py` and `scripts/reconcile_mysql.py`
  against MySQL, are still run from where the MySQL server is, through the
  proxy (`scripts/with_cloud_db.sh`).
- `scripts/migrate.sh --proxy` is the old way, for when the job cannot be
  used.
