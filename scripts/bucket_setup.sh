#!/bin/bash -eu

# One-time setup of the bucket the images are kept in (src/myworld/storage.py),
# driven by .gcp.conf (gcp_bucket). Safe to re-run: every step sets what is
# to be, whatever was there.
#
#   - the bucket, in the service's region, with uniform access: what may be
#     done is said for the whole bucket, here, and not object by object
#   - anyone may fetch an object by its name, and nobody may list them
#     (roles/storage.legacyObjectReader, which is objects.get alone). The
#     browser fetches an image from the bucket itself, at the address the
#     app gives it; a name is the hash of the image, so it cannot be guessed.
#   - the service account, which the service and the import job run as,
#     keeps the bucket's objects (roles/storage.objectAdmin, on this bucket
#     alone): uploads and imports add images, and an image nothing shows
#     any more is deleted.
#
# The scripts that add images (scripts/import_world.py, scripts/fetch_pictures.py)
# write with the credentials of whoever runs them (scripts/with_cloud.sh).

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

bucket="gs://${gcp_bucket}"

echo "== bucket ${bucket}"
if ! gcloud storage buckets describe "${bucket}" > /dev/null 2>&1
then
	gcloud storage buckets create "${bucket}" \
		--location "${gcp_region}" \
		--uniform-bucket-level-access
fi

echo "== anyone may fetch an object by its name"
gcloud storage buckets add-iam-policy-binding "${bucket}" \
	--member allUsers \
	--role roles/storage.legacyObjectReader \
	--quiet > /dev/null
echo "granted roles/storage.legacyObjectReader on ${bucket} to allUsers"

echo "== the service account keeps the objects"
gcloud storage buckets add-iam-policy-binding "${bucket}" \
	--member "serviceAccount:${gcp_service_account}" \
	--role roles/storage.objectAdmin \
	--quiet > /dev/null
echo "granted roles/storage.objectAdmin on ${bucket} to ${gcp_service_account}"

echo "== done"
