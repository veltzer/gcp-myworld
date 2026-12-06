#!/bin/bash -eu

# Run a command against what the live site has, both halves of it: the Cloud
# SQL database (scripts/with_cloud_db.sh, which sets DATABASE_URL) and the
# bucket of the images (BUCKET, gcp_bucket in .gcp.conf). The two go
# together: the rows of a database name the images of its own storage, so
# whatever reads or writes images is run through this, never through
# with_cloud_db.sh alone (myworld.storage would refuse: no BUCKET).
#
# The bucket is written with your own credentials, the application default
# ones: gcloud auth application-default login, once. Those name a project of
# their own to count the requests against, whichever was current at that
# login, and Cloud Storage refuses a write counted against a project with no
# billing: GOOGLE_CLOUD_QUOTA_PROJECT says it is this site's.
#
#   scripts/with_cloud.sh COMMAND [ARGUMENT...]

set -o pipefail

cd "$(dirname "${0}")/.."

# shellcheck source=.gcp.conf
source .gcp.conf

BUCKET="${gcp_bucket}" GOOGLE_CLOUD_PROJECT="${gcp_project}" GOOGLE_CLOUD_QUOTA_PROJECT="${gcp_project}" exec scripts/with_cloud_db.sh "$@"
