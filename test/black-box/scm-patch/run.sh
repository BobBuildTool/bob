#!/bin/bash -e
#
# Exercise the recovery of SCM patch overlays through real checkouts, the
# checkout state and the recipe cache. Every test case has its own root
# recipe. The test modifies the patches, so it works on a copy of the project.
#
source "$(dirname "$0")/../../test-lib.sh" "../../.."

cleanup
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# The upstream sources: a git repository and an equivalent tarball. The
# "pristine" and "breaking" branches are changed during the test.
repo="$tmp/repo"
mkdir -p "$repo"
pushd "$repo" >/dev/null
git init -q -b master .
git config user.email "bob@bob.bob"
git config user.name test
# The patches must match the line endings of the checkout
echo "* -text" > .gitattributes
echo old > message
echo old > second
# Ignore the nested SCM of the "status" case
echo /sub/ > .gitignore
git add .gitattributes .gitignore message second
git commit -q -m base
commit=$(git rev-parse HEAD)
tar -cf "$tmp/source.tar" message second
git branch breaking
git checkout -q -b pristine
printf 'old\nmiddle\nend\n' > message
git commit -q -am multi-line
popd >/dev/null

# An equivalent svn repository. The svnadmin command does not work on MSYS.
svn_url=
if ! is_msys ; then
	svnadmin create "$tmp/svnroot"
	svn_url="$(file_url "$tmp/svnroot")"
	mkdir "$tmp/svnsrc"
	echo old > "$tmp/svnsrc/message"
	echo old > "$tmp/svnsrc/second"
	svn import -q -m init "$tmp/svnsrc" "$svn_url"
fi

prj="$tmp/prj"
mkdir -p "$prj"
cp -r classes conf import recipes default.yaml override.patch "$prj/"

cat >"$tmp/prj/test-fixture.yaml" <<EOF
environment:
    REPO_URL: "$(file_url "$repo")"
    REPO_COMMIT: "$commit"
    ARCHIVE_URL: "$(file_url "$tmp/source.tar")"
    ARCHIVE_SHA256: "$(sha256sum "$tmp/source.tar" | cut -d' ' -f1)"
    SVN_URL: "$svn_url"
EOF

checkout()
{
	run_bob -C "$prj" dev --checkout-only "$@"
}

ws()
{
	echo "$prj/dev/src/$1/1/workspace"
}

expect_content()
{
	expect_output "$1" cat "$2"
}

# expect_status FLAGS PACKAGE DIR
expect_status()
{
	local dir="${3//\//[/\\\\]}"
	local out=$(run_bob -C "$prj" status -vv "$2")
	local flags=$(sed -n -e "s/^ *STATUS \([^ ]*\) .*workspace[/\\]$dir\$/\1/p" <<<"$out")
	[[ $flags == "$1" ]] || die "Unexpected status of $2/$3: '$flags'" $'\n' "$out"
}

# expect_audit "DIRTY MODIFIED" PACKAGE DIR
expect_audit()
{
	expect_output "$1" ./audit.py "$prj/dev/src/$2/1/audit.json.gz" "$3"
}

# upstream BRANCH FILE CONTENT
upstream()
{
	git -C "$repo" checkout -q "$1"
	printf "$3" > "$repo/$2"
	git -C "$repo" commit -q -am "update $2"
}

