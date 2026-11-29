"""Page images shared between converter steps.

convert.py saves each rendered page twice: as PNG (for people and the DXF underlay) and as a raw .npy
array. Steps open the .npy memory-mapped, so a 14400x10800 sheet costs only the parts a step actually
touches, instead of ~350 MB per process to decode the PNG.
"""
import os
import numpy as np


def save(path_png, arr):
    """Write arr (uint8, 2-D) as <name>.npy next to path_png."""
    np.save(os.path.splitext(path_png)[0] + '.npy', np.ascontiguousarray(arr))


def load(path):
    """Grayscale page as a read-only uint8 array: the memory-mapped .npy twin if present, else the image file."""
    npy = os.path.splitext(path)[0] + '.npy'
    if os.path.exists(npy):
        return np.load(npy, mmap_mode='r')
    import cv2
    return cv2.imread(path, cv2.IMREAD_GRAYSCALE)
