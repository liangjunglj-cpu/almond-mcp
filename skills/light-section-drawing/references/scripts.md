# Scripts to reuse

They need Python with numpy, shapely, numba, opencv-python, scikit-image and pymupdf. Distances are in millimetres.

## A small building without Rhino

`scripts/small_section.py` drew the garden studio in `example-sheet.png`, on A3, from a one-line request. Straight things are prisms, projected and hidden against a depth buffer. Run it in the folder where the PDF and PNG should go.

## People, trees and plants

`people.py`, `flora.py` and `ink.py` are general, so always reuse them. `ink.py` draws meshes with a number per leaf or garment, and puts lines where the numbers change. A depth buffer does the hiding.

- Set `ink.CUT`, `ink.EYE` and `ink.DIST` to the drawing's own cut and eye first.
- `people.POSES` can be extended with new poses, as `small_section.py` does for the desk. Turn figures side-on or three-quarter, where a pose reads.
- Up close, figures need a few hand-drawn folds, and the `tail` hair looks like a cap.
- A tree near the cut loses the branches that cross the plane. Move it back, or flatten it in depth.
- Trace outlines per object, not per colour, or figures come out broken.