# Conditional entries skip path substitution and expansion when disabled.
cat >"$prj/recipes/conditional.yaml" <<'EOF'
inherit: [case]
root: True
checkoutSCM:
    scm: git
    url: "${REPO_URL}"
    commit: "${REPO_COMMIT}"
    dir: src
    patches:
        - file: stack/first.patch
          if: !expr '"${ENABLE_PATCH}" == "1"'
        - file: "${UNDEFINED_PATCH_PATH}"
          if: "false"
        - files: missing/*.patch
          if: "false"
        - series: missing/series
          if: "false"
EOF
checkout -D ENABLE_PATCH=0 conditional
expect_content old "$(ws conditional)/src/message"
checkout -D ENABLE_PATCH=1 conditional
expect_content first "$(ws conditional)/src/message"
checkout -D ENABLE_PATCH=0 conditional
expect_content old "$(ws conditional)/src/message"

# A failed patch stack leaves the pristine sources behind. The corrected patch
# is applied on the retained checkout.
for i in stack-git stack-url ; do
	expect_fail checkout $i
	expect_content old "$(ws $i)/src/message"
done
cp updates/stack-second.patch "$prj/recipes/stack/second.patch"
for i in stack-git stack-url ; do
	checkout $i
	expect_content first "$(ws $i)/src/message"
	expect_content second "$(ws $i)/src/second"
	expect_not_exist "$(ws $i)/../attic"
	checkout $i
done

# Native Windows cannot run a script in place of "patch.exe".
if ! is_win32 ; then
	# A fake "patch" that fails after the successful dry-run, like on a write
	# error. It does not modify anything. This leaves an unknown patch state.
	mkdir -p "$tmp/bin"
	cat > "$tmp/bin/patch" <<EOF
#!/bin/bash
[[ " \$* " == *" --dry-run "* ]] && exec "$(type -P patch)" "\$@"
echo "patch: **** simulated write error" >&2
exit 2
EOF
	chmod +x "$tmp/bin/patch"

	# An unknown patch state is not touched if the patches did not change. It
	# requires a clean checkout.
	w="$(ws unknown-clean)"
	out=$(PATH="$tmp/bin:$PATH" expect_fail checkout unknown-clean)
	[[ $out == *"after successful dry-run"* ]] || die "Unexpected output: $out"
	out=$(expect_fail checkout unknown-clean)
	[[ $out == *"Unknown state of the patches"* ]] || die "Unexpected output: $out"
	expect_content old "$w/src/message"
	checkout unknown-clean --clean-checkout
	expect_content patched "$w/src/message"
	saved=( "$w/../attic/"*/message )
	expect_content old "${saved[0]}"

	# An unknown patch state is moved to the attic if the patches changed.
	w="$(ws unknown-attic)"
	out=$(PATH="$tmp/bin:$PATH" expect_fail checkout unknown-attic)
	[[ $out == *"after successful dry-run"* ]] || die "Unexpected output: $out"
	cp updates/unknown-attic.patch "$prj/recipes/unknown-attic.patch"
	checkout unknown-attic
	expect_content fixed "$w/src/message"
	saved=( "$w/../attic/"*/message )
	expect_content old "${saved[0]}"
fi

# Reordering a series must invalidate the recipe cache.
checkout series
expect_content second "$(ws series)/src/message"
cp updates/series "$prj/recipes/series/series"
out=$(expect_fail checkout series)
[[ $out == *second.patch* ]] || die "Unexpected output: $out"

# A new file that matches a patch glob must invalidate the recipe cache.
checkout glob
expect_content first "$(ws glob)/src/message"
cp updates/glob-fix-2.patch "$prj/recipes/glob/fix-2.patch"
checkout glob
expect_content second "$(ws glob)/src/message"

# Patches of scmOverrides are relative to their file. They are tracked too,
# both from default.yaml and from user configuration files.
checkout override
expect_content first "$(ws override)/override/message"
cp updates/override.patch "$prj/override.patch"
checkout override
expect_content second "$(ws override)/override/message"
checkout override -c conf/local
expect_content local "$(ws override)/override/message"
cp updates/local.patch "$prj/conf/local.patch"
checkout override -c conf/local
expect_content other "$(ws override)/override/message"

# Patches of scmOverrides can be conditional too. Disabled entries are not
# substituted.
cat >"$prj/conf/conditional.yaml" <<'EOF'
scmOverrides:
    - match: {scm: git, dir: override}
      set:
        patches:
            - file: local.patch
              if: !expr '"${ENABLE_PATCH}" == "1"'
            - file: "${UNDEFINED_PATCH_PATH}"
              if: "false"
