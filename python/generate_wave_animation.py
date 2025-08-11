#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import numpy as np
import random
from PIL import Image
import matplotlib
matplotlib.use("Agg")  # garante que rode em ambiente sem interface gráfica
import matplotlib.pyplot as plt
from matplotlib import animation

# =====================
# Parameters (tweakable)
# =====================

# Caminho da imagem relativo ao diretório do script
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
IMAGE_PATH = os.path.join(SCRIPT_DIR, 'images', 'bk_beach_search.png')

N_ARROWS = 250  # number of arrows
FPS = 25
DURATION = 6  # seconds
BLUE_THRESHOLD = 100
BLUE_DOMINANCE = 10
STEP_SIZE = 1.5  # pixels per frame
ROTATION_SPEED = np.deg2rad(2) / FPS  # global rotation per frame (radians)
ANGLE_NOISE = np.deg2rad(5)  # random perturbation per frame (radians)

# Output files
GIF_OUT = os.path.join(SCRIPT_DIR, 'ondas.gif')
MP4_OUT = os.path.join(SCRIPT_DIR, 'ondas.mp4')


def load_image(path):
    """Load image and return as numpy array (RGB)."""
    img = Image.open(path).convert('RGB')
    return np.array(img)


def ocean_mask(img):
    """Return boolean mask where pixels are considered ocean."""
    r = img[..., 0].astype(np.int16)
    g = img[..., 1].astype(np.int16)
    b = img[..., 2].astype(np.int16)
    return (b > BLUE_THRESHOLD) & (b > g + BLUE_DOMINANCE) & (b > r + BLUE_DOMINANCE)


def init_arrows(mask, n):
    """Initialize arrow positions within ocean mask."""
    ocean_coords = np.argwhere(mask)
    if len(ocean_coords) < n:
        raise ValueError('Not enough ocean pixels to place arrows.')
    indices = np.random.choice(len(ocean_coords), size=n, replace=False)
    positions = ocean_coords[indices]
    y, x = positions[:, 0].astype(float), positions[:, 1].astype(float)
    theta = np.random.uniform(0, 2 * np.pi, size=n)
    return x, y, theta


def animate():
    img = load_image(IMAGE_PATH)
    mask = ocean_mask(img)
    height, width = mask.shape

    # Initialize arrows
    x, y, theta = init_arrows(mask, N_ARROWS)

    # Colors: half blue, half yellow
    colors = np.array(['#1e88e5'] * (N_ARROWS // 2) + ['#fdd835'] * (N_ARROWS - N_ARROWS // 2))
    np.random.shuffle(colors)

    fig, ax = plt.subplots(figsize=(width / 100, height / 100), dpi=100)
    ax.imshow(img)
    ax.set_xlim(0, width)
    ax.set_ylim(height, 0)  # invert y-axis
    ax.axis('off')

    u = np.cos(theta)
    v = np.sin(theta)
    quiv = ax.quiver(x, y, u, v, color=colors, scale=50, scale_units='xy', angles='xy', width=0.002)

    frames = int(DURATION * FPS)

    def update(frame):
        nonlocal x, y, theta
        theta += ROTATION_SPEED + np.random.normal(0, ANGLE_NOISE, size=N_ARROWS)
        x += STEP_SIZE * np.cos(theta)
        y += STEP_SIZE * np.sin(theta)

        # reposition if out of ocean
        xi = np.clip(x.astype(int), 0, width - 1)
        yi = np.clip(y.astype(int), 0, height - 1)
        out = ~mask[yi, xi]
        if np.any(out):
            ocean_coords = np.argwhere(mask)
            new_pos = ocean_coords[np.random.choice(len(ocean_coords), size=out.sum(), replace=False)]
            y[out], x[out] = new_pos[:, 0], new_pos[:, 1]
            theta[out] = np.random.uniform(0, 2 * np.pi, size=out.sum())

        quiv.set_offsets(np.c_[x, y])
        quiv.set_UVC(np.cos(theta), np.sin(theta))
        return quiv,

    ani = animation.FuncAnimation(fig, update, frames=frames, interval=1000 / FPS, blit=True)

    gif_writer = animation.PillowWriter(fps=FPS)
    ani.save(GIF_OUT, writer=gif_writer)

    try:
        mp4_writer = animation.FFMpegWriter(fps=FPS)
        ani.save(MP4_OUT, writer=mp4_writer)
        print(f"MP4 salvo em: {os.path.abspath(MP4_OUT)}")
    except Exception:
        print("FFmpeg não disponível. MP4 não gerado.")

    print(f"GIF salvo em: {os.path.abspath(GIF_OUT)}")


if __name__ == '__main__':
    animate()
