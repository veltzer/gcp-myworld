#!/bin/bash
# Schema migrations, kept by Alembic: every change to the tables is one
# numbered step in scripts/migrations/versions/, and the database remembers
# which it is at (its alembic_version table), so each step runs once. Safe
# and cheap to run any time: it ends with one line saying what was done.
#
#   scripts/migrate.sh          the Cloud SQL database from .gcp.conf, and the
#                               bucket of its images, in the ops job
#                               (scripts/cloud_run.sh): beside the database,
#                               with the code of the commit this is run at,
#                               so a step that must precede a deploy can
#   scripts/migrate.sh --proxy  the same database from this machine, through
#                               the Cloud SQL proxy (scripts/with_cloud.sh):
#                               the old way, a round trip a statement; for
#                               when the job cannot be used
#   scripts/migrate.sh --local  the local sqlite file (db.gi/myworld.sqlite or DATABASE_URL)
#   scripts/migrate.sh [--proxy|--local] --drift   only say how the database differs from the models
#   scripts/migrate.sh [--proxy|--local] --to 0003 stop at that step: when a change adds
#                               before the deploy and drops after it, the steps
#                               that add are run first, and the rest after the deploy
#
# A new step: change the models, then
#   alembic -c scripts/migrations/alembic.ini revision --autogenerate -m "what changed"
# against a database that is at the head, read what it wrote, and put its
# number in SCHEMA_REVISION (src/myworld/models.py). tests/migrations_test.py
# fails while the models and the migrations disagree.
#
# A database from before Alembic (tables, but no alembic_version) is first
# brought up to the first migration by scripts/history/migrate_legacy.sh,
# the script this replaced, and then marked as being there.
set -euo pipefail

cd "$(dirname "${0}")/.."

run=(scripts/cloud_run.sh)
where="job"
legacy=()
step="upgrade"
target=()
expect_target=""
for argument in "$@"
do
	if [[ -n "${expect_target}" ]]
	then
		target=("${argument}")
		expect_target=""
		continue
	fi
	case "${argument}" in
		--to)
			expect_target="yes"
			;;
		--local)
			run=()
			where="local"
			legacy=(--local)
			;;
		--proxy)
			run=(scripts/with_cloud.sh)
			where="proxy"
			;;
		--drift)
			step="drift"
			;;
		*)
			echo "usage: ${0} [--proxy|--local] [--drift] [--to REVISION]" >&2
			exit 2
			;;
	esac
done

# the job starts in half a minute, so it is not asked where the database is first: the live one is long
# past the legacy script, which only a database from before the migrations needs
state="kept"
if [[ "${where}" != "job" ]]
then
	state="$("${run[@]}" scripts/migrations/run.py state)"
fi
if [[ "${step}" == "drift" ]]
then
	"${run[@]}" scripts/migrations/run.py drift
elif [[ "${state}" == "legacy" ]]
then
	scripts/history/migrate_legacy.sh "${legacy[@]}"
	"${run[@]}" scripts/migrations/run.py baseline
else
	"${run[@]}" scripts/migrations/run.py upgrade "${target[@]}"
fi
