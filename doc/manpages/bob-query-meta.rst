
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

This command lists variables from the metaEnvironment section of the recipe.
Each variable is printed on a separate line as ``<package> <name>=<value>``.

Depending on the :ref:`policies-substituteMetaEnv` policy, the variables are
subject to string substitution. Their definition may also be guarded by a
condition. The variables of a package can thus differ between its variants.
Every distinct set of variables of a package is printed only once.

Options
-------

``-c CONFIGFILE``
    Use config File

``-D DEFINES``
    Override default environment variable

``--dev-sandbox``
    Enable development sandboxing.

``--no-sandbox``
    Disable sandboxing

``-r``
    Also list metaEnvironment variables for all dependencies.

``--sandbox``
    Enable partial sandboxing.

``--slim-sandbox``
    Enable slim sandboxing.

``--strict-sandbox``
    Enable strict sandboxing.
