"""Render one PDF page upright at 300 dpi for the raster pipeline.
Usage: render_page.py <in.pdf> <page> <workdir>
Writes upright.png (+ upright.npy) and rot_cw.npy (the page turned 90 deg clockwise, for vertical text).
Runs as its own process so the ~155 MB page buffers are returned to the system when it exits.
"""
import sys, os
import numpy as np, cv2, pymupdf
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pageimg import save as save_page

pdf, pno, wd = sys.argv[1], int(sys.argv[2]), sys.argv[3]
doc = pymupdf.open(pdf)
pix = doc[pno].get_pixmap(dpi=300, colorspace=pymupdf.csGRAY, alpha=False)
up = os.path.join(wd, 'upright.png'); pix.save(up)
im = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
save_page(up, im)
save_page(os.path.join(wd, 'rot_cw.png'), cv2.rotate(np.ascontiguousarray(im), cv2.ROTATE_90_CLOCKWISE))
print(f'rendered {pix.width}x{pix.height}')
