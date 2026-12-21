
.. _manpage-query-meta:

bob-query-meta
==============

.. only:: not man

   Name
   ----

   bob-query-meta - Query metaEnvironment variables

Synopsis
--------

::

    bob query-meta [-h] [-D DEFINES] [-c CONFIGFILE] [-r]
                   [--sandbox | --slim-sandbox | --dev-sandbox | --strict-sandbox | --no-sandbox]
                   packages [packages ...]

Description
-----------

This command lists variables from the :ref:`metaEnvironment
<configuration-recipes-metaenv>` section of the recipe. The ``packages``
arguments are package paths, which can match more than one package. See
:ref:`bobpaths(7) <manpage-bobpaths>` for the syntax. Each variable is printed
on a separate line as ``<package> <name>=<value>``, where ``<package>`` is the
name of the package (not its path).

Depending on the :ref:`policies-substituteMetaEnv` policy, the variables are
subject to string substitution. Their definition may also be guarded by a
condition. The variables of a package can thus differ between its variants.
Every distinct set of variables of a package is printed only once.

Options
-------

``-h, --help``
    Show the help message and exit.

.. include:: std-opt-cfg.rst

``-r, --recursive``
    Also list metaEnvironment variables for all dependencies. The dependencies
    are visited depth-first. Every package is visited only once.

.. include:: std-opt-sandbox.rst

See also
--------

:ref:`bobpaths(7) <manpage-bobpaths>`
