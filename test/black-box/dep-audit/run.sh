#!/bin/bash -e
source "$(dirname "$0")/../../test-lib.sh" "../../.."

# The audit trails of the dependencies must be accessible from within the
# step scripts via BOB_DEP_AUDITS/BOB_ALL_AUDITS. This must work with and
# without a sandbox. In a sandbox the audit files are not part of the
# mounted workspaces and have to be mounted explicitly.

cleanup

run_bob dev root
