#!/bin/bash -e
#
#  Test the output formats of query-scm and the recursive traversal of
#  dependencies.
#
source "$(dirname "$0")/../../test-lib.sh" "../../.."
cleanup

tmpDir=$(mktemp -d)
trap 'rm -rf "${tmpDir}"' EXIT

# Recipe paths are native paths
if is_win32; then
	PYTHON=python
	ROOT_RECIPE='recipes\root.yaml'
else
	PYTHON=python3
	ROOT_RECIPE=recipes/root.yaml
fi

# ----------------------------------------------------------------------------
# Package selection and recursion
# ----------------------------------------------------------------------------

# Only the SCMs of the selected package are shown. The lib package has a tag
# but no branch, so the default git template ends with an empty field.
expect_output "git root src https://example.com/root.git main
url root dl/foo-1.0.tar.gz https://example.com/foo-1.0.tar.gz" \
	run_bob query-scm root
expect_output "git root/lib lib https://example.com/lib.git " \
	run_bob query-scm root/lib

# Packages without SCMs produce no output in any format
expect_output "" run_bob query-scm noscm
expect_output "" run_bob query-scm --format flat noscm
expect_output "[]" run_bob query-scm --format json noscm
expect_output "[]" run_bob query-scm --format yaml noscm

# ----------------------------------------------------------------------------
# Templated format
# ----------------------------------------------------------------------------

# Templates may contain '=' and escaped braces, missing keys use the default.
# Other SCM types keep their default template.
expect_output "url=https://example.com/root.git tag=? {x}
url root dl/foo-1.0.tar.gz https://example.com/foo-1.0.tar.gz" \
	run_bob query-scm -f 'git=url={url} tag={tag} {{x}}' --default '?' root

# The last template of an SCM type wins
expect_output "root/app/lib refs/tags/v1.0" \
	run_bob query-scm -f 'git={url}' -f 'git={package} {rev}' root/app/lib

# Malformed templates are usage errors
expect_fail --code=2 run_bob query-scm -f 'git' root
expect_fail --code=2 run_bob query-scm -f 'git={url' root
expect_fail --code=2 run_bob query-scm -f 'git=url}' root

# Templates that fail to format are a regular error
expect_fail run_bob query-scm -f 'git={}' root
expect_fail run_bob query-scm -f 'git={url.foo}' root

# ----------------------------------------------------------------------------
# Flat format
# ----------------------------------------------------------------------------

run_bob query-scm -r --format flat root > "${tmpDir}/flat.txt"
# Python on native Windows writes CRLF line endings
sed -i 's/\r$//' "${tmpDir}/flat.txt"

# One section per SCM, counted per package
expect_equal "$(grep '^\[' "${tmpDir}/flat.txt")" "[root#0]
[root#1]
[root/app#0]
[root/app/lib#0]"

# Simple properties, nested values are flattened, sorted by key
expect_equal "$(sed -n '/^\[root#0\]/,/^$/p' "${tmpDir}/flat.txt" | grep -E '^(dir|package|patches|recipe|scm|url)')" \
"dir=src
package=root
patches[0].digestSHA1=47943540707ca0d296ae8a7ccaeb6afdb8817731
patches[0].file=fix.patch
patches[0].strip=1
recipe=${ROOT_RECIPE}
scm=git
url=https://example.com/root.git"

# Unset properties and internal keys are not shown
if sed -n '/^\[root#0\]/,/^$/p' "${tmpDir}/flat.txt" | grep -qE '^(tag|commit)=' ; then
	die "Unset properties shown in flat format"
fi
if grep -q '__' "${tmpDir}/flat.txt" ; then
	die "Internal properties shown in flat format"
fi

# ----------------------------------------------------------------------------
# JSON and YAML formats
# ----------------------------------------------------------------------------

run_bob query-scm -r --format json root > "${tmpDir}/scm.json"
run_bob query-scm -r --format yaml root > "${tmpDir}/scm.yaml"

# Both formats hold the same data
$PYTHON - "${tmpDir}/scm.json" "${tmpDir}/scm.yaml" <<'EOF'
import json, os, sys, yaml

with open(sys.argv[1]) as f:
    j = json.load(f)
with open(sys.argv[2]) as f:
    y = yaml.load(f, Loader=yaml.SafeLoader)
assert j == y, (j, y)

assert [ (s["package"], s["scm"]) for s in j ] == [
    ("root", "git"), ("root", "url"), ("root/app", "svn"),
    ("root/app/lib", "git") ], j

root, url, app, lib = j
assert root["dir"] == "src"
assert root["branch"] == "main"
assert root["rev"] == "refs/heads/main"
assert root["overridden"] is False
assert root["recipe"] == os.path.join("recipes", "root.yaml")
assert root["patches"] == [{
    "file" : "fix.patch",
    "strip" : 1,
    "digestSHA1" : "47943540707ca0d296ae8a7ccaeb6afdb8817731",
}], root["patches"]
assert "tag" not in root
assert url["fileName"] == "foo-1.0.tar.gz"
assert url["dir"] == "dl"
assert app["revision"] == 42
assert app["url"] == "https://example.com/svn/app/trunk"
assert lib["tag"] == "v1.0"
assert lib["rev"] == "refs/tags/v1.0"
assert "branch" not in lib

def noInternalKeys(d):
    if isinstance(d, dict):
        for k, v in d.items():
            assert not k.startswith("__"), k
            noInternalKeys(v)
    elif isinstance(d, list):
        for i in d: noInternalKeys(i)
noInternalKeys(j)
EOF
