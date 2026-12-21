.. _manpage-bob-query-recipe:

bob-query-recipe
================

.. only:: not man

   Name
   ----

   bob-query-recipe - Query package sources

Synopsis
--------

::

    bob query-recipe [-h] [-D DEFINES] [-c CONFIGFILE]
                     [--sandbox | --slim-sandbox | --dev-sandbox | --strict-sandbox | --no-sandbox]
                     packages [packages ...]

Description
-----------

Print the involved recipe and class files of packages. Each file name is
printed only once, even if multiple packages are specified that share source
files. The file names are printed one per line, sorted alphabetically.

The ``packages`` arguments are package paths, which can match more than one
package. See :ref:`bobpaths(7) <manpage-bobpaths>` for the syntax. Only the
recipe and class files of the selected packages themselves are printed, not
the files of their dependencies.

Options
-------

``-h, --help``
    Show the help message and exit.

.. include:: std-opt-cfg.rst

.. include:: std-opt-sandbox.rst

See also
--------

:ref:`bobpaths(7) <manpage-bobpaths>` :ref:`bob-ls-recipes(1) <manpage-ls-recipes>`
