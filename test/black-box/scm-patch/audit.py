#!/usr/bin/env python3
# Print the raw and the concluded modification state of a SCM in an audit file.

import gzip
import io
import json
import sys

with gzip.open(sys.argv[1], 'rb') as gzf:
    tree = json.load(io.TextIOWrapper(gzf, encoding='utf8'))
for scm in tree["artifact"]["scms"]:
    if scm["dir"] == sys.argv[2]:
        print(scm.get("dirty"), scm.get("modified"))
