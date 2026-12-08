#!/bin/bash -eu

# One-time setup of the bucket the ops job keeps the files of its runs in,
# driven by .gcp.conf (gcp_ops_bucket): what scripts/cloud_run.sh sends
# with a run (runs/<run>/in/) and what the run leaves (runs/<run>/out/: its
# output, its exit code, the files it wrote). Safe to re-run: every step
# sets what is to be, whatever was there.
#
#   - the bucket, in the service's region, with uniform access
#   - nothing in it can be made public (public access prevention): it may
#     hold a dump of a database
#   - the service account, which the job runs as, reads and writes the
#     objects; whoever runs gcloud does with their own credentials
#   - an object is deleted a month after it was written: a run's files are
#     for the run, and what is to be kept belongs in the archive bucket

set -o pipefail

if [[ "$#" -ne 0 ]]
then
	echo "$0: this script takes no arguments" >&2
	exit 1
fi

cd "$(dirname "${0}")/.."

# shellcheck source=.gcp.conf
source .gcp.conf
export CLOUDSDK_ACTIVE_CONFIG_NAME="${gcp_project}"

bucket="gs://${gcp_ops_bucket}"

echo "== bucket ${bucket}"
if ! gcloud storage buckets describe "${bucket}" > /dev/null 2>&1
then
	gcloud storage buckets create "${bucket}" \
		--location "${gcp_region}" \
		--uniform-bucket-level-access \
		--public-access-prevention
fi

echo "== nothing in it can be made public, and an object goes after a month"
lifecycle="$(mktemp)"
trap 'rm -f "${lifecycle}"' EXIT
echo '{"rule": [{"action": {"type": "Delete"}, "condition": {"age": 30}}]}' > "${lifecycle}"
gcloud storage buckets update "${bucket}" \
	--uniform-bucket-level-access \
	--public-access-prevention \
	--lifecycle-file "${lifecycle}" > /dev/null
echo "set public access prevention and a 30 day lifecycle on ${bucket}"

echo "== the service account, which the job runs as, keeps the objects"
gcloud storage buckets add-iam-policy-binding "${bucket}" \
	--member "serviceAccount:${gcp_service_account}" \
	--role roles/storage.objectAdmin \
	--quiet > /dev/null
echo "granted roles/storage.objectAdmin on ${bucket} to ${gcp_service_account}"

echo "== done"
