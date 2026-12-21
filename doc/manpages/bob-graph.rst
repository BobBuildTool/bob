.. _manpage-graph:

bob-graph
=========

.. only:: not man

   Name
   ----

   bob-graph - Generate dependency graphs

Synopsis
--------

::

    bob graph [-h] [-D DEFINES] [-c CONFIGFILE]
              [--sandbox | --slim-sandbox | --dev-sandbox | --strict-sandbox | --no-sandbox]
              [--destination DEST] [-e EXCLUDES] [-f FILENAME]
              [-H HIGHLIGHTS] [-n MAX_DEPTH] [-t {d3,dot}] [-o OPTIONS]
              PACKAGE [PACKAGE ...]

Description
-----------

Generate a dependency graph showing the dependencies of the given
``PACKAGE``. The ``PACKAGE`` arguments are package paths, which can match more
than one package. See :ref:`bobpaths(7) <manpage-bobpaths>` for the syntax. If
no other options are given an interactive dependency graph is generated in the
``graph`` subdirectory of the current working directory.

Two graph types are supported: ``d3`` and ``dot``.
The dot graph is helpful for small projects or a very limited number of
dependencies, while the D3 graph is a html page using a javascript library
(www.d3js.org) to make a svg. This is interactive meaning it can be dragged
and zoomed. Nodes are clickable to highlight dependencies.

A separate graph is generated for each ``PACKAGE`` argument. The output file is
named after the argument, keeping only letters, digits and spaces, unless
``-f`` is given. The ``d3`` graph type creates a ``.html`` file that can be
opened in a web browser. The ``dot`` graph type creates a ``.dot`` file that
must be rendered by `Graphviz <https://graphviz.org>`_, e.g. by ``dot -Tsvg
graph/root.dot -o root.svg``.

In the ``--sandbox``, ``--dev-sandbox`` and ``--strict-sandbox`` modes, the
dependencies to the sandbox images are shown in the graph too.

The defaults of the ``--type``, ``--max-depth`` and ``-o`` options can be set
in the :ref:`configuration-config-commands` section of the user configuration.

Options
-------

``-h, --help``
    Show the help message and exit.

.. include:: std-opt-cfg.rst

``--destination DEST``
    Destination directory of graph output files. Defaults to the ``graph``
    subdirectory of the current working directory. The directory is created
    if it does not exist.

``-e EXCLUDES, --exclude EXCLUDES``
    Do not show packages whose name matches this regular expression. Their
    dependencies are not followed either. Such dependencies are still shown if
    they are reachable through other packages. The regular expression may match
    anywhere in the package name. May be given more than once.

``-f FILENAME, --filename FILENAME``
    Name of the output file, without extension. If more than one ``PACKAGE``
    is given, all graphs are written to the same file and only the last one is
    retained.

``-H HIGHLIGHTS, --highlight HIGHLIGHTS``
    Highlight packages whose name matches this regular expression. The regular
    expression may match anywhere in the package name. May be given more than
    once.

``-n MAX_DEPTH, --max-depth MAX_DEPTH``
    Max depth. Show only the dependencies of ``PACKAGE`` up to the given
    depth. By default, all dependencies are shown.

``-o KEY=VALUE``
    Set extended option ``KEY`` to ``VALUE``. May be given more than once. See
    :ref:`bob-graph-extended-options` for the list of available options.

.. include:: std-opt-sandbox.rst

``-t TYPE, --type TYPE``
    Set the graph type. ``d3`` (default) or ``dot``.

.. _bob-graph-extended-options:

Extended Options
----------------

The following options are available. Any unrecognized options are ignored.

D3-Graph
~~~~~~~~

d3.showScm
   Type: boolean
   Add the package scm's to the mouse-over box.

d3.localLib
   Type: path
   Use a local version of d3.v4.min.js. The value is the path to the file. It
   is copied to the graph folder making it possible to use the graph offline.
   If the file is not found, the online version is used.

d3.dragNodes
   Type: boolean
   Enable node drag functionality.
