#!/bin/bash -eu

# Run one of the scripts of scripts/ beside the live database, in the ops
# job (gcp_ops_job in .gcp.conf), and print what it printed. This is how
# imports, migrations and anything else that makes many statements are run
# against the live site: there a statement costs a millisecond, where a
# round trip from a desk through the Cloud SQL proxy costs 150, so a stage
# of the old database that takes ten minutes through the proxy takes
# seconds here.
#
#   scripts/cloud_run.sh [--file PATH]... [--out DIRECTORY] SCRIPT [ARGUMENT...]
#
#   scripts/cloud_run.sh scripts/import_mysql.py --landed --email me@example.com --films --dry-run
#   scripts/cloud_run.sh scripts/migrations/run.py upgrade
#   scripts/cloud_run.sh --file dump.sql.gz --out results scripts/some_script.py
#
# The job runs the code of this commit, not the site's: when the job was
# built from another commit its image is built again from this one first
# (Cloud Build, from Dockerfile.ops, a few minutes), without touching the
# site, so a migration that must precede a deploy can. A commit that
# changes none of the code (a document) builds nothing. Only committed code
# is run, as with gcloud_deploy.sh.
#
# Files: each --file is put in the ops bucket (gcp_ops_bucket; private,
# emptied after a month, scripts/ops_bucket_setup.sh makes it) and the
# script finds them in the folder the environment names as OPS_IN. What it
# writes into the folder OPS_OUT comes back into --out DIRECTORY. The
# script's exit code is this script's.

set -o pipefail

usage() {
	echo "usage: ${0} [--file PATH]... [--out DIRECTORY] SCRIPT [ARGUMENT...]" >&2
	exit 2
}

files=()
out=""
while [[ "$#" -gt 0 ]]
do
	case "${1}" in
		--file)
			[[ "$#" -ge 2 ]] || usage
			files+=("${2}")
			shift 2
			;;
		--out)
			[[ "$#" -ge 2 ]] || usage
			out="${2}"
			shift 2
			;;
		-*)
			usage
			;;
		*)
			break
			;;
	esac
done
[[ "$#" -ge 1 ]] || usage
# the paths are of where this was called from, which is left below: they are made whole here
sent=()
for file in "${files[@]}"
do
	if [[ ! -f "${file}" || ! -r "${file}" ]]
	then
		echo "${0}: cannot read the file ${file}" >&2
		exit 2
	fi
	whole="$(realpath "${file}")"
	sent+=("${whole}")
done
if [[ -n "${out}" ]]
then
	out="$(realpath --canonicalize-missing "${out}")"
fi

cd "$(dirname "${0}")/.."

if [[ ! -f "${1}" || "${1}" != scripts/* ]]
then
	echo "${0}: ${1} is not a script of scripts/ (name it from the root of the repository: scripts/...)" >&2
	exit 2
fi

gcp_ops_job_args=()
# shellcheck source=.gcp.conf
source .gcp.conf
export CLOUDSDK_ACTIVE_CONFIG_NAME="${gcp_project}"

log="$(mktemp)"
trap 'rm -f "${log}"' EXIT

# the job is this commit's code: built again when what its image is made of (CODE) differs from what it was built
# from. That is named by the trees of the commit, so a commit that changes none of it (a document) builds nothing;
# and what is run is what is committed, so those paths have no uncommitted change
CODE=(src scripts pyproject.toml uv.lock Dockerfile.ops cloudbuild.ops.yaml .gcloudignore.ops .gcloudignore)
porcelain="$(git status --porcelain -- "${CODE[@]}")"
if [[ -n "${porcelain}" ]]
then
	echo "${0}: the job runs committed code, and these have uncommitted changes; commit them first:" >&2
	git status --short -- "${CODE[@]}" >&2
	exit 1
fi
trees="$(git ls-tree HEAD -- "${CODE[@]}")"
code="$(sha1sum <<< "${trees}")"
code="${code:0:12}"
built="$(gcloud run jobs describe "${gcp_ops_job}" --region "${gcp_region}" --format 'value(metadata.labels.code)' 2> /dev/null || true)"
if [[ "${built}" != "${code}" ]]
then
	commit="$(git rev-parse --short=12 HEAD)"
	echo "== building ${gcp_ops_job} from ${commit} (code ${code}; it was ${built:-not there})" >&2
	deploy_date="$(date --utc --iso-8601=seconds)"
	git_describe="$(git describe --always --dirty --tags)"
	jq -n \
		--arg deploy_date "${deploy_date}" \
		--arg git_describe "${git_describe}" \
		'{deploy_date: $deploy_date, git_describe: $git_describe}' > build_info.json
	image="${gcp_region}-docker.pkg.dev/${gcp_project}/cloud-run-source-deploy/${gcp_ops_job}:${commit}"
	if ! gcloud builds submit . \
		--config cloudbuild.ops.yaml \
		--ignore-file .gcloudignore.ops \
		--substitutions "_IMAGE=${image}" \
		--quiet > "${log}" 2>&1 \
		|| ! gcloud run jobs deploy "${gcp_ops_job}" \
			--image "${image}" \
			--region "${gcp_region}" \
			--labels "commit=${commit},code=${code}" \
			--quiet \
			"${gcp_ops_job_args[@]}" >> "${log}" 2>&1
	then
		cat "${log}" >&2
		echo "${0}: the job could not be built" >&2
		exit 1
	fi
fi

run="$(date --utc +%Y%m%dT%H%M%SZ)-${RANDOM}"
place="gs://${gcp_ops_bucket}/runs/${run}"
for file in "${sent[@]}"
do
	gcloud storage cp "${file}" "${place}/in/" > "${log}" 2>&1 || { cat "${log}" >&2; exit 1; }
done

argv="$(python -c 'import base64, json, sys; print(base64.b64encode(json.dumps(sys.argv[1:]).encode()).decode())' "$@")"
executed=0
gcloud run jobs execute "${gcp_ops_job}" \
	--region "${gcp_region}" \
	--update-env-vars "OPS_RUN=${run},OPS_BUCKET=${gcp_ops_bucket},OPS_ARGV=${argv}" \
	--wait > "${log}" 2>&1 || executed="$?"

# what it printed, and how it ended: the job keeps both
if ! gcloud storage cat "${place}/out/output.txt" 2> /dev/null
then
	cat "${log}" >&2
	echo "${0}: the run kept no output: it did not get as far as the script (see the job's log in the console)" >&2
	exit 1
fi
status="$(gcloud storage cat "${place}/out/status" 2> /dev/null || echo 1)"
if [[ -n "${out}" ]]
then
	mkdir -p "${out}"
	gcloud storage cp --recursive "${place}/out/*" "${out}/" > "${log}" 2>&1 || { cat "${log}" >&2; exit 1; }
fi
if [[ "${status}" == "0" && "${executed}" != "0" ]]
then
	cat "${log}" >&2
	exit "${executed}"
fi
exit "${status}"
