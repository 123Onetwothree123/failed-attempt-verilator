"""Stage 1 IR optimizer package.

Passes operate on the raw v1 IR dict (the same JSON ``docs/IR.md`` defines) and
must keep it valid.  The shared interfaces live in ``util.py`` and ``pipeline.py``;
new passes go in their own modules and register themselves.
"""