EOF
checkout override -c conf/conditional -D ENABLE_PATCH=1
expect_content other "$(ws override)/override/message"
checkout override -c conf/conditional -D ENABLE_PATCH=0
expect_content old "$(ws override)/override/message"

# A changed checkoutScript is run again, even if the SCM is unchanged.
checkout script
expect_content first "$(ws script)/stamp"
sed -i -e 's/echo first/echo second/' "$prj/recipes/script.yaml"
checkout script
expect_content second "$(ws script)/stamp"

# A git branch is updated on the pristine sources. A plain fast-forward would
# refuse to overwrite the patched file.
checkout branch
w="$(ws branch)"
expect_content "$(printf 'patched\nmiddle\nend')" "$w/src/message"
# Nothing changed upstream: the patched checkout is left alone.
touch -r "$w/src/message" "$tmp/stamp"
checkout branch
expect_equal "$(find "$w/src/message" -newer "$tmp/stamp")" ""
upstream pristine message 'old\nmiddle\nupstream\n'
checkout branch
expect_content "$(printf 'patched\nmiddle\nupstream')" "$w/src/message"
expect_not_exist "$w/../attic"

# The import SCM is repeated on the pristine sources.
checkout import
w="$(ws import)"
expect_content patched "$w/src/message"
echo changed > "$prj/import/second"
checkout import
expect_content patched "$w/src/message"
expect_content changed "$w/src/second"
expect_not_exist "$w/../attic"

# If an upstream change breaks a patch, the update fails with the pristine
# sources. Once fixed upstream, the patch is applied again in place.
checkout breaking
w="$(ws breaking)"
upstream breaking message 'conflict\n'
expect_fail checkout breaking
expect_content conflict "$w/src/message"
upstream breaking message 'old\n'
checkout breaking
expect_content patched "$w/src/message"
expect_not_exist "$w/../attic"

# Cleanly applied patches are not a modification. Nested SCMs, here ignored by
# the outer git repository, are not considered.
checkout status
w="$(ws status)"
expect_content patched "$w/src/message"
expect_status P status src
expect_status "" status src/sub
expect_audit "True False" status src
expect_audit "False False" status src/sub
checkout status --clean-checkout
expect_not_exist "$w/../attic"
upstream pristine second 'nested update\n'
checkout status
expect_content "nested update" "$w/src/sub/second"
expect_status P status src

# Staged changes modify the index. The patched files are then reported as
# modified too. Edits of other files are modifications.
git -C "$w/src" add message
expect_status IMP status src
git -C "$w/src" reset -q
expect_status P status src
echo edit > "$w/src/second"
expect_status MP status src
git -C "$w/src" checkout -q second
expect_status P status src

# An edit stays a modification if the patches are applied again on top of
# it. Even if the edit is reverted, until there is a fresh checkout.
echo edit > "$w/src/second"
cp updates/status.patch "$prj/recipes/status.patch"
checkout status
expect_content changed "$w/src/message"
expect_status MP status src
expect_audit "True True" status src
git -C "$w/src" checkout -q second
expect_status MP status src
checkout status --clean-checkout
saved=( "$w/../attic/"*/second )
expect_content old "${saved[0]}"
expect_content changed "$w/src/message"
expect_status P status src
expect_audit "True False" status src

# Property changes of svn checkouts modify the meta data. The patched files
# are then reported as modified too.
if [[ -n $svn_url ]] ; then
	checkout svn-status
	w="$(ws svn-status)"
	expect_content patched "$w/src/message"
	expect_status P svn-status src
	expect_audit "True False" svn-status src
	svn propset -q foo bar "$w/src/second"
	expect_status IMP svn-status src
	svn revert -q "$w/src/second"
	expect_status P svn-status src
	echo edit > "$w/src/second"
	expect_status MP svn-status src
	svn revert -q "$w/src/second"
	expect_status P svn-status src
fi
