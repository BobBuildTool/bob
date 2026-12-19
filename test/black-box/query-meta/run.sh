#!/bin/bash -e
#
#  Test query-meta with variant dependent metaEnvironment variables.
#
source "$(dirname "$0")/../../test-lib.sh" "../../.."
cleanup

# Only the selected package is shown
expect_output "root LICENSE=MIT" run_bob query-meta root

# Meta variables are substituted and conditional. Each distinct set of
# variables of a package is shown only once.
expect_output "root LICENSE=MIT
lib LICENSE=GPL-a
lib LICENSE=GPL-b
lib EXTRA=only-b
lib LICENSE=GPL-c" \
	run_bob query-meta -r root
