"""传统算法的可替换步骤；输入输出保持float64。"""
import numpy as np
from scipy.ndimage import gaussian_filter


def identity(image, sigma):
    return image


def gaussian(image, sigma):
    return gaussian_filter(image, sigma, mode='reflect')


def unwrap_xy(wrapped):
    return np.unwrap(np.unwrap(wrapped, axis=1), axis=0)


def unwrap_yx(wrapped):
    return np.unwrap(np.unwrap(wrapped, axis=0), axis=1)


PREPROCESS = {'identity': identity, 'gaussian': gaussian}
UNWRAP = {'unwrap-xy': unwrap_xy, 'unwrap-yx': unwrap_yx}
