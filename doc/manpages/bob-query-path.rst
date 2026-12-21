.. _manpage-bob-query-path:

bob-query-path
==============

.. only:: not man

   Name
   ----

   bob-query-path - Query path information

Synopsis
--------

::

    bob query-path [-h] [-f FORMAT] [-D DEFINES] [-c CONFIGFILE] [-q]
                   [--fail]
                   [--sandbox | --slim-sandbox | --dev-sandbox | --strict-sandbox | --no-sandbox]
                   [--develop | --release]
                   PACKAGE [PACKAGE ...]

Description
-----------

This command lists existing workspace directory names for packages given
on the command line. The ``PACKAGE`` arguments are package paths, which can
match more than one package. See :ref:`bobpaths(7) <manpage-bobpaths>` for the
syntax. One line is printed for each matching package. Output is formatted
with a format string that can contain placeholders

    +-----------+--------------------+
    | {name}    | package path       |
    +-----------+--------------------+
    | {src}     | checkout directory |
    +-----------+--------------------+
    | {build}   | build directory    |
    +-----------+--------------------+
    | {dist}    | package directory  |
    +-----------+--------------------+

The default format is '{name}<tab>{dist}'. The directories are relative to the
project root (respectively build) directory. Use ``{{`` and ``}}`` to print
literal braces. Other placeholders are rejected.

By default, the workspaces of develop mode builds (*bob dev*) are queried. Use
``--release`` to query the workspaces of release mode builds (*bob build*).
The other options (``-c``, ``-D`` and the sandbox mode) should be the same as
for the build. Otherwise different workspaces may be found or none at all.

If a directory does not exist for a step (because that step has never
been executed or does not exist), the line of the package is omitted. In this
case, or if none of the given packages exist, an error message is printed
unless the ``-q`` option is provided.

Options
-------

``-h, --help``
    Show the help message and exit.

.. include:: std-opt-cfg.rst

``--develop``
    Use developer mode. This is the default.

``-f FORMAT``
    Output format string. See above for the available placeholders.

``--fail``
    Return a non-zero exit code in case of errors. Bob stops at the first
    package whose directories are not present. It also fails if no package
    matched at all.

``-q``
    Be quiet in case of errors. No error messages are printed.

``--release``
    Use release mode

.. include:: std-opt-sandbox-mode.rst

See also
--------

:ref:`bobpaths(7) <manpage-bobpaths>`
