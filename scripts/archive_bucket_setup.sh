#!/bin/bash -eu

# One-time setup of the bucket archives are kept in, driven by .gcp.conf
# (gcp_archive_bucket). An archive is something kept whole and for good,
# and read by nobody but the project's owner: the dump of the old MySQL
# database (plan.md, stage 0) is the first. Safe to re-run: every step sets
# what is to be, whatever was there.
#
#   - the bucket, in the service's region, with uniform access: what may be
#     done is said for the whole bucket, here, and not object by object
#   - nothing in it can be made public, whatever is granted later (public
#     access prevention). Unlike the images' bucket, nobody fetches from it
#     by name, and the service account has no right on it.
#   - an object that is written over or deleted is kept as an older version
#     (versioning), so an archive is not lost to a second upload of its name
#
# Archives are written and read with the credentials of whoever runs
# gcloud, never by the app.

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

bucket="gs://${gcp_archive_bucket}"

echo "== bucket ${bucket}"
if ! gcloud storage buckets describe "${bucket}" > /dev/null 2>&1
then
	gcloud storage buckets create "${bucket}" \
		--location "${gcp_region}" \
		--uniform-bucket-level-access \
		--public-access-prevention
fi

echo "== nothing in it can be made public, and older versions are kept"
gcloud storage buckets update "${bucket}" \
	--uniform-bucket-level-access \
	--public-access-prevention \
	--versioning > /dev/null
echo "set public access prevention and versioning on ${bucket}"

echo "== done"
