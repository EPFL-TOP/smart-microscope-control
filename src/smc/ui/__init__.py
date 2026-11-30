"""The plate page (m3 §15, ADR-0006): a view over plugins and capabilities.

``smc.ui.controller`` holds the page's logic and imports no Panel, so it is
tested everywhere; ``smc.ui.plate_page`` is the Panel layer and the only module
(besides the ``smc ui`` command and the next two) that imports ``panel`` or
``bokeh``; ``smc.ui.image_view`` is the image as a component of its own (m5 §24),
the second module that imports Panel and Bokeh, and the one a notebook and
``smc.analysis`` may import: of ``smc`` it imports ``smc.ui.frames`` alone, which is
numpy only. ``smc.ui.plate_map`` is the plate map as a component (m5 §24.5), the third,
which imports of ``smc`` its pure model ``smc.ui.plate_drawing`` alone (the standard
library); ``smc.ui.scan_drawing`` builds that model from a run folder for a notebook.
The page keeps its M3 names through M5 (m5 §0). Nothing is imported
here, so ``import smc`` and ``smc --help`` work without the ``ui`` extra.
"""
